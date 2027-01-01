"""Screenshots for the README and website, using REAL answers recorded by CI.

CI runs Qwen3 on GitHub's machines and publishes the transcript to the website
(data/ci-run.json). This script loads the sample data, puts those recorded answers into
a chat exactly as the model wrote them (the SQL is re-run here so the result tables are
real too), opens the real window and takes screenshots. No answer text is invented.

    python scripts/shots_from_ci.py [path-or-url-of-ci-run.json]
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
HOME = Path.home() / ".manthan_shots"
OUT = ROOT / "site" / "img"
SHOT_PS1 = ROOT / "scripts" / "window_shot.ps1"  # Windows only: PrintWindow of the Manthan window
SRC = sys.argv[1] if len(sys.argv) > 1 else "https://utsav16.github.io/-Manthan_Ai/data/ci-run.json"

if HOME.exists():
    shutil.rmtree(HOME)
os.environ["MANTHAN_HOME"] = str(HOME)

from fakes import FakeOllama  # noqa: E402

from manthan import app  # noqa: E402
from manthan.core import Core  # noqa: E402
from manthan.tables import QueryError  # noqa: E402


def load_run() -> dict:
    if SRC.startswith("http"):
        with urllib.request.urlopen(SRC, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    else:
        data = json.loads(Path(SRC).read_text(encoding="utf-8"))
    runs = data.get("runs") or []
    run = next((r for r in runs if "ubuntu" in (r.get("runner") or "")), runs[0] if runs else None)
    if not run:
        raise SystemExit("no runs in the CI report yet")
    return run


def factory(home, emit):
    c = Core(home, emit=emit)
    fake = FakeOllama(models=(RUN["model"], RUN.get("embed_model", "nomic-embed-text")))
    c.ollama = c.indexer.ollama = c.searcher.ollama = c.brain.ollama = c.service.client = fake
    c.settings.set("start_ollama", False)
    c.settings.set("chat_model", RUN["model"])
    c.settings.set("number_style", "international")
    samples = home / "samples"
    shutil.copytree(app.config.package_dir() / "samples", samples)
    c.indexer.add_source(str(samples))
    c.indexer.scan()
    c.indexer.embed_pending()
    chat = c.store.new_chat("Questions answered by Qwen3 in CI")
    for q in RUN["questions"]:
        tools = []
        for sql in q.get("sql") or []:
            if not sql:
                continue
            try:
                res = c.tables.query(sql, max_rows=200).as_dict()
                tools.append({"name": "run_sql", "args": {"sql": sql}, "ok": True, "result": res})
            except QueryError as exc:
                tools.append({"name": "run_sql", "args": {"sql": sql}, "ok": False, "error": str(exc)})
        hits = [h for h in c.searcher.search(q["question"]) if h.kind == "doc"]
        sources = [dict(h.as_dict(), tag=f"S{i}") for i, h in enumerate(hits, 1)]
        c.store.add_message(chat, "user", q["question"])
        c.store.add_message(chat, "assistant", q["answer"], {
            "kind": "answer", "tools": tools, "sources": sources, "verify": q.get("verify"),
            "seconds": q.get("seconds"), "tok_per_s": q.get("tok_per_s"), "model": RUN["model"],
            "search_mode": q.get("search_mode") or "hybrid"})
    return c


def shot(name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SHOT_PS1),
                    "-Out", str(OUT / f"{name}.png")], check=False)
    print("screenshot", name, flush=True)


TOUR = [
    (5, "document.querySelector('.chat-item').click()"),
    (3, "(() => { const s = document.querySelectorAll('.steps'); if (s[0]) s[0].open = true; "
        "const t = document.querySelector('.result-wrap'); if (t) t.open = true; "
        "document.querySelector('#scroller').scrollTop = 0; })()"),
    (2, "shot:answer"),
    (1, "(() => { const m = document.querySelectorAll('.msg.bot'); if (m[1]) m[1].scrollIntoView(); "
        "document.querySelectorAll('.tab')[1].click(); })()"),
    (2, "document.querySelector('.insight .linkish').click()"),
    (3, "shot:findings"),
    (1, "document.querySelector('[aria-label=\"Switch theme\"]').click()"),
    (1, "(() => { const m = document.querySelectorAll('.msg.bot'); if (m[2]) m[2].scrollIntoView(); "
        "document.querySelectorAll('.tab')[0].click(); })()"),
    (2, "shot:dark"),
    (1, "document.querySelector('[aria-label=\"Switch theme\"]').click()"),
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
    RUN = load_run()
    print(f"using the CI run: {RUN['model']} on {RUN['os']}, {len(RUN['questions'])} questions")
    threading.Thread(target=tour, daemon=True).start()
    app.run(core_factory=factory)
