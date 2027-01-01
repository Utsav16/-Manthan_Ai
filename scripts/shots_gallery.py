"""Screenshots of the database screens for the README and website (Windows).

Uses a neutral folder (C:/ManthanDemo by default) so no personal paths appear in the images,
a made-up SQLite shop database, and a few example AI queries sent through the real query
router (some allowed, some refused) so the query log has something to show.

    python scripts/shots_gallery.py
"""

from __future__ import annotations

import os
import random
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
DEMO = Path(os.environ.get("MANTHAN_DEMO_DIR", "C:/ManthanDemo"))
HOME = DEMO / "home"
DB = DEMO / "shop.sqlite"
OUT = ROOT / "site" / "img"
if DEMO.exists():
    shutil.rmtree(DEMO)
HOME.mkdir(parents=True)
os.environ["MANTHAN_HOME"] = str(HOME)

from fakes import FakeOllama  # noqa: E402

from manthan import app  # noqa: E402
from manthan.core import Core  # noqa: E402
from manthan.tables import QueryError  # noqa: E402


def make_db() -> None:
    con = sqlite3.connect(DB)
    rnd = random.Random(3)
    con.executescript("""
        CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT, email TEXT, phone TEXT, city TEXT, password_hash TEXT);
        CREATE TABLE orders(id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, placed TEXT, status TEXT);
    """)
    cities = ["Delhi", "Pune", "Jaipur"]
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)",
                    [(i, f"Person {i}", f"p{i}@example.com", f"98{i:08d}", cities[i % 3], f"h{i}") for i in range(1, 201)])
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)",
                    [(i, rnd.randint(1, 200), round(rnd.uniform(50, 900), 2), f"2025-{1 + i % 12:02d}-{1 + i % 28:02d}",
                      rnd.choice(["paid", "refunded", "pending"])) for i in range(1, 3001)])
    con.commit()
    con.close()


def factory(home, emit):
    c = Core(home, emit=emit)
    fake = FakeOllama()
    c.ollama = c.indexer.ollama = c.searcher.ollama = c.brain.ollama = c.service.client = fake
    c.settings.set("start_ollama", False)
    c.settings.set("chat_model", "qwen3:1.7b")
    c.settings.set("number_style", "international")
    shutil.copytree(app.config.package_dir() / "samples", home / "samples")
    c.indexer.add_source(str(home / "samples"))
    c.indexer.scan()
    res = c.databases.add("sqlite", "shop", {"path": str(DB)}, None, [{"table": "main.customers"}, {"table": "main.orders"}])
    alias = c.databases.engine(res["id"]).alias
    for sql in ("SELECT city, COUNT(*) AS customers FROM shop__customers GROUP BY 1 ORDER BY 2 DESC",
                "SELECT status, round(SUM(amount), 2) AS total FROM shop__orders GROUP BY 1 ORDER BY 2 DESC",
                "SELECT password_hash FROM shop__customers LIMIT 5",
                f"SELECT * FROM {alias}.main.customers",
                "DELETE FROM shop__orders WHERE status = 'refunded'",
                "SELECT email, COUNT(*) AS orders FROM shop__orders o JOIN shop__customers c ON c.id = o.customer_id "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 5"):
        try:
            c.router.query(sql, who="ai")
        except QueryError:
            pass
    return c


def shot(name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "scripts" / "window_shot.ps1"), "-Out", str(OUT / f"{name}.png")], check=False)
    print("screenshot", name, flush=True)


TOUR = [
    (5, "document.querySelectorAll('.ghost-btn')[0].click()"),
    (3, "shot:db_sources"),
    (1, "[...document.querySelectorAll('.modal .btn')].find(b => b.textContent === 'Tables & privacy').click()"),
    (3, "(() => { const l = [...document.querySelectorAll('.modal .linkish')].filter(b => b.textContent === 'Columns'); if (l[0]) l[0].click(); })()"),
    (2, "shot:db_privacy"),
    (1, "[...document.querySelectorAll('.modal .btn')].find(b => b.textContent === 'Cancel').click()"),
    (2, "[...document.querySelectorAll('.modal .linkish')].find(b => b.textContent.startsWith('Show the query')).click()"),
    (2, "shot:query_log"),
]


def tour():
    import webview

    while not webview.windows:
        time.sleep(0.2)
    win = webview.windows[0]
    win.events.loaded.wait(30)
    for wait, js in TOUR:
        time.sleep(wait)
        if js.startswith("shot:"):
            shot(js[5:])
        else:
            win.evaluate_js(js)
    time.sleep(1)
    win.destroy()


if __name__ == "__main__":
    make_db()
    threading.Thread(target=tour, daemon=True).start()
    try:
        app.run(core_factory=factory)
    finally:
        shutil.rmtree(DEMO, ignore_errors=True)
