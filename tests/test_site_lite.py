"""The website's in-browser checker (site/lite.js) must agree with the app (manthan/insights.py)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_lite_matches_the_app(loaded, samples):
    proc = subprocess.run(["node", str(ROOT / "tests" / "js" / "lite_run.mjs"), str(ROOT / "site" / "lite.js"),
                           str(samples / "sales.csv")], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr
    lite = json.loads(proc.stdout)
    assert lite["n"] == 5214
    js, py = {}, {}
    for i in lite["items"]:
        js.setdefault(i["code"], set()).add(i["title"])
    for i in loaded.store.insights():
        if i["table_name"] == "sales":
            py.setdefault(i["code"], set()).add(i["title"])
    for code in ("duplicates", "outliers", "date_gaps", "blanks", "headline", "spike", "trend", "top_share", "best_worst",
                 "cleaned"):
        assert js.get(code) == py.get(code), (code, js.get(code), py.get(code))
    norm = lambda titles: [sorted(t.split(" look like")[0].split(" / ")) for t in titles]  # noqa: E731
    assert norm(js["case_variants"]) == norm(py["case_variants"])
