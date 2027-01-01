"""The window's API (without opening a window), the generated page, and the command line."""

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from manthan import app as app_mod
from manthan import cli
from manthan.app import Api, build_html

ROOT = Path(__file__).resolve().parent.parent


class Pump:
    def __init__(self):
        self.events = []
        self.window = None

    def push(self, e):
        self.events.append(e)


@pytest.fixture()
def api(loaded):
    app_mod._STATE["core"] = loaded
    pump = Pump()
    return Api(pump), pump


def test_api_init_and_data(api, loaded):
    a, _ = api
    d = a.init()
    assert d["status"]["chat_ready"] and d["status"]["embed_ready"]
    assert {i["kind"] for i in d["insights"]} == {"ratna", "vish"}
    assert d["sample_dir"]
    srcs = a.sources()
    assert srcs[0]["n_files"] == 9 and not srcs[0]["n_errors"]
    ins = a.insights()[0]
    proof = a.proof(ins["id"])
    assert proof["columns"] and "rows" in proof
    assert a.open_url("file:///etc/passwd") is False
    assert a.open_home("../..") is False
    assert a.open_file(999999) is False


def test_api_send_streams_to_done(api):
    a, pump = api
    r = a.send(None, "What was the total revenue for Mumbai in July?", False)
    assert r["chat_id"]
    busy = a.send(r["chat_id"], "second question", False)
    assert "error" in busy or "chat_id" in busy
    for _ in range(200):
        if any(e["type"] == "done" for e in pump.events):
            break
        time.sleep(0.05)
    done = next(e for e in pump.events if e["type"] == "done")
    assert "trace" not in done["meta"]
    msgs = a.messages(r["chat_id"])
    assert msgs[-1]["role"] == "assistant" and "trace" not in msgs[-1]["meta"]


def test_api_memory_and_settings(api):
    a, _ = api
    mem = a.memory_add("I like short answers")
    assert mem[0]["text"] == "I like short answers"
    mem = a.memory_update(mem[0]["id"], "I like very short answers")
    assert mem[0]["text"] == "I like very short answers"
    assert a.memory_delete(mem[0]["id"]) == []
    s = a.set_setting("theme", "dark")
    assert s["theme"] == "dark"
    with pytest.raises(KeyError):
        a.set_setting("not_a_setting", 1)


def test_api_is_not_a_back_door(api):
    a, _ = api
    public = [n for n in dir(a) if not n.startswith("_")]
    assert "core" not in public and "store" not in public
    assert not any(hasattr(getattr(a, n), "db") for n in public)


def test_page_is_self_contained():
    html = build_html("light")
    assert "/*CSS*/" not in html and "/*JS*/" not in html
    assert "connect-src 'none'" in html
    assert not re.search(r"<(script|link|img)[^>]+(src|href)=[\"']https?://", html)
    assert html.count("</script>") == 1
    assert len(html.encode("utf-8")) < 1_500_000   # WebView2's NavigateToString limit is 2 MB


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_markdown_renderer_escapes_html():
    script = ROOT / "tests" / "js" / "md_test.mjs"
    proc = subprocess.run(["node", str(script), str(ROOT / "manthan" / "ui" / "md.js"), str(ROOT / "manthan" / "ui" / "chart.js")],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_cli_doctor_json(home, capsys):
    code = cli.main(["doctor", "--json"])
    out = json.loads(capsys.readouterr().out)
    names = {c["check"] for c in out["checks"]}
    assert "Python 3.10+" in names and "package duckdb" in names
    assert code == 0


def test_cli_sample_insights_and_offline_ask(home, capsys, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9")        # nothing listens there: forces offline mode
    from manthan.config import Settings

    Settings().set("start_ollama", False)
    assert cli.main(["sample"]) == 0
    assert cli.main(["insights", "--vish"]) == 0
    out = capsys.readouterr().out
    assert "duplicate rows" in out and "suspicious value" in out
    assert cli.main(["ask", "--json", "What did the dairy say about milk prices?"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["meta"]["kind"] == "offline" and data["meta"]["sources"][0]["file"].startswith("supplier_call")


def test_cli_module_entry(home):
    proc = subprocess.run([sys.executable, "-m", "manthan", "--version"], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and "manthan" in proc.stdout
