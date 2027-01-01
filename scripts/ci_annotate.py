"""Turn a pytest JUnit XML report (and an optional e2e JSON report) into GitHub annotations,
so results can be read from the public API without downloading logs."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def esc(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")


def junit(path: Path) -> None:
    if not path.exists():
        return
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root)
    total = sum(int(s.get("tests", 0)) for s in suites)
    failed = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
    skipped = sum(int(s.get("skipped", 0)) for s in suites)
    for case in root.iter("testcase"):
        for tag in ("failure", "error"):
            node = case.find(tag)
            if node is not None:
                msg = (node.get("message") or "") + "\n" + (node.text or "")[-1500:]
                print(f"::error title={case.get('classname')}.{case.get('name')}::{esc(msg)}")
    print(f"::notice title=tests::{total - failed - skipped} passed, {failed} failed, {skipped} skipped")


def e2e(path: Path) -> None:
    if not path.exists():
        print("::warning title=e2e::no report written")
        return
    r = json.loads(path.read_text(encoding="utf-8"))
    head = f"model {r['model']} on {r['os']} (Ollama {r.get('ollama_version')}); index {r.get('index_seconds')}s, embed {r.get('embed_seconds')}s"
    if r.get("exam"):
        head += f"; Pariksha {r['exam']['score']}/{r['exam']['total']} in {r['exam']['seconds']}s"
    print(f"::notice title=e2e summary::{esc(head)}")
    for q in r.get("questions", []):
        msg = (f"Q: {q['question']}\nA: {q['answer'][:700]}\nSQL: {q['sql']}\nverify: {q['verify']}\n"
               f"correct: {q['correct']} | {q['seconds']}s | {q['tok_per_s']} tok/s | sources: {q['sources']}")
        print(f"::notice title=e2e {q['kind']}::{esc(msg)}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        p = Path(arg)
        (e2e if p.suffix == ".json" else junit)(p)
