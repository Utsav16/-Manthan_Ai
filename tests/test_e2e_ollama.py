"""End to end with a REAL model in Ollama (runs in CI on Linux, macOS and Windows).

Skipped unless an Ollama server is reachable and has the model. Writes a JSON report
(questions, answers, SQL, speed, exam score) to $MANTHAN_E2E_REPORT for the website."""

from __future__ import annotations

import json
import os
import platform
import shutil
import time
from pathlib import Path

import pytest

from manthan.config import ollama_url_from_env
from manthan.exam import make_questions, run_exam
from manthan.numbers import find_numbers
from manthan.ollama import Ollama

from test_data import _truth_revenue

pytestmark = pytest.mark.ollama
MODEL = os.environ.get("MANTHAN_E2E_MODEL", "qwen3:1.7b")
EMBED = os.environ.get("MANTHAN_E2E_EMBED", "nomic-embed-text")
SAMPLES = Path(__file__).resolve().parent.parent / "manthan" / "samples"
OFFLINE = bool(os.environ.get("MANTHAN_E2E_OFFLINE"))
REPORT: dict = {"offline": OFFLINE, "model": MODEL, "embed_model": EMBED, "os": f"{platform.system()} {platform.release()}",
                "python": platform.python_version(), "started": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
                "questions": []}


def _record(kind, question, res, correct, expected=None):
    meta = res["meta"]
    REPORT["questions"].append({
        "kind": kind, "question": question, "answer": res["content"], "correct": correct, "expected": expected,
        "sql": [t["args"].get("sql") for t in meta.get("tools", []) if t["name"] == "run_sql"],
        "tools": [{"name": t["name"], "ok": t["ok"]} for t in meta.get("tools", [])],
        "verify": meta.get("verify"), "sources": [s["file"] for s in meta.get("sources", [])],
        "seconds": meta.get("seconds"), "tok_per_s": meta.get("tok_per_s"), "search_mode": meta.get("search_mode"),
    })


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    if OFFLINE:  # prove the machine really has no internet while Manthan answers
        import socket

        reachable = True
        try:
            socket.create_connection(("1.1.1.1", 443), timeout=3).close()
        except OSError:
            reachable = False
        REPORT["internet_reachable"] = reachable
        assert not reachable, "the offline test must run without internet"
    client = Ollama(ollama_url_from_env())
    if not client.is_up():
        pytest.skip("Ollama is not running")
    if not client.has_model(MODEL) or not client.has_model(EMBED):
        pytest.skip(f"models {MODEL} / {EMBED} are not downloaded")
    REPORT["ollama_version"] = client.version()
    home = tmp_path_factory.mktemp("e2e_home")
    os.environ["MANTHAN_HOME"] = str(home)
    from manthan.core import Core

    core = Core(home)
    for key, value in (("chat_model", MODEL), ("embed_model", EMBED), ("start_ollama", False),
                       ("number_style", "international")):
        core.settings.set(key, value)
    samples = home / "samples"
    shutil.copytree(SAMPLES, samples)
    t0 = time.perf_counter()
    core.indexer.add_source(str(samples))
    core.indexer.scan()
    REPORT["index_seconds"] = round(time.perf_counter() - t0, 1)
    t0 = time.perf_counter()
    REPORT["embedded"] = core.indexer.embed_pending()
    REPORT["embed_seconds"] = round(time.perf_counter() - t0, 1)
    core.ollama.warm(MODEL)
    yield core, samples
    core.close()
    out = os.environ.get("MANTHAN_E2E_REPORT")
    if out:
        Path(out).write_text(json.dumps(REPORT, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def _has_number(text, value):
    return any(abs(n.value - value) <= max(1.0, abs(value) * 0.005) for n in find_numbers(text))


def test_table_question_is_answered_from_sql(real):
    core, samples = real
    q = "What was the total revenue in Jaipur in March 2025?"
    truth = _truth_revenue(samples, "Jaipur", 3)
    res = core.brain.answer(q, save=False)
    ok = _has_number(res["content"], truth)
    if not ok:  # one retry in deep mode, like a user pressing "Think deeply"
        res = core.brain.answer(q, save=False, deep=True)
        ok = _has_number(res["content"], truth)
    _record("table", q, res, ok, truth)
    assert any(t["name"] == "run_sql" and t["ok"] for t in res["meta"]["tools"]), res["meta"]["tools"]
    assert ok, res["content"]


def test_document_question_finds_the_right_file(real):
    core, _ = real
    q = "What did the dairy supplier say about milk prices?"
    res = core.brain.answer(q, save=False)
    files = [s["file"] for s in res["meta"]["sources"]]
    _record("document", q, res, any(f.startswith("supplier_call") for f in files) and ("66" in res["content"] or "4" in res["content"]))
    assert files and files[0].startswith("supplier_call"), files
    assert res["content"].strip()


def test_mixed_question(real):
    core, _ = real
    q = "Which city brings the most revenue, and is there anything in my notes about that city?"
    res = core.brain.answer(q, save=False)
    _record("mixed", q, res, "delhi" in res["content"].lower())
    assert res["content"].strip()


def test_memory_is_instant(real):
    core, _ = real
    res = core.brain.answer("Remember that I manage the Jaipur outlet", save=False)
    assert "Saved to memory" in res["content"]
    assert core.store.memories()[-1]["text"] == "I manage the Jaipur outlet"


def test_pariksha(real):
    core, _ = real
    qs = make_questions(core.tables, core.store.tables(), n=int(os.environ.get("MANTHAN_E2E_EXAM", "6")), seed=7)
    summary = run_exam(core.brain, qs)
    REPORT["exam"] = {k: summary[k] for k in ("score", "total", "seconds", "model")}
    REPORT["exam"]["results"] = summary["results"]
    print(f"\nPariksha with {MODEL}: {summary['score']}/{summary['total']} in {summary['seconds']}s")
    assert summary["total"] == len(qs)
