"""Real PostgreSQL and MySQL servers (CI service containers). Skipped when no servers are configured.

Proves, against real servers: read-only login works, masked/hidden columns hold, raw tables are
unreachable, and Manthan blocks writes even when the login itself could write."""

from __future__ import annotations

import os

import duckdb
import pytest

from manthan.databases import DatabaseError, DatabaseManager
from manthan.tables import QueryError

pytestmark = pytest.mark.dbserver
RO_USER, RO_PASSWORD = "manthan_ro", 'r3ad"only;p@ss'   # awkward on purpose: quotes and semicolons


def _servers():
    out = []
    if os.environ.get("MANTHAN_PG_HOST"):
        out.append(("postgres", {"host": os.environ["MANTHAN_PG_HOST"], "port": int(os.environ.get("MANTHAN_PG_PORT", 5432)),
                                 "database": "shop", "user": "postgres"}, os.environ["MANTHAN_PG_PASSWORD"]))
    if os.environ.get("MANTHAN_MYSQL_HOST"):
        out.append(("mysql", {"host": os.environ["MANTHAN_MYSQL_HOST"], "port": int(os.environ.get("MANTHAN_MYSQL_PORT", 3306)),
                              "database": "shop", "user": "root"}, os.environ["MANTHAN_MYSQL_PASSWORD"]))
    return out


def _owner_con(kind, params, password):
    con = duckdb.connect()
    con.execute(f"INSTALL {kind}; LOAD {kind};")
    body = ", ".join([f"HOST '{params['host']}'", f"PORT {params['port']}", f"DATABASE '{params['database']}'",
                      f"USER '{params['user']}'", f"PASSWORD '{password}'"])
    con.execute(f"CREATE SECRET owner (TYPE {kind}, {body})")
    con.execute(f"ATTACH '' AS dst (TYPE {kind}, SECRET owner)")
    return con


@pytest.fixture(scope="module", params=_servers() or [None], ids=lambda p: p[0] if p else "none")
def server(request):
    if request.param is None:
        pytest.skip("no database servers configured")
    kind, owner, owner_pw = request.param
    con = _owner_con(kind, owner, owner_pw)
    run = "postgres_execute" if kind == "postgres" else "mysql_execute"
    con.execute(f"CALL {run}('dst', 'DROP TABLE IF EXISTS orders')")
    con.execute(f"CALL {run}('dst', 'DROP TABLE IF EXISTS customers')")
    con.execute("CREATE TABLE dst.customers AS SELECT range::INTEGER AS id, 'Person ' || range AS name, "
                "'p' || range || '@example.com' AS email, (['Delhi','Pune','Jaipur'])[(range % 3) + 1] AS city, "
                "'hash' || range AS password_hash FROM range(1, 201)")
    con.execute("CREATE TABLE dst.orders AS SELECT range::INTEGER AS id, ((range % 200) + 1)::INTEGER AS customer_id, "
                "round(50 + (range * 37 % 850), 2)::DOUBLE AS amount, CAST(DATE '2025-01-01' + INTERVAL (range % 365) DAY AS DATE) AS placed "
                "FROM range(1, 3001)")
    total = con.execute("SELECT SUM(amount) FROM dst.orders").fetchone()[0]
    if kind == "postgres":
        pw = RO_PASSWORD.replace("'", "''")
        con.execute(f"""CALL postgres_execute('dst', 'DROP ROLE IF EXISTS {RO_USER}')""")
        con.execute(f"""CALL postgres_execute('dst', 'CREATE ROLE {RO_USER} LOGIN PASSWORD ''{pw}''')""")
        con.execute(f"""CALL postgres_execute('dst', 'GRANT USAGE ON SCHEMA public TO {RO_USER}')""")
        con.execute(f"""CALL postgres_execute('dst', 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO {RO_USER}')""")
    else:
        con.execute(f"""CALL mysql_execute('dst', 'DROP USER IF EXISTS ''{RO_USER}''@''%''')""")
        con.execute(f"""CALL mysql_execute('dst', 'CREATE USER ''{RO_USER}''@''%'' IDENTIFIED BY ''{RO_PASSWORD}''')""")
        con.execute(f"""CALL mysql_execute('dst', 'GRANT SELECT ON shop.* TO ''{RO_USER}''@''%''')""")
    con.close()
    ro = dict(owner, user=RO_USER)
    yield {"kind": kind, "ro": ro, "owner": owner, "owner_pw": owner_pw, "total": total}


def _table(tables, name):
    return next(t["table"] for t in tables if t["name"] == name)


def test_read_only_login_masked_and_allowlisted(core, server):
    kind, ro = server["kind"], server["ro"]
    found = DatabaseManager.inspect(kind, ro, RO_PASSWORD)
    cust, orders = _table(found, "customers"), _table(found, "orders")
    res = core.databases.add(kind, "shop", ro, RO_PASSWORD, [{"table": cust}, {"table": orders}])
    r = core.router
    assert abs(r.query("SELECT SUM(amount) FROM shop__orders", who="ai").rows[0][0] - server["total"]) < 1e-6
    assert all(row[0].startswith("masked-") for row in r.query("SELECT email FROM shop__customers LIMIT 5", who="ai").rows)
    top = r.query("SELECT c.city, SUM(o.amount) AS total FROM shop__orders o JOIN shop__customers c ON c.id = o.customer_id "
                  "GROUP BY 1 ORDER BY 2 DESC", who="ai").rows
    assert len(top) == 3
    alias = core.databases.engine(res["id"]).alias
    for bad in ("SELECT password_hash FROM shop__customers", f"SELECT * FROM {alias}.{cust}",
                "DELETE FROM shop__orders", "SELECT * FROM postgres_query('x', 'select 1')"):
        with pytest.raises(QueryError):
            r.query(bad, who="ai")
    assert [i for i in core.store.insights() if i["table_name"] == "shop__orders"]


def test_writes_are_blocked_even_with_an_owner_login(core, server):
    kind, owner = server["kind"], server["owner"]
    found = DatabaseManager.inspect(kind, owner, server["owner_pw"])
    orders = _table(found, "orders")
    res = core.databases.add(kind, "owned", owner, server["owner_pw"], [{"table": orders}])
    eng = core.databases.engine(res["id"])
    with pytest.raises(duckdb.Error):     # the attachment itself is READ_ONLY
        eng.con.execute(f"DELETE FROM {eng.alias}.{orders}")
    with pytest.raises(QueryError):
        core.router.query("DELETE FROM owned__orders", who="ai")
    con = _owner_con(kind, owner, server["owner_pw"])
    assert con.execute("SELECT COUNT(*) FROM dst.orders").fetchone()[0] == 3000
    con.close()


def test_wrong_password_is_reported_without_leaking_it(server):
    with pytest.raises(DatabaseError) as err:
        DatabaseManager.inspect(server["kind"], server["ro"], "wrong-Pa55word!")
    assert "wrong-Pa55word!" not in str(err.value)
