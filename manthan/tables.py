"""Tables (CSV, TSV, Excel) live in a DuckDB file.

Ingestion reads every value as text first, then decides each column's type itself
(numbers written as "1,200" or "₹500", day-first dates, stray spaces) and records what it
fixed. The model's SQL runs on a *read-only* connection with file and network access
switched off, so a query can only read the user's tables.
"""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import re
import tempfile
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

RESERVED = set("""all analyse analyze and any array as asc asymmetric both case cast check collate column constraint
create current_catalog current_date current_role current_time current_timestamp current_user default deferrable
desc distinct do else end except false fetch for foreign from grant group having in initially intersect into
lateral leading limit localtime localtimestamp not null offset on only or order placing primary references
returning select session_user some symmetric table then to trailing true union unique user using variadic when
where window with pivot unpivot qualify by join""".split())

DATE_FORMATS = [
    "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%m/%d/%Y", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y",
    "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%y", "%d/%m/%y", "%Y-%m",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S",
    "%d-%m-%Y %H:%M", "%m/%d/%Y %H:%M", "%d/%m/%Y %I:%M %p",
]
DAY_FIRST = {"%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S",
             "%d-%m-%Y %H:%M", "%d/%m/%Y %I:%M %p"}
ID_NAME = re.compile(r"(^|_)(id|code|no|num|number|pin|pincode|zip|phone|mobile|sku|ref)$")
NUM_CLEAN = r"(?i)(rs\.?|inr|usd|eur|₹|\$|€|£|,|\s|%)"
ALLOWED_START = ("select", "with", "from", "summarize", "describe", "pivot", "unpivot", "values", "(")


class QueryError(Exception):
    pass


@dataclass
class QueryResult:
    columns: list[str]
    types: list[str]
    rows: list[list]
    truncated: bool
    seconds: float
    sql: str

    def as_dict(self, max_rows: int | None = None) -> dict:
        rows = self.rows if max_rows is None else self.rows[:max_rows]
        return {"columns": self.columns, "types": self.types, "rows": rows,
                "row_count": len(self.rows), "truncated": self.truncated or (max_rows is not None and len(self.rows) > max_rows),
                "seconds": round(self.seconds, 3), "sql": self.sql}

    def as_text(self, max_rows: int = 30) -> str:
        """Compact table for the language model: numbered rows, digits grouped (small models misread 3834512)."""
        if not self.rows:
            return "(no rows)"
        numbered = len(self.rows) > 1
        lines = [" | ".join((["#"] if numbered else []) + self.columns)]
        for i, row in enumerate(self.rows[:max_rows], 1):
            lines.append(" | ".join(([str(i)] if numbered else []) + [_fmt_cell(v) for v in row]))
        more = len(self.rows) - max_rows
        if more > 0 or self.truncated:
            lines.append(f"... ({'more than ' if self.truncated else ''}{len(self.rows)} rows in total; showing {min(max_rows, len(self.rows))})")
        return "\n".join(lines)


def _fmt_cell(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e15:
            return f"{int(v):,}"
        if abs(v) < 1e-3:
            return f"{v:.6g}"
        return f"{round(v, 4):,}"
    return str(v)


def _json_value(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return None if v != v else v  # NaN -> None
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    if isinstance(v, (list, tuple)):
        return [_json_value(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _json_value(x) for k, x in v.items()}
    return str(v)


def sql_name(text: str, fallback: str = "col") -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    name = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()
    if not name:
        name = fallback
    if name[0].isdigit():
        name = "c_" + name
    if name in RESERVED:
        name += "_"
    return name[:60]


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def lit(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def strip_sql(sql: str) -> str:
    """Remove comments and trailing semicolons; refuse anything but one read query."""
    s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    s = re.sub(r"--[^\n]*", " ", s)
    s = s.strip().rstrip(";").strip()
    if s.startswith("```"):
        s = re.sub(r"^```\w*\s*|\s*```$", "", s).strip().rstrip(";").strip()
    # a semicolon outside quotes means a second statement
    in_single = in_double = False
    for ch in s:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ";" and not in_single and not in_double:
            raise QueryError("Only one query at a time, please.")
    if not s.lower().startswith(ALLOWED_START):
        raise QueryError("Only read queries (SELECT / WITH) are allowed.")
    return s


@dataclass
class ColumnInfo:
    name: str
    original: str
    type: str                 # integer | number | date | timestamp | text
    role: str = "text"        # date | measure | id | category | text
    n_null: int = 0
    n_distinct: int = 0
    min: object = None
    max: object = None
    mean: float | None = None
    examples: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: _json_value(v) for k, v in self.__dict__.items()}


@dataclass
class TableInfo:
    name: str
    sheet: str | None
    n_rows: int
    columns: list[ColumnInfo]
    fixes: list[str]


class TableStore:
    def __init__(self, path: Path, day_first: bool = True):
        self.path = path
        self.day_first = day_first
        self._lock = threading.RLock()
        self._ro: duckdb.DuckDBPyConnection | None = None
        if not path.exists():
            duckdb.connect(str(path)).close()

    # ---- connections -------------------------------------------------------
    def _reader(self) -> duckdb.DuckDBPyConnection:
        if self._ro is None:
            self._ro = duckdb.connect(str(self.path), read_only=True, config={
                "enable_external_access": False, "autoinstall_known_extensions": False,
                "autoload_known_extensions": False, "memory_limit": "1GB", "threads": 4})
        return self._ro

    @contextmanager
    def _writer(self):
        with self._lock:
            if self._ro is not None:
                self._ro.close()
                self._ro = None
            con = duckdb.connect(str(self.path), config={"autoinstall_known_extensions": False,
                                                          "autoload_known_extensions": False})
            try:
                yield con
            finally:
                con.close()

    def close(self) -> None:
        with self._lock:
            if self._ro is not None:
                self._ro.close()
                self._ro = None

    # ---- queries ------------------------------------------------------------
    def query(self, sql: str, max_rows: int = 200, timeout: float = 20.0) -> QueryResult:
        clean = strip_sql(sql)
        with self._lock:  # held for the whole query so ingestion never swaps the file mid-query
            cur = self._reader().cursor()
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
        truncated = len(raw) > max_rows
        rows = [[_json_value(v) for v in r] for r in raw[:max_rows]]
        return QueryResult(columns, types, rows, truncated, time.perf_counter() - start, clean)

    def scalar(self, sql: str):
        res = self.query(sql, max_rows=1)
        return res.rows[0][0] if res.rows and res.rows[0] else None

    def existing_tables(self) -> set[str]:
        try:
            return {r[0] for r in self.query("SELECT table_name FROM information_schema.tables", 10000).rows}
        except QueryError:
            return set()

    def drop(self, names: list[str]) -> None:
        if not names:
            return
        with self._writer() as con:
            for n in names:
                con.execute(f"DROP TABLE IF EXISTS {quote(n)}")

    # ---- ingestion ----------------------------------------------------------
    def ingest(self, path: Path, taken: set[str]) -> list[TableInfo]:
        """Load one CSV/TSV/Excel file. `taken` = table names used by other files."""
        ext = path.suffix.lower()
        stem = sql_name(path.stem, "table")
        sheets: list[tuple[str | None, Path, bool]] = []  # (sheet, csv path, is_temp)
        tmpdir = Path(tempfile.mkdtemp(prefix="manthan_"))
        try:
            if ext in (".xlsx", ".xlsm"):
                sheets = self._excel_to_csv(path, tmpdir)
            else:
                sheets = [(None, path, False)]
            infos: list[TableInfo] = []
            for sheet, csv_path, _ in sheets:
                base = stem if (sheet is None or len(sheets) == 1) else f"{stem}__{sql_name(sheet, 'sheet')}"
                name = base
                i = 2
                while name in taken:
                    name = f"{base}_{i}"
                    i += 1
                taken.add(name)
                info = self._load_csv(csv_path, name, sheet, delim="\t" if ext == ".tsv" else None, tmpdir=tmpdir)
                if info is not None:
                    infos.append(info)
            return infos
        finally:
            for p in tmpdir.glob("*"):
                try:
                    p.unlink()
                except OSError:
                    pass
            try:
                tmpdir.rmdir()
            except OSError:
                pass

    @staticmethod
    def _excel_to_csv(path: Path, tmpdir: Path) -> list[tuple[str | None, Path, bool]]:
        import openpyxl

        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        out = []
        try:
            for idx, ws in enumerate(wb.worksheets):
                if getattr(ws, "sheet_state", "visible") != "visible":
                    continue
                rows = []
                for row in ws.iter_rows(values_only=True):
                    vals = ["" if v is None else _excel_cell(v) for v in row]
                    if any(v.strip() for v in vals):
                        rows.append(vals)
                if len(rows) < 2:
                    continue
                # header = first row (within the first 10) that fills at least half of the widest row
                width = max(len([v for v in r if v.strip()]) for r in rows[:50])
                start = 0
                for i, r in enumerate(rows[:10]):
                    if len([v for v in r if v.strip()]) >= max(2, width * 0.5):
                        start = i
                        break
                rows = rows[start:]
                ncols = max(len(r) for r in rows)
                while ncols > 0 and all(len(r) < ncols or not r[ncols - 1].strip() for r in rows):
                    ncols -= 1
                target = tmpdir / f"sheet{idx}.csv"
                with open(target, "w", newline="", encoding="utf-8") as fh:
                    writer = csv.writer(fh)
                    for r in rows:
                        r = (r + [""] * ncols)[:ncols]
                        writer.writerow(r)
                out.append((ws.title, target, True))
        finally:
            wb.close()
        return out

    def _load_csv(self, csv_path: Path, name: str, sheet: str | None, delim: str | None,
                  tmpdir: Path) -> TableInfo | None:
        opts = "header=true, all_varchar=true, sample_size=-1, null_padding=true, ignore_errors=true"
        if delim:
            opts += f", delim={lit(delim)}"
        with self._writer() as con:
            source = csv_path
            try:
                con.execute(f"CREATE OR REPLACE TEMP TABLE raw AS SELECT * FROM read_csv({lit(str(source))}, {opts})")
            except duckdb.Error:
                # Probably not UTF-8 (e.g. saved by Excel as Windows-1252): transcode and retry.
                text = csv_path.read_bytes().decode("cp1252", errors="replace")
                source = tmpdir / f"{name}_utf8.csv"
                source.write_text(text, encoding="utf-8")
                con.execute(f"CREATE OR REPLACE TEMP TABLE raw AS SELECT * FROM read_csv({lit(str(source))}, {opts})")
            raw_cols = [r[0] for r in con.execute("DESCRIBE raw").fetchall()]
            n_rows = con.execute("SELECT COUNT(*) FROM raw").fetchone()[0]
            if not raw_cols or n_rows == 0:
                return None
            # drop rows that are completely empty
            cond = " AND ".join(f"NULLIF(trim({quote(c)}), '') IS NULL" for c in raw_cols)
            con.execute(f"DELETE FROM raw WHERE {cond}")
            n_rows = con.execute("SELECT COUNT(*) FROM raw").fetchone()[0]
            if n_rows == 0:
                return None
            # Summary rows ("Total", "Grand Total", "Subtotal") would double every sum: skip them.
            total_rx = r"^\s*(grand\s*|sub\s*-?\s*)?totals?\s*:?\s*$"
            first = raw_cols[: min(3, len(raw_cols))]
            cond = " OR ".join(f"regexp_matches(lower(COALESCE({quote(c)}, '')), {lit(total_rx)})" for c in first)
            n_total = con.execute(f"SELECT COUNT(*) FROM raw WHERE {cond}").fetchone()[0]
            skipped = None
            if n_total and n_total <= max(3, 0.02 * n_rows):
                con.execute(f"DELETE FROM raw WHERE {cond}")
                n_rows -= n_total
                skipped = f"Skipped {n_total} total row{'s' if n_total != 1 else ''} (like \"Total\") so sums are not counted twice."

            used: set[str] = set()
            select_parts, columns, fixes = [], [], ([skipped] if skipped else [])
            for i, col in enumerate(raw_cols):
                original = col if not re.fullmatch(r"column\d+", col) else f"Column {i + 1}"
                cname = sql_name(original, f"col_{i + 1}")
                base, k = cname, 2
                while cname in used:
                    cname = f"{base}_{k}"
                    k += 1
                used.add(cname)
                expr, ctype, fix = self._decide_type(con, quote(col), original)
                if fix:
                    fixes.append(fix)
                select_parts.append(f"{expr} AS {quote(cname)}")
                columns.append(ColumnInfo(cname, original, ctype))
            con.execute(f"CREATE OR REPLACE TABLE {quote(name)} AS SELECT {', '.join(select_parts)} FROM raw")
            con.execute("DROP TABLE raw")
            self._profile(con, name, columns, n_rows)
        return TableInfo(name, sheet, n_rows, columns, fixes)

    def _decide_type(self, con, q: str, original: str) -> tuple[str, str, str | None]:
        base = f"NULLIF(trim({q}), '')"
        num = (f"TRY_CAST(regexp_replace(regexp_replace({base}, '^\\((.*)\\)$', '-\\1'), '{NUM_CLEAN}', '', 'g') "
               f"AS DOUBLE)")
        row = con.execute(f"""SELECT COUNT({base}), COUNT({num}), COUNT(TRY_CAST({base} AS DOUBLE)),
                  COUNT(*) FILTER (WHERE {num} IS NOT NULL AND {num} <> floor({num})),
                  COUNT(*) FILTER (WHERE regexp_matches({base}, '^0[0-9]+$')),
                  COUNT(*) FILTER (WHERE {base} LIKE '%\\%%' ESCAPE '\\'),
                  COUNT(*) FILTER (WHERE {q} <> trim({q})),
                  MAX(abs({num})),
                  COUNT(*) FILTER (WHERE regexp_matches({base},
                      '^([0-9]{{1,4}}[-/. ][0-9A-Za-z]{{1,9}}|[A-Za-z]{{3,9}} [0-9]{{1,2}},? [0-9]{{2,4}})'))
                  FROM raw""").fetchone()
        nn, n_num, n_plain, n_frac, n_lead0, n_pct, n_space, max_abs, n_datelike = row
        if nn == 0:
            return base, "text", None
        if n_num >= 0.95 * nn and n_lead0 <= 0.2 * nn:
            is_int = n_frac == 0 and (max_abs or 0) < 9e15
            expr = f"CAST({num} AS BIGINT)" if is_int else num
            fix = None
            cleaned = n_num - n_plain
            if cleaned > 0:
                what, example = ("percent signs", "85%") if n_pct else ("commas or currency signs", "1,200")
                fix = f'{original}: {cleaned} value(s) had {what} (e.g. "{example}") and were read as numbers.'
            if n_num < nn:
                bad = nn - n_num
                fix = (fix + " " if fix else "") + f"{original}: {bad} value(s) were not numbers and were left blank."
            return expr, "integer" if is_int else "number", fix
        # dates (only tried when the values look like dates, to keep big files fast)
        counts = [(0, DATE_FORMATS[0])]
        for fmt in (DATE_FORMATS if n_datelike >= 0.95 * nn else []):
            c = con.execute(f"SELECT COUNT(try_strptime({base}, {lit(fmt)})) FROM raw").fetchone()[0]
            counts.append((c, fmt))
        best = max(c for c, _ in counts)
        if best >= 0.95 * nn and best > 0:
            tied = [fmt for c, fmt in counts if c == best]
            if self.day_first:
                fmt = next((f for f in tied if f in DAY_FIRST), tied[0])
            else:
                fmt = next((f for f in tied if f not in DAY_FIRST), tied[0])
            parsed = f"try_strptime({base}, {lit(fmt)})"
            has_time = con.execute(f"SELECT COUNT(*) FILTER (WHERE CAST({parsed} AS TIME) <> TIME '00:00:00') "
                                   f"FROM raw").fetchone()[0]
            fix = None
            if fmt not in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
                human = (fmt.replace("%d", "day").replace("%m", "month").replace("%Y", "year").replace("%y", "yy")
                         .replace("%b", "Mon").replace("%B", "Month").replace("%H", "hh").replace("%M", "mm")
                         .replace("%S", "ss").replace("%I", "hh").replace("%p", "am/pm"))
                fix = f"{original}: dates read as {human}" + (
                    " (day first, as several formats fitted)." if fmt in DAY_FIRST and len(tied) > 1 else ".")
            if has_time:
                return parsed, "timestamp", fix
            return f"CAST({parsed} AS DATE)", "date", fix
        fix = f"{original}: removed extra spaces around {n_space} value(s)." if n_space else None
        return base, "text", fix

    @staticmethod
    def _profile(con, name: str, columns: list[ColumnInfo], n_rows: int) -> None:
        t = quote(name)
        for c in columns:
            q = quote(c.name)
            if c.type in ("integer", "number"):
                r = con.execute(f"SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}), MIN({q}), MAX({q}), AVG({q}) "
                                f"FROM {t}").fetchone()
                c.n_null, c.n_distinct, c.min, c.max, c.mean = r[0], r[1], r[2], r[3], r[4]
            elif c.type in ("date", "timestamp"):
                r = con.execute(f"SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}), MIN({q}), MAX({q}) FROM {t}").fetchone()
                c.n_null, c.n_distinct, c.min, c.max = r
            else:
                r = con.execute(f"SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}) FROM {t}").fetchone()
                c.n_null, c.n_distinct = r
                c.examples = [x[0] for x in con.execute(
                    f"SELECT {q}, COUNT(*) n FROM {t} WHERE {q} IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1 LIMIT 4"
                ).fetchall()]
            c.role = _role(c, n_rows)


def _role(c: ColumnInfo, n_rows: int) -> str:
    if c.type in ("date", "timestamp"):
        return "date"
    if c.type in ("integer", "number"):
        if ID_NAME.search(c.name) and c.type == "integer":
            return "id"
        if re.search(r"(^|_)(year|yr|month|week|day|quarter|qtr)$", c.name):
            return "period"
        return "measure"
    non_null = n_rows - c.n_null
    if non_null == 0:
        return "text"
    if ID_NAME.search(c.name) and c.n_distinct > 0.8 * non_null:
        return "id"
    if 1 <= c.n_distinct <= max(60, int(0.3 * non_null)) and c.n_distinct < non_null or c.n_distinct <= 12:
        return "category"
    return "text"


def _excel_cell(v) -> str:
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d") if v.time() == dt.time(0) else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float):
        return repr(v) if not v.is_integer() else str(int(v))
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return str(v)


def schema_text(tables: list[dict], number_style: str = "international", limit_tables: int = 8,
                compact: bool = False) -> str:
    """Description of the tables for the model's prompt. compact=True: one line per table."""
    from manthan.numbers import fmt_number

    if compact:
        return "\n".join(f"TABLE {t['name']}(" + ", ".join(f"{c['name']} {c['type'].upper()}" for c in t["columns"][:40]) + ")"
                         for t in tables[:limit_tables])
    blocks = []
    for t in tables[:limit_tables]:
        lines = [f"TABLE {t['name']}  (from {t['file_name']}{' / ' + t['sheet'] if t.get('sheet') else ''}, "
                 f"{fmt_number(t['n_rows'], number_style)} rows)"]
        for c in t["columns"][:40]:
            label = c["name"] + (f' ("{c["original"]}")' if sql_name(c["original"]) != c["name"] else "")
            if c["type"] in ("integer", "number"):
                rng = f"{fmt_number(c['min'], number_style)} to {fmt_number(c['max'], number_style)}" \
                    if c.get("min") is not None else "all blank"
                lines.append(f"  {label} {c['type'].upper()} [{rng}]")
            elif c["type"] in ("date", "timestamp"):
                lines.append(f"  {label} {c['type'].upper()} [{c.get('min')} to {c.get('max')}]")
            else:
                ex = ", ".join(str(e) for e in (c.get("examples") or [])[:4])
                more = c.get("n_distinct", 0) - len(c.get("examples") or [])
                lines.append(f"  {label} TEXT  e.g. {ex}" + (f" (+{more} more)" if more > 0 else ""))
        if len(t["columns"]) > 40:
            lines.append(f"  ... {len(t['columns']) - 40} more columns")
        blocks.append("\n".join(lines))
    if len(tables) > limit_tables:
        blocks.append(f"(+{len(tables) - limit_tables} more tables: "
                      + ", ".join(t["name"] for t in tables[limit_tables:limit_tables + 20]) + ")")
    return "\n".join(blocks)
