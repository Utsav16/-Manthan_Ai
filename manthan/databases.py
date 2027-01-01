"""Connect a database (PostgreSQL, MySQL/MariaDB, SQLite or DuckDB file) so Manthan becomes
a local AI for it — read-only, with layered protection:

1. You connect with a database user of your choice (a read-only user is recommended).
2. Manthan attaches the database READ_ONLY inside a private DuckDB engine.
3. The AI only sees *views* of the tables you tick. Columns can be hidden, or masked
   (shown as stable pseudonyms like "masked-3f2a9c1e", so counts and joins still work).
4. After the views are built, file access, network access and new attachments are switched
   off and the configuration is locked.
5. Every query the AI writes is parsed first: one SELECT, no table functions, and only the
   approved views (the raw tables cannot be reached even by name).
6. Time limit and row limit per query, and an audit log of every query (logs/queries.jsonl).

The password is kept in the operating system's keychain (Windows Credential Manager,
macOS Keychain, Secret Service on Linux) when available, otherwise only in memory.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from manthan.tables import ColumnInfo, QueryError, QueryResult, _json_value, _role, lit, quote, sql_name, strip_sql

KINDS = {
    "postgres": {"label": "PostgreSQL", "port": 5432, "ext": "postgres", "type": "POSTGRES", "server": True},
    "mysql": {"label": "MySQL / MariaDB", "port": 3306, "ext": "mysql", "type": "MYSQL", "server": True},
    "sqlite": {"label": "SQLite file", "ext": "sqlite", "type": "SQLITE", "server": False},
    "duckdb": {"label": "DuckDB file", "ext": None, "type": None, "server": False},
}
HIDE_RX = re.compile(r"(passw|passwd|pwd|secret|token|api_?key|salt|hash|otp|pin_?code$)", re.I)
MASK_RX = re.compile(r"(e_?mail|phone|mobile|contact_?no|whatsapp|aadhaa?r|^pan$|pan_?(no|number)|ssn|passport|"
                     r"address|street|dob|birth|card|iban|account_?(no|number)|ip_?addr|full_?name|first_?name|"
                     r"last_?name|customer_?name)", re.I)
SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "mysql", "performance_schema", "sys"}
CHURN_MAX_ROWS = 200_000
KEYRING_SERVICE = "Manthan"


class DatabaseError(RuntimeError):
    pass


def suggest_policy(column: str) -> str:
    """show | mask | hide — a safe default for a column name."""
    if HIDE_RX.search(column):
        return "hide"
    if MASK_RX.search(column):
        return "mask"
    return "show"


def _kv(value) -> str:
    text = str(value)
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def connection_target(kind: str, params: dict, password: str | None) -> str:
    if kind == "postgres":
        parts = {"host": params.get("host") or "127.0.0.1", "port": params.get("port") or 5432,
                 "dbname": params.get("database") or "", "user": params.get("user") or "",
                 "connect_timeout": 10}
        if password:
            parts["password"] = password
        if params.get("sslmode"):
            parts["sslmode"] = params["sslmode"]
        return " ".join(f"{k}={_kv(v)}" for k, v in parts.items() if v != "")
    if kind == "mysql":
        parts = {"host": params.get("host") or "127.0.0.1", "port": params.get("port") or 3306,
                 "database": params.get("database") or "", "user": params.get("user") or ""}
        if password:
            parts["password"] = password
        return " ".join(f"{k}={v}" for k, v in parts.items() if v != "")
    path = Path(str(params.get("path") or "")).expanduser()
    if not path.is_file():
        raise DatabaseError(f"File not found: {path}")
    return str(path)


def mask_expr(column: str, salt: str = "") -> str:
    """A stable pseudonym. The per-database secret salt stops anyone (including the AI) from testing
    guesses like md5('someone@example.com') against it; the AI cannot read the view definitions."""
    q = quote(column)
    return f"CASE WHEN {q} IS NULL THEN NULL ELSE 'masked-' || left(md5({lit(salt)} || CAST({q} AS VARCHAR)), 8) END"


def _type_of(duck_type: str) -> str:
    t = duck_type.upper()
    if any(k in t for k in ("INT", "HUGEINT")) and "INTERVAL" not in t:
        return "integer"
    if any(k in t for k in ("DOUBLE", "FLOAT", "DECIMAL", "REAL", "NUMERIC")):
        return "number"
    if t == "DATE":
        return "date"
    if t.startswith("TIMESTAMP") or t == "DATETIME":
        return "timestamp"
    return "text"


# ---- parsing the AI's SQL -----------------------------------------------------------------

_PARSER = threading.local()


def _parser() -> duckdb.DuckDBPyConnection:
    con = getattr(_PARSER, "con", None)
    if con is None:
        con = duckdb.connect(":memory:", config={"enable_external_access": False})
        _PARSER.con = con
    return con


def sql_references(sql: str) -> tuple[set[str], set[str], set[str]]:
    """(tables, ctes, table functions) referenced by one SELECT. Raises QueryError for anything else."""
    try:
        raw = _parser().execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0]
    except duckdb.Error as exc:  # pragma: no cover - parser itself failed
        raise QueryError(str(exc).split("\n")[0]) from None
    tree = json.loads(raw)
    if tree.get("error"):
        msg = tree.get("error_message") or "could not read the query"
        if "Only SELECT" in msg:
            msg = "Only read queries (SELECT / WITH) are allowed."
        raise QueryError(msg)
    tables, ctes, funcs = set(), set(), set()

    def walk(node):
        if isinstance(node, dict):
            typ = node.get("type")
            if typ == "BASE_TABLE":
                parts = [p for p in (node.get("catalog_name"), node.get("schema_name"), node.get("table_name")) if p]
                tables.add(".".join(parts).lower())
            elif typ == "TABLE_FUNCTION":
                fn = node.get("function") or {}
                funcs.add(str(fn.get("function_name") or "table function").lower())
            cte = node.get("cte_map")
            if isinstance(cte, dict):
                for item in cte.get("map") or []:
                    if isinstance(item, dict) and item.get("key"):
                        ctes.add(str(item["key"]).lower())
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tree)
    return tables, ctes, funcs


@dataclass
class DbConfig:
    id: int
    name: str
    kind: str
    params: dict
    tables: list[dict] = field(default_factory=list)   # [{"table": "schema.name", "view": str, "columns": {col: policy}}]
    allow_training: bool = False

    @property
    def label(self) -> str:
        p = self.params
        where = f"{p.get('user') or '?'}@{p.get('host') or '127.0.0.1'}/{p.get('database') or ''}" \
            if KINDS[self.kind]["server"] else str(p.get("path"))
        return f"{KINDS[self.kind]['label']} · {where}"


class DatabaseEngine:
    """One private, read-only DuckDB engine per connected database."""

    def __init__(self, kind: str, params: dict, password: str | None):
        if kind not in KINDS:
            raise DatabaseError(f"Unknown database type: {kind}")
        self.kind = kind
        self.alias = "src_" + secrets.token_hex(4)   # not guessable, and not reachable anyway (see allowlist)
        self.views: dict[str, dict] = {}
        self.locked = False
        self._lock = threading.RLock()
        self.con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False,
                                                      "autoload_known_extensions": False,
                                                      "memory_limit": "1GB", "threads": 4})
        spec = KINDS[kind]
        try:
            if spec["ext"]:
                try:
                    self.con.execute(f"LOAD {spec['ext']}")
                except duckdb.Error:
                    self.con.execute(f"INSTALL {spec['ext']}")   # one-time download (needs internet once)
                    self.con.execute(f"LOAD {spec['ext']}")
            if spec["server"]:
                secret = "login_" + secrets.token_hex(4)
                fields = {"HOST": params.get("host") or "127.0.0.1", "PORT": int(params.get("port") or spec["port"]),
                          "DATABASE": params.get("database") or "", "USER": params.get("user") or ""}
                if password:
                    fields["PASSWORD"] = password
                body = ", ".join(f"{k} {v if isinstance(v, int) else lit(v)}" for k, v in fields.items())
                self.con.execute(f"CREATE TEMPORARY SECRET {secret} (TYPE {spec['type'].lower()}, {body})")
                try:
                    self.con.execute(f"ATTACH '' AS {self.alias} (TYPE {spec['type']}, SECRET {secret}, READ_ONLY)")
                finally:
                    self.con.execute(f"DROP TEMPORARY SECRET IF EXISTS {secret}")
            else:
                target = connection_target(kind, params, password)
                type_clause = f"TYPE {spec['type']}, " if spec["type"] else ""
                self.con.execute(f"ATTACH {lit(target)} AS {self.alias} ({type_clause}READ_ONLY)")
        except duckdb.Error as exc:
            self.con.close()
            msg = str(exc).split("\n")[0]
            if password:
                msg = msg.replace(password, "•••")
            raise DatabaseError(msg) from None

    # ---- discovery -------------------------------------------------------------------
    def list_tables(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT table_schema, table_name, table_type FROM information_schema.tables "
            "WHERE table_catalog = ? ORDER BY 1, 2", [self.alias]).fetchall()
        out = []
        for schema, name, ttype in rows:
            if str(schema).lower() in SYSTEM_SCHEMAS:
                continue
            cols = self.con.execute(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_catalog = ? "
                "AND table_schema = ? AND table_name = ? ORDER BY ordinal_position", [self.alias, schema, name]).fetchall()
            out.append({"table": f"{schema}.{name}", "schema": schema, "name": name, "kind": ttype,
                        "columns": [{"name": c, "type": t, "policy": suggest_policy(c)} for c, t in cols]})
        return out

    def build_views(self, db_name: str, selections: list[dict], salt: str = "") -> list[dict]:
        """Create one view per ticked table, exposing only allowed columns (masked where asked)."""
        if self.locked:
            raise DatabaseError("engine is locked")
        known = {t["table"]: t for t in self.list_tables()}
        prefix = sql_name(db_name, "db")
        built = []
        for sel in selections:
            info = known.get(sel["table"])
            if not info:
                continue
            policies = sel.get("columns") or {}
            parts = []
            for c in info["columns"]:
                policy = policies.get(c["name"], c["policy"])
                if policy == "hide":
                    continue
                if policy == "mask":
                    parts.append(f"{mask_expr(c['name'], salt)} AS {quote(c['name'])}")
                else:
                    parts.append(self._date_text(info, c) or quote(c["name"]))
            if not parts:
                continue
            view = sel.get("view") or f"{prefix}__{sql_name(info['name'], 'table')}"
            self.con.execute(f"CREATE OR REPLACE VIEW {quote(view)} AS SELECT {', '.join(parts)} FROM "
                             f"{self.alias}.{quote(info['schema'])}.{quote(info['name'])}")
            self.views[view.lower()] = {"view": view, "table": sel["table"],
                                        "columns": {c["name"]: policies.get(c["name"], c["policy"]) for c in info["columns"]}}
            built.append(dict(sel, view=view, columns=self.views[view.lower()]["columns"]))
        return built

    def _date_text(self, info: dict, col: dict) -> str | None:
        """SQLite (and some exports) keep dates as text: read ISO dates/times as real DATE/TIMESTAMP columns."""
        if "CHAR" not in str(col["type"]).upper() and "TEXT" not in str(col["type"]).upper() and str(col["type"]).upper() != "VARCHAR":
            return None
        q = quote(col["name"])
        src = f"{self.alias}.{quote(info['schema'])}.{quote(info['name'])}"
        try:
            n, dates, stamps = self.con.execute(
                f"SELECT COUNT(v), COUNT(*) FILTER (WHERE regexp_matches(v, '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$')), "
                f"COUNT(*) FILTER (WHERE regexp_matches(v, '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}[ T][0-9]{{2}}:[0-9]{{2}}')) "
                f"FROM (SELECT CAST({q} AS VARCHAR) AS v FROM {src} WHERE {q} IS NOT NULL LIMIT 500)").fetchone()
        except duckdb.Error:
            return None
        if n and dates == n:
            return f"TRY_CAST({q} AS DATE) AS {q}"
        if n and dates + stamps == n:
            return f"TRY_CAST({q} AS TIMESTAMP) AS {q}"
        return None

    def lock(self) -> None:
        """No more files, network, attachments or setting changes for this engine."""
        with self._lock:
            self.con.execute("SET enable_external_access = false")
            self.con.execute("SET lock_configuration = true")
            self.locked = True

    # ---- queries -----------------------------------------------------------------------
    def query(self, sql: str, max_rows: int = 200, timeout: float = 20.0) -> QueryResult:
        clean = strip_sql(sql)
        with self._lock:
            cur = self.con.cursor()
            timer = threading.Timer(timeout, cur.interrupt)
            start = time.perf_counter()
            timer.start()
            try:
                rel = cur.execute(clean)
                columns = [d[0] for d in rel.description] if rel.description else []
                types = [str(d[1]) for d in rel.description] if rel.description else []
                raw = rel.fetchmany(max_rows + 1)
            except duckdb.InterruptException:
                raise QueryError(f"The query took longer than {timeout:.0f} s and was stopped.") from None
            except duckdb.Error as exc:
                raise QueryError(str(exc).split("\n")[0][:400]) from None
            finally:
                timer.cancel()
                cur.close()
        rows = [[_json_value(v) for v in r] for r in raw[:max_rows]]
        return QueryResult(columns, types, rows, len(raw) > max_rows, time.perf_counter() - start, clean)

    def scalar(self, sql: str):
        res = self.query(sql, max_rows=1)
        return res.rows[0][0] if res.rows and res.rows[0] else None

    def profile(self, view: str) -> tuple[int | None, list[ColumnInfo]]:
        """Column types and statistics (on up to 50,000 rows for big tables)."""
        q = quote(view)
        try:
            n = self.query(f"SELECT COUNT(*) FROM {q}", timeout=15).rows[0][0]
        except QueryError:
            n = None
        src = q if n is not None and n <= 50_000 else f"(SELECT * FROM {q} LIMIT 50000)"
        desc = self.query(f"DESCRIBE {q}", max_rows=500).rows
        cols: list[ColumnInfo] = []
        for row in desc:
            name, dtype = row[0], str(row[1])
            c = ColumnInfo(name, name, _type_of(dtype))
            cq = quote(name)
            if c.type in ("integer", "number", "date", "timestamp"):
                r = self.query(f"SELECT COUNT(*) - COUNT({cq}), COUNT(DISTINCT {cq}), MIN({cq}), MAX({cq}) FROM {src} AS s").rows[0]
                c.n_null, c.n_distinct, c.min, c.max = r
            else:
                r = self.query(f"SELECT COUNT(*) - COUNT({cq}), COUNT(DISTINCT {cq}) FROM {src} AS s").rows[0]
                c.n_null, c.n_distinct = r
                c.examples = [x[0] for x in self.query(
                    f"SELECT {cq}, COUNT(*) AS n FROM {src} AS s WHERE {cq} IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1 LIMIT 4").rows]
            c.role = _role(c, n if n is not None else 50_000)
            cols.append(c)
        return n, cols

    def close(self) -> None:
        with self._lock:
            try:
                self.con.close()
            except duckdb.Error:
                pass


# ---- password storage ---------------------------------------------------------------------

class Secrets:
    """OS keychain when available, otherwise memory only (you will be asked again after a restart)."""

    def __init__(self):
        self._memory: dict[str, str] = {}
        try:
            import keyring  # noqa: F401

            self._keyring = keyring
        except Exception:  # pragma: no cover - depends on the machine
            self._keyring = None

    def _user(self, name: str) -> str:
        return f"database:{name}"

    def set(self, name: str, password: str | None) -> str:
        if not password:
            return "none"
        self._memory[name] = password
        if self._keyring is not None:
            try:
                self._keyring.set_password(KEYRING_SERVICE, self._user(name), password)
                return "keychain"
            except Exception:
                pass
        return "memory"

    def get(self, name: str) -> str | None:
        if name in self._memory:
            return self._memory[name]
        if self._keyring is not None:
            try:
                value = self._keyring.get_password(KEYRING_SERVICE, self._user(name))
                if value:
                    self._memory[name] = value
                return value
            except Exception:
                return None
        return None

    def delete(self, name: str) -> None:
        self._memory.pop(name, None)
        if self._keyring is not None:
            try:
                self._keyring.delete_password(KEYRING_SERVICE, self._user(name))
            except Exception:
                pass


# ---- the manager ------------------------------------------------------------------------------

class _Trusted:
    """Lets the insight engine run its own (trusted) SQL on a database engine."""

    def __init__(self, engine: DatabaseEngine):
        self.engine = engine

    def query(self, sql, max_rows=200, timeout=30):
        return self.engine.query(sql, max_rows=max_rows, timeout=timeout)

    def scalar(self, sql):
        return self.engine.scalar(sql)


class DatabaseManager:
    def __init__(self, store, settings, secrets: Secrets | None = None, emit=None):
        self.store = store
        self.settings = settings
        self.secrets = secrets or Secrets()
        self.emit = emit or (lambda e: None)
        self.engines: dict[int, DatabaseEngine] = {}
        self.errors: dict[int, str] = {}
        self._lock = threading.RLock()

    # ---- connecting ---------------------------------------------------------------------
    @staticmethod
    def inspect(kind: str, params: dict, password: str | None) -> list[dict]:
        """Try the connection and list tables with suggested column policies. Nothing is saved."""
        engine = DatabaseEngine(kind, params, password)
        try:
            return engine.list_tables()
        finally:
            engine.close()

    def add(self, kind: str, name: str, params: dict, password: str | None, selections: list[dict],
            allow_training: bool = False) -> dict:
        name = sql_name(name or params.get("database") or Path(str(params.get("path") or "db")).stem, "db")
        if any(d["name"] == name for d in self.store.databases()):
            raise DatabaseError(f"A database called {name} is already connected.")
        clean = {k: v for k, v in params.items() if k != "password"}
        clean["mask_salt"] = secrets.token_hex(16)
        engine = DatabaseEngine(kind, clean, password)
        try:
            built = engine.build_views(name, selections, clean["mask_salt"])
            if not built:
                raise DatabaseError("Tick at least one table (with at least one visible column).")
            db_id = self.store.add_database(name, kind, clean, built, allow_training)
        except Exception:
            engine.close()
            raise
        where = self.secrets.set(name, password)
        cfg = self.config(db_id)
        self._index(cfg, engine)
        engine.lock()
        with self._lock:
            self.engines[db_id] = engine
        return {"id": db_id, "name": name, "password_saved": where, "tables": len(built)}

    def connect_all(self) -> None:
        for d in self.store.databases():
            if d["id"] not in self.engines:
                try:
                    self.connect(d["id"])
                except DatabaseError:
                    pass

    def connect(self, db_id: int, password: str | None = None, reindex: bool = False) -> None:
        cfg = self.config(db_id)
        if password:
            self.secrets.set(cfg.name, password)
        pw = password or self.secrets.get(cfg.name)
        try:
            engine = DatabaseEngine(cfg.kind, cfg.params, pw)
            built = engine.build_views(cfg.name, cfg.tables, cfg.params.get("mask_salt", ""))
            if reindex or not self._indexed(cfg):
                self.store.update_database(db_id, built, cfg.allow_training)
                self._index(self.config(db_id), engine)
            engine.lock()
        except DatabaseError as exc:
            self.errors[db_id] = str(exc)
            self.store.set_database_error(db_id, str(exc))
            raise
        with self._lock:
            old = self.engines.pop(db_id, None)
            if old:
                old.close()
            self.engines[db_id] = engine
        self.errors.pop(db_id, None)
        self.store.set_database_error(db_id, None)

    def update_tables(self, db_id: int, selections: list[dict], allow_training: bool) -> None:
        cfg = self.config(db_id)
        self.store.update_database(db_id, selections, allow_training)
        with self._lock:
            old = self.engines.pop(db_id, None)
        if old:
            old.close()
        self._forget_tables(cfg)
        self.connect(db_id, reindex=True)

    def remove(self, db_id: int) -> None:
        cfg = self.config(db_id)
        with self._lock:
            eng = self.engines.pop(db_id, None)
        if eng:
            eng.close()
        src = self._source(cfg)
        if src:
            self.store.remove_source(src["id"])
        self.store.delete_database(db_id)
        self.secrets.delete(cfg.name)

    def close(self) -> None:
        with self._lock:
            for eng in self.engines.values():
                eng.close()
            self.engines.clear()

    # ---- lookups -------------------------------------------------------------------------------
    def config(self, db_id: int) -> DbConfig:
        d = self.store.database(db_id)
        if not d:
            raise DatabaseError("No such database")
        return DbConfig(d["id"], d["name"], d["kind"], d["params"], d["tables"], bool(d["allow_training"]))

    def view_owner(self) -> dict[str, int]:
        with self._lock:
            return {v: db_id for db_id, eng in self.engines.items() for v in eng.views}

    def engine(self, db_id: int) -> DatabaseEngine | None:
        return self.engines.get(db_id)

    def blocked_views(self) -> set[str]:
        """Views from databases that may not be used in training exports."""
        out = set()
        for d in self.store.databases():
            if not d["allow_training"]:
                out |= {t["view"].lower() for t in d["tables"]}
        return out

    def status(self) -> list[dict]:
        out = []
        for d in self.store.databases():
            cfg = DbConfig(d["id"], d["name"], d["kind"], d["params"], d["tables"], bool(d["allow_training"]))
            out.append({"id": d["id"], "name": d["name"], "kind": d["kind"], "label": cfg.label,
                        "connected": d["id"] in self.engines, "error": self.errors.get(d["id"]) or d.get("last_error"),
                        "tables": d["tables"], "allow_training": bool(d["allow_training"]),
                        "password": "saved" if self.secrets.get(d["name"]) else "none"})
        return out

    # ---- indexing (schema, search cards, Ratna & Vish) ----------------------------------------
    def _source(self, cfg: DbConfig) -> dict | None:
        path = f"db://{cfg.name}"
        return next((s for s in self.store.sources() if s["path"] == path), None)

    def _indexed(self, cfg: DbConfig) -> bool:
        names = set(self.store.table_names())
        return all(t["view"] in names for t in cfg.tables)

    def _forget_tables(self, cfg: DbConfig) -> None:
        src = self._source(cfg)
        if src:
            for f in self.store.files(src["id"]):
                self.store.delete_file(f["id"])

    def _index(self, cfg: DbConfig, engine: DatabaseEngine) -> None:
        from manthan.insights import churn_table
        from manthan.tables import schema_text

        src_id = self.store.add_source(f"db://{cfg.name}", "database")
        style = self.settings.number_style
        for sel in cfg.tables:
            view = sel["view"]
            fid = self.store.upsert_file(src_id, f"db://{cfg.name}/{sel['table']}", f"{cfg.name}.{sel['table']}",
                                         ".db", 0, time.time(), "", "table")
            self.store.clear_file_content(fid)
            try:
                n, cols = engine.profile(view)
                col_dicts = [c.as_dict() for c in cols]
                hidden = [c for c, p in (sel.get("columns") or {}).items() if p == "hide"]
                masked = [c for c, p in (sel.get("columns") or {}).items() if p == "mask"]
                self.store.save_table(view, fid, None, n if n is not None else 0, col_dicts, [])
                meta = {"name": view, "file_name": f"{cfg.name}.{sel['table']}", "sheet": None,
                        "n_rows": n or 0, "columns": col_dicts, "fixes": []}
                if n is not None and 0 < n <= CHURN_MAX_ROWS:
                    self.store.replace_insights(fid, view, churn_table(_Trusted(engine), meta, style))
                privacy = ((" Masked: " + ", ".join(masked) + ".") if masked else "") + \
                          ((" Hidden: " + ", ".join(hidden) + ".") if hidden else "")
                card = (f"Database table {sel['table']} from {KINDS[cfg.kind]['label']} {cfg.name}, queried as {view}. "
                        f"Columns: {', '.join(c['original'] for c in col_dicts)}.{privacy}\n" + schema_text([meta], style))
                self.store.add_chunks(fid, [(f"{cfg.name} › {sel['table']}", card, f"table {view}")])
                self.store.set_file_status(fid, "ok", None, 1)
            except QueryError as exc:
                self.store.set_file_status(fid, "error", str(exc)[:400], 0)


class QueryRouter:
    """Single entry point for SQL. Sends each query to your files' tables or to one connected
    database, after checking what it references. Writes the audit log."""

    def __init__(self, tables, databases: DatabaseManager | None, audit_path: Path | None = None):
        self.tables = tables
        self.databases = databases
        self.audit_path = audit_path
        self._audit_lock = threading.Lock()

    def query(self, sql: str, max_rows: int = 200, timeout: float = 20.0, trusted: bool = False,
              who: str = "manthan") -> QueryResult:
        clean = sql
        engine, source = self.tables, self._intended_source(sql)
        try:
            clean = strip_sql(sql)
            refs, ctes, funcs = sql_references(clean)
            names = {r for r in refs if r not in ctes}
            if not trusted and funcs:
                raise QueryError("Table functions such as " + ", ".join(sorted(funcs)) +
                                 " are not allowed. Query the tables listed instead.")
            owners = self.databases.view_owner() if self.databases else {}
            file_tables = {t.lower() for t in self.tables.existing_tables()} if names else set()
            db_ids = {owners[n] for n in names if n in owners}
            unknown = {n for n in names if n not in owners and n not in file_tables}
            if unknown and not trusted:
                raise QueryError("Unknown or not allowed table(s): " + ", ".join(sorted(unknown)) +
                                 ". Use only the tables listed.")
            if len(db_ids) > 1 or (db_ids and names - set(owners)):
                raise QueryError("One query can use one database at a time (no joins across sources).")
            source = "files"
            if db_ids:
                db_id = db_ids.pop()
                engine = self.databases.engine(db_id)
                source = f"database:{self.databases.config(db_id).name}"
            result = engine.query(clean, max_rows=max_rows, timeout=timeout)
            self._audit(who, source, clean, True, len(result.rows), result.seconds)
            return result
        except QueryError as exc:
            self._audit(who, source, clean, False, 0, 0.0, str(exc))
            raise

    def _intended_source(self, sql: str) -> str:
        """For the log when a query is refused before routing: which database did it aim at?"""
        low = sql.lower()
        if self.databases:
            for db_id, eng in list(self.databases.engines.items()):
                if eng.alias in low or any(re.search(rf"\b{re.escape(v)}\b", low) for v in eng.views):
                    return f"database:{self.databases.config(db_id).name}"
        return "files"

    def scalar(self, sql: str):
        res = self.query(sql, max_rows=1, trusted=True, who="internal")
        return res.rows[0][0] if res.rows and res.rows[0] else None

    def internal(self) -> "_Internal":
        """For Manthan's own SQL (exam answers, proofs): routed the same way, not audited as AI queries."""
        return _Internal(self)

    def existing_tables(self) -> set[str]:
        names = set(self.tables.existing_tables())
        if self.databases:
            names |= {v["view"] for eng in self.databases.engines.values() for v in eng.views.values()}
        return names

    def _audit(self, who, source, sql, ok, rows, seconds, error=None) -> None:
        if not self.audit_path or who == "internal":
            return
        entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "by": who, "source": source, "ok": ok, "rows": rows,
                 "seconds": round(seconds, 3), "sql": sql}
        if error:
            entry["error"] = error
        with self._audit_lock:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.audit_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


class _Internal:
    def __init__(self, router: QueryRouter):
        self.router = router

    def query(self, sql, max_rows=200, timeout=30):
        return self.router.query(sql, max_rows=max_rows, timeout=timeout, trusted=True, who="internal")

    def scalar(self, sql):
        return self.router.scalar(sql)

    def existing_tables(self):
        return self.router.existing_tables()
