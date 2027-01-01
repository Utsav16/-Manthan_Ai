"""Connected databases (SQLite and DuckDB files here; PostgreSQL and MySQL run in CI):
read-only, masked/hidden columns, allowlisted views, audit log, training privacy."""

from __future__ import annotations

import json
import random
import sqlite3

import duckdb
import pytest

from manthan.databases import DatabaseError, DatabaseManager, sql_references, suggest_policy
from manthan.tables import QueryError


def _sqlite_extension_available() -> bool:
    try:
        con = duckdb.connect()
        try:
            con.execute("LOAD sqlite")
        except duckdb.Error:
            con.execute("INSTALL sqlite")
            con.execute("LOAD sqlite")
        return True
    except duckdb.Error:
        return False


needs_sqlite = pytest.mark.skipif(not _sqlite_extension_available(), reason="DuckDB sqlite extension unavailable (offline?)")


@pytest.fixture()
def shop(tmp_path):
    path = tmp_path / "shop.sqlite"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT, email TEXT, city TEXT, password_hash TEXT);
        CREATE TABLE orders(id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, placed TEXT, status TEXT);
        CREATE TABLE secrets_internal(id INTEGER PRIMARY KEY, note TEXT);
    """)
    rnd = random.Random(3)
    cities = ["Delhi", "Pune", "Jaipur"]
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?)",
                    [(i, f"Person {i}", f"p{i}@example.com", cities[i % 3], f"hash{i}") for i in range(1, 201)])
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)",
                    [(i, rnd.randint(1, 200), round(rnd.uniform(50, 900), 2), f"2025-{1 + i % 12:02d}-{1 + i % 28:02d}",
                      rnd.choice(["paid", "refunded", "pending"])) for i in range(1, 3001)])
    con.execute("INSERT INTO secrets_internal VALUES (1, 'do not show')")
    con.commit()
    total = con.execute("SELECT SUM(amount) FROM orders").fetchone()[0]
    con.close()
    return path, total


def test_policies_and_parser():
    assert suggest_policy("email") == "mask" and suggest_policy("phone_number") == "mask"
    assert suggest_policy("password_hash") == "hide" and suggest_policy("api_key") == "hide"
    assert suggest_policy("amount") == "show" and suggest_policy("city") == "show"
    tables, ctes, funcs = sql_references("WITH t AS (SELECT * FROM a) SELECT * FROM t JOIN b ON t.x = b.x "
                                         "WHERE y IN (SELECT y FROM c)")
    assert tables == {"a", "t", "b", "c"} and ctes == {"t"} and not funcs
    assert sql_references("SELECT * FROM read_csv('x.csv')")[2] == {"read_csv"}
    with pytest.raises(QueryError):
        sql_references("DELETE FROM a")


@needs_sqlite
def test_sqlite_database_is_read_only_masked_and_allowlisted(core, shop):
    path, total = shop
    found = DatabaseManager.inspect("sqlite", {"path": str(path)}, None)
    assert {t["table"] for t in found} == {"main.customers", "main.orders", "main.secrets_internal"}
    cust = next(t for t in found if t["table"] == "main.customers")
    assert {c["name"]: c["policy"] for c in cust["columns"]}["email"] == "mask"
    res = core.databases.add("sqlite", "shop", {"path": str(path)}, None,
                             [{"table": "main.customers"}, {"table": "main.orders"}])
    assert res["tables"] == 2
    r = core.router
    emails = [row[0] for row in r.query("SELECT email FROM shop__customers LIMIT 5", who="ai").rows]
    assert all(e.startswith("masked-") for e in emails) and len(set(emails)) == 5   # stable pseudonyms
    assert r.query("SELECT COUNT(DISTINCT email) FROM shop__customers", who="ai").rows[0][0] == 200
    assert abs(r.query("SELECT SUM(amount) FROM shop__orders", who="ai").rows[0][0] - total) < 1e-6
    guess = r.query("SELECT 'masked-' || left(md5('p1@example.com'), 8)", who="ai").rows[0][0]   # unsalted guess
    assert r.query(f"SELECT COUNT(*) FROM shop__customers WHERE email = '{guess}'", who="ai").rows[0][0] == 0
    alias = core.databases.engine(res["id"]).alias
    for bad in ("SELECT password_hash FROM shop__customers",            # hidden column
                "SELECT * FROM duckdb_views()",                          # view definitions (and the salt) stay private
                f"SELECT * FROM {alias}.main.customers",                # the raw table, by name
                "SELECT * FROM secrets_internal",                        # a table that was not ticked
                "SELECT * FROM information_schema.tables",
                "SELECT * FROM duckdb_tables()",
                "SELECT * FROM read_csv('C:/Windows/win.ini')",
                "DELETE FROM shop__orders",
                "SELECT 1; DROP TABLE shop__orders",
                "SELECT * FROM shop__orders o JOIN sales s ON TRUE"):      # no joins across sources
        with pytest.raises(QueryError):
            r.query(bad, who="ai")
    log = [json.loads(line) for line in (core.home / "logs" / "queries.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(e["ok"] and e["source"] == "database:shop" for e in log)
    assert sum(1 for e in log if not e["ok"]) >= 8
    refused = {e["sql"]: e["source"] for e in log if not e["ok"]}
    assert refused["DELETE FROM shop__orders"] == "database:shop"            # logged against the database it aimed at
    assert refused[f"SELECT * FROM {alias}.main.customers"] == "database:shop"
    names = {t["name"] for t in core.store.tables()}
    assert {"shop__customers", "shop__orders"} <= names and "shop__secrets_internal" not in names
    assert [i for i in core.store.insights() if i["table_name"] == "shop__orders"]       # Ratna & Vish ran
    hits = core.searcher.search("orders amount status refunded")
    assert any(h.locator == "table shop__orders" for h in hits)


@needs_sqlite
def test_the_ai_answers_from_the_database(core, shop):
    path, total = shop
    core.databases.add("sqlite", "shop", {"path": str(path)}, None, [{"table": "main.orders"}])
    core.ollama.sql_script = lambda messages: {"content": '{"sql": "SELECT SUM(amount) AS total FROM shop__orders"}'}
    res = core.brain.answer("What is the total order amount?", save=False)
    assert res["meta"]["tools"][0]["ok"]
    assert "shop__orders" in core.ollama.calls[0]["messages"][0]["content"]       # the schema was offered
    assert res["meta"]["verify"]["ok"]


@needs_sqlite
def test_reconnect_after_restart_and_remove(home, shop):
    from manthan.core import Core

    path, _ = shop
    a = Core(home)
    a.databases.add("sqlite", "shop", {"path": str(path)}, None, [{"table": "main.orders"}])
    a.close()
    b = Core(home)
    b.databases.connect_all()
    assert b.router.query("SELECT COUNT(*) FROM shop__orders", who="ai").rows[0][0] == 3000
    db_id = b.store.databases()[0]["id"]
    b.databases.remove(db_id)
    assert not b.store.databases() and "shop__orders" not in b.store.table_names()
    assert not any(s["path"].startswith("db://") for s in b.store.sources())
    with pytest.raises(QueryError):
        b.router.query("SELECT COUNT(*) FROM shop__orders", who="ai")
    b.close()


@needs_sqlite
def test_training_export_leaves_databases_out_unless_allowed(core, shop, tmp_path):
    from manthan.training import export_dataset

    path, _ = shop
    res = core.databases.add("sqlite", "shop", {"path": str(path)}, None, [{"table": "main.orders"}])
    out = export_dataset(core.store, core.router.internal(), core.settings, tmp_path / "t1", n_synthetic=30,
                         blocked=core.databases.blocked_views())
    assert "shop__orders" not in (tmp_path / "t1" / "train.jsonl").read_text(encoding="utf-8")
    core.databases.update_tables(res["id"], core.databases.config(res["id"]).tables, allow_training=True)
    export_dataset(core.store, core.router.internal(), core.settings, tmp_path / "t2", n_synthetic=30,
                   blocked=core.databases.blocked_views())
    assert "shop__orders" in (tmp_path / "t2" / "train.jsonl").read_text(encoding="utf-8")
    assert out["examples"] == 0


def test_duckdb_file_database(core, tmp_path):
    path = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE stock AS SELECT range AS sku, 'Bin ' || (range % 5) AS bin, (range % 17) AS qty "
                "FROM range(500)")
    con.close()
    res = core.databases.add("duckdb", "warehouse", {"path": str(path)}, None, [{"table": "main.stock"}])
    assert core.router.query("SELECT SUM(qty) FROM warehouse__stock", who="ai").rows[0][0] == sum(i % 17 for i in range(500))
    with pytest.raises(QueryError):
        core.router.query(f"SELECT * FROM {core.databases.engine(res['id']).alias}.main.stock", who="ai")


def test_errors_are_plain(core, tmp_path):
    with pytest.raises(DatabaseError, match="not found"):
        DatabaseManager.inspect("duckdb", {"path": str(tmp_path / "nope.duckdb")}, None)
    with pytest.raises(DatabaseError):
        core.databases.add("duckdb", "x", {"path": str(tmp_path / "nope.duckdb")}, None, [{"table": "main.t"}])


def test_password_never_reaches_the_store(core):
    db_id = core.store.add_database("pg", "postgres", {"host": "h", "user": "u", "password": "hunter2"}, [], False)
    raw = core.store.db.execute("SELECT params_json FROM databases WHERE id=?", (db_id,)).fetchone()[0]
    assert "hunter2" not in raw
