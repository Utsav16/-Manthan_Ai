"""Pariksha: Manthan writes an exam from YOUR tables, with exact answers computed by SQL,
then measures how well the current model answers it. The same questions (with the
correct SQL) become training examples, so a fine-tuned model learns your schema."""

from __future__ import annotations

import datetime as dt
import random
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from manthan.insights import NON_ADDITIVE
from manthan.numbers import find_numbers, fmt_number
from manthan.tables import QueryError, TableStore, lit, quote

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


@dataclass
class ExamQuestion:
    question: str
    sql: str
    kind: str                  # number | text | month
    expected: object
    table: str
    answer_text: str = ""      # a model answer written from the exact result (for training data)
    meta: dict = field(default_factory=dict)


def _measures(t):
    return [c for c in t["columns"] if c["role"] == "measure" and not NON_ADDITIVE.search(c["name"])]


def _cats(t):
    return [c for c in t["columns"] if c["role"] == "category" and 2 <= (c.get("n_distinct") or 0) <= 40]


def _dates(t):
    return [c for c in t["columns"] if c["role"] == "date"]


def make_questions(tables: TableStore, table_meta: list[dict], n: int = 12, seed: int = 7,
                   style: str = "international") -> list[ExamQuestion]:
    rnd = random.Random(seed)
    out: list[ExamQuestion] = []
    kinds = ["total_by_cat", "total_in_month", "top_cat", "count_cat", "avg", "best_month"]
    usable = [t for t in table_meta if _measures(t) or _cats(t)]
    if not usable:
        return []
    attempts = 0
    while len(out) < n and attempts < n * 12:
        attempts += 1
        t = rnd.choice(usable)
        kind = kinds[attempts % len(kinds)]
        try:
            q = _one(tables, t, kind, rnd, style)
        except QueryError:
            q = None
        if q and all(q.question != o.question for o in out):
            out.append(q)
    return out


def _one(tables: TableStore, t: dict, kind: str, rnd: random.Random, style: str) -> ExamQuestion | None:
    name = quote(t["name"])
    ms, cs, ds = _measures(t), _cats(t), _dates(t)
    fmt = lambda v: fmt_number(round(v, 2) if isinstance(v, float) else v, style)  # noqa: E731
    if kind == "total_by_cat" and ms and cs:
        m, c = rnd.choice(ms), rnd.choice(cs)
        v = rnd.choice(c.get("examples") or [None])
        if v is None:
            return None
        sql = f"SELECT SUM({quote(m['name'])}) AS total FROM {name} WHERE {quote(c['name'])} = {lit(v)}"
        val = tables.scalar(sql)
        if val is None:
            return None
        return ExamQuestion(f"What is the total {m['original']} for {c['original']} {v}?", sql, "number", val, t["name"],
                            f"The total {m['original']} for {c['original']} {v} is {fmt(val)} (from table {t['name']}).")
    if kind == "total_in_month" and ms and ds:
        m, d = rnd.choice(ms), ds[0]
        months = tables.query(f"SELECT DISTINCT CAST(date_trunc('month', {quote(d['name'])}) AS DATE) FROM {name} "
                              f"WHERE {quote(d['name'])} IS NOT NULL ORDER BY 1", 400).rows
        if not months:
            return None
        month = dt.date.fromisoformat(str(rnd.choice(months)[0])[:10])
        label = month.strftime("%B %Y")
        sql = (f"SELECT SUM({quote(m['name'])}) AS total FROM {name} WHERE date_trunc('month', {quote(d['name'])}) = "
               f"DATE {lit(month.isoformat())}")
        val = tables.scalar(sql)
        if val is None:
            return None
        return ExamQuestion(f"What was the total {m['original']} in {label}?", sql, "number", val, t["name"],
                            f"The total {m['original']} in {label} was {fmt(val)} (from table {t['name']}).")
    if kind == "top_cat" and ms and cs:
        m, c = rnd.choice(ms), rnd.choice(cs)
        sql = (f"SELECT {quote(c['name'])}, SUM({quote(m['name'])}) AS total FROM {name} WHERE {quote(c['name'])} IS NOT NULL "
               f"GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
        rows = tables.query(sql, 2).rows
        if len(rows) < 2 or rows[0][1] == rows[1][1]:
            return None
        return ExamQuestion(f"Which {c['original']} has the highest total {m['original']}?", sql, "text", str(rows[0][0]),
                            t["name"], f"{rows[0][0]} has the highest total {m['original']}: {fmt(rows[0][1])} "
                                       f"(next is {rows[1][0]} with {fmt(rows[1][1])}).")
    if kind == "count_cat" and cs:
        c = rnd.choice(cs)
        v = rnd.choice(c.get("examples") or [None])
        if v is None:
            return None
        sql = f"SELECT COUNT(*) AS rows FROM {name} WHERE {quote(c['name'])} = {lit(v)}"
        val = tables.scalar(sql)
        return ExamQuestion(f"How many rows in {t['name']} have {c['original']} = {v}?", sql, "number", val, t["name"],
                            f"{fmt(val)} rows in {t['name']} have {c['original']} = {v}.")
    if kind == "avg" and ms:
        m = rnd.choice(ms)
        sql = f"SELECT round(AVG({quote(m['name'])}), 2) AS average FROM {name}"
        val = tables.scalar(sql)
        if val is None:
            return None
        return ExamQuestion(f"What is the average {m['original']} per row in {t['name']}?", sql, "number", val, t["name"],
                            f"The average {m['original']} per row is {fmt(val)}.")
    if kind == "best_month" and ms and ds:
        m, d = rnd.choice(ms), ds[0]
        sql = (f"SELECT CAST(date_trunc('month', {quote(d['name'])}) AS DATE) AS month, SUM({quote(m['name'])}) AS total "
               f"FROM {name} WHERE {quote(d['name'])} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
        rows = tables.query(sql, 2).rows
        if len(rows) < 2 or rows[0][1] == rows[1][1]:
            return None
        month = dt.date.fromisoformat(str(rows[0][0])[:10])
        return ExamQuestion(f"In which month was the total {m['original']} highest?", sql, "month", month.isoformat(),
                            t["name"], f"{month.strftime('%B %Y')} had the highest total {m['original']}: {fmt(rows[0][1])}.")
    return None


def grade(q: ExamQuestion, answer: str) -> bool:
    text = answer.lower()
    if q.kind == "text":
        return str(q.expected).lower() in text
    if q.kind == "month":
        d = dt.date.fromisoformat(str(q.expected))
        name, short = MONTHS[d.month - 1], MONTHS[d.month - 1][:3]
        has_month = re.search(rf"\b({name}|{short})\b", text) is not None or d.strftime("%Y-%m") in text
        return has_month and (str(d.year) in text or d.strftime("%Y-%m") in text)
    expected = float(q.expected)
    for n in find_numbers(answer):
        if abs(n.value - expected) <= max(n.tol, abs(expected) * 0.005, 0.01):
            return True
    return False


def run_exam(brain, questions: list[ExamQuestion], emit: Callable[[dict], None] | None = None,
             cancel=None) -> dict:
    emit = emit or (lambda e: None)
    results = []
    started = time.perf_counter()
    for i, q in enumerate(questions):
        if cancel is not None and cancel.is_set():
            break
        emit({"type": "exam", "phase": "question", "i": i, "n": len(questions), "question": q.question})
        t0 = time.perf_counter()
        res = brain.answer(q.question, chat_id=None, use_history=False, use_memory=False, save=False, cancel=cancel)
        ok = grade(q, res["content"])
        results.append({"question": q.question, "expected": q.expected, "kind": q.kind, "answer": res["content"][:600],
                        "correct": ok, "seconds": round(time.perf_counter() - t0, 1),
                        "used_sql": any(t["name"] == "run_sql" and t["ok"] for t in res["meta"].get("tools", []))})
        emit({"type": "exam", "phase": "graded", "i": i, "n": len(questions), "correct": ok})
    score = sum(r["correct"] for r in results)
    summary = {"model": brain.settings.get("chat_model"), "score": score, "total": len(results),
               "seconds": round(time.perf_counter() - started, 1), "date": dt.datetime.now().isoformat(timespec="minutes"),
               "results": results}
    emit({"type": "exam", "phase": "done", "summary": summary})
    return summary
