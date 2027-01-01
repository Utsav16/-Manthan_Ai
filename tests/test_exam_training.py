"""Pariksha (the exam) and the training-data export."""

import json
from pathlib import Path

import pytest

from manthan.exam import ExamQuestion, grade, make_questions, run_exam
from manthan.training import export_dataset, kaggle_notebook

TEMPLATE = Path(__file__).parent / "data" / "qwen3_chat_template.jinja"


def test_exam_questions_have_exact_answers(loaded):
    qs = make_questions(loaded.tables, loaded.store.tables(), n=12, seed=7)
    assert len(qs) == 12
    assert len({q.question for q in qs}) == 12
    for q in qs:
        res = loaded.tables.query(q.sql)
        assert res.rows, q.sql
    again = make_questions(loaded.tables, loaded.store.tables(), n=12, seed=7)
    assert [q.question for q in again] == [q.question for q in qs]   # same seed, same exam


def test_grading():
    num = ExamQuestion("q", "", "number", 4820113.0, "t")
    assert grade(num, "It was 48,20,113 rupees.")
    assert grade(num, "About 48.2 lakh.")
    assert not grade(num, "It was 4,000.")
    txt = ExamQuestion("q", "", "text", "Delhi", "t")
    assert grade(txt, "delhi leads") and not grade(txt, "Mumbai")
    mon = ExamQuestion("q", "", "month", "2025-10-01", "t")
    assert grade(mon, "October 2025 was best") and grade(mon, "Oct 2025") and not grade(mon, "November 2025")


def test_exam_runs_with_the_fake_model(loaded):
    qs = [q for q in make_questions(loaded.tables, loaded.store.tables(), n=12, seed=7)
          if q.question.startswith("What is the total Revenue")][:2]
    summary = run_exam(loaded.brain, qs)
    assert summary["total"] == len(qs) and summary["score"] == len(qs)
    assert all(r["used_sql"] for r in summary["results"])


def test_export_training_data(loaded, tmp_path):
    chat = loaded.store.new_chat()
    res = loaded.brain.answer("What was the total revenue for Jaipur in March?", chat_id=chat)
    loaded.store.set_feedback(res["message_id"], -1, "Jaipur made the number shown in the table, for March 2025.")
    out = export_dataset(loaded.store, loaded.tables, loaded.settings, tmp_path / "training", n_synthetic=20)
    assert out["from_feedback"] == 1 and out["from_exam"] >= 15
    lines = (tmp_path / "training" / "train.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    fb = next(r for r in records if r["source"] == "feedback")
    assert fb["messages"][-1]["content"].startswith("Jaipur made")
    assert any(m["role"] == "tool" for m in fb["messages"])
    ex = next(r for r in records if r["source"] == "exam")
    call = ex["messages"][2]["tool_calls"][0]["function"]
    assert call["name"] == "run_sql" and call["arguments"]["sql"].startswith("SELECT")
    nb = json.loads((tmp_path / "training" / "manthan_train.ipynb").read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4 and any("save_pretrained_gguf" in "".join(c["source"]) for c in nb["cells"])


def test_exported_records_render_with_the_qwen3_template(loaded, tmp_path):
    jinja2 = pytest.importorskip("jinja2")
    out = export_dataset(loaded.store, loaded.tables, loaded.settings, tmp_path / "training", n_synthetic=5)
    env = jinja2.Environment(loader=jinja2.BaseLoader(), keep_trailing_newline=True)
    env.filters["tojson"] = lambda v, **kw: json.dumps(v, ensure_ascii=False)
    tpl = env.from_string(TEMPLATE.read_text(encoding="utf-8"))
    rec = json.loads(Path(out["path"]).read_text(encoding="utf-8").splitlines()[0])
    text = tpl.render(messages=rec["messages"], tools=rec["tools"], add_generation_prompt=False)
    assert "<tool_call>" in text and "run_sql" in text and "<tool_response>" in text
    assert text.count("<|im_start|>assistant") == 2


def test_notebook_cells_are_valid_python():
    import ast

    for cell in kaggle_notebook()["cells"]:
        if cell["cell_type"] == "code":
            src = "".join(cell["source"])
            ast.parse("\n".join(line for line in src.splitlines() if not line.startswith("%")))
