"""Developer preview: open the real Manthan window with the test stand-in model.

For checking the UI on a machine without Ollama. Answers come from tests/fakes.py, not a
real model, so this is NOT a demo of answer quality.

    python scripts/dev_app.py            # uses ~/.manthan_dev
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("MANTHAN_HOME", str(Path.home() / ".manthan_dev"))

from fakes import FakeOllama  # noqa: E402

from manthan import app  # noqa: E402
from manthan.core import Core  # noqa: E402


def factory(home, emit):
    c = Core(home, emit=emit)
    fake = FakeOllama()
    c.ollama = c.indexer.ollama = c.searcher.ollama = c.brain.ollama = c.service.client = fake
    c.settings.set("start_ollama", False)
    c.settings.set("chat_model", "qwen3:1.7b")
    return c


ASK = ("(() => {{ const t = document.querySelector('#composer-input'); t.value = {q!r};"
       " t.dispatchEvent(new Event('input')); document.querySelector('#send-btn').click(); }})()")
TOUR = [  # (seconds to wait, JavaScript to run inside the window, or "shot:<name>") - used with --tour
    (4, "[...document.querySelectorAll('.card')].find(c => c.textContent.includes('Try sample data')).click()"),
    (9, ASK.format(q="What was the total revenue for Jaipur in March?")),
    (6, "document.querySelector('.steps') && (document.querySelector('.steps').open = true)"),
    (1, "shot:answer_light"),
    (1, "document.querySelector('[aria-label=\"Switch theme\"]').click()"),
    (1, ASK.format(q="What did the dairy say about milk prices?")),
    (5, "document.querySelectorAll('.tab')[1].click()"),
    (1, "document.querySelector('.insight .linkish').click()"),
    (3, "shot:doc_dark"),
    (1, "document.querySelectorAll('.ghost-btn')[1].click()"),
    (3, "shot:settings_model"),
    (1, "[...document.querySelectorAll('.modal nav button')].find(b => b.textContent.startsWith('Your data')).click()"),
    (3, "shot:settings_data"),
]
DB_FILE = str(Path.home() / "manthan_scratch" / "shop_demo.sqlite").replace("\\", "\\\\")
TOUR_DB = [
    (4, "[...document.querySelectorAll('.card')].find(c => c.textContent.includes('Try sample data')).click()"),
    (6, "document.querySelectorAll('.ghost-btn')[0].click()"),
    (2, "[...document.querySelectorAll('.modal .btn')].find(b => b.textContent === 'Connect a database').click()"),
    (1, "document.querySelector('[data-k=\"sqlite\"]').click()"),
    (1, "(() => { const i = document.querySelectorAll('.modal input[type=text]'); i[0].value = 'shop'; i[1].value = '" + DB_FILE + "';"
        " [...document.querySelectorAll('.modal .btn')].find(b => b.textContent.startsWith('Connect and')).click(); })()"),
    (3, "document.querySelectorAll('.modal .linkish')[0].click()"),
    (1, "shot:db_tables"),
    (1, "[...document.querySelectorAll('.modal .btn')].find(b => b.textContent.startsWith('Connect these')).click()"),
    (5, "shot:db_connected"),
    (1, "[...document.querySelectorAll('.modal .linkish')].find(b => b.textContent.startsWith('Show the query')).click()"),
    (2, "shot:db_log"),
]
SHOT = Path(os.environ.get("MANTHAN_SHOTS", str(Path.home() / "manthan_scratch")))


def tour():
    import time

    import webview

    while not webview.windows:
        time.sleep(0.2)
    win = webview.windows[0]
    win.events.loaded.wait(30)
    import subprocess

    for wait, js in (TOUR_DB if "--tour-db" in sys.argv else TOUR):
        time.sleep(wait)
        if js.startswith("shot:"):
            out = SHOT / f"{js[5:]}.png"
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / "window_shot.ps1"),
                            "-Out", str(out)], check=False)
            print("screenshot", out, flush=True)
            continue
        win.evaluate_js(js)
        print("tour step done:", js[:60], flush=True)


if __name__ == "__main__":
    if "--tour" in sys.argv or "--tour-db" in sys.argv:
        import threading

        threading.Thread(target=tour, daemon=True).start()
    raise SystemExit(app.run(debug="--debug" in sys.argv, core_factory=factory))
