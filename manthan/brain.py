"""The orchestrator: reads the question, gathers evidence, lets the model use tools
(SQL on your tables, a calculator, more search, memory), streams the answer and checks
every number in it against the evidence."""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from typing import Callable

from manthan.calc import CalcError, calculate
from manthan.ollama import Cancelled, Ollama, OllamaDown, OllamaError
from manthan.search import Hit, Searcher
from manthan.store import Store, query_terms
from manthan.tables import QueryError, TableStore, schema_text
from manthan.verify import check_answer

SYSTEM = """You are Manthan, a private assistant running on the user's own computer. You answer from the user's own files.
Today is {today}.

How to answer:
1. Use only the user's data: the passages in the message, the tables below (through run_sql) and tool results. If something is not there, say so plainly. Never invent numbers, names or dates.
2. "Results from the user's tables" (when given) are exact SQL results: base every number on them, name the table, and never say data is missing when they contain it. For anything else from a table, call run_sql. For arithmetic, call calculate. Never do maths in your head.
3. Cite passages like [S1] only for facts taken from those passages. Numbers from SQL results need no [S] citation: name the table instead. In ranked results, row 1 is the top one.
4. Lead with the answer in one or two sentences, then the key evidence. Use a short list or a small markdown table when it helps. No filler, no repeating the question.
5. Reply in the user's language (English, Hindi or Hinglish).
6. When the user states a lasting fact or preference about themselves, call remember.{deep}

{sql_tips}What you know about the user:
{memory}
{tables}"""

SQL_TIPS = """SQL tips (DuckDB): one SELECT per call; use the exact table and column names listed below; text comparison is case-sensitive, so use ILIKE '%delhi%' or lower(col) = 'delhi'; months: date_trunc('month', col) and strftime(col, '%b %Y'); add LIMIT 50 to lists; round money with round(x, 2).

"""

DEEP_NOTE = ("\n7. Think carefully: make a short plan, get every number with the tools, "
             "then check your answer against the tool results before you write it.")

SQL_SYSTEM = """You write ONE DuckDB SQL query that answers the user's question from the tables below.
- Use only these tables and columns, with the exact names.
- Text values: use the exact spelling shown in the examples, or ILIKE '%word%' when unsure.
- Dates are DATE columns: filter with year(col) = 2025 AND month(col) = 3; group months with date_trunc('month', col).
- Prefer a small result: an aggregate, or GROUP BY with ORDER BY and LIMIT 20.
- If these tables cannot answer the question at all, reply with an empty sql.
Reply only with JSON like {{"sql": "SELECT ..."}}

{schema}

Today is {today}."""
SQL_FORMAT = {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]}
SQL_IN_TEXT = re.compile(r"```(?:sql)?\s*(.+?)```|((?:WITH|SELECT)\b.+)", re.I | re.S)

QUANT_RE = re.compile(r"\b(how many|how much|total|sum|average|avg|mean|count|number of|top|highest|lowest|most|"
                      r"least|max|min|trend|growth|grew|increase|decrease|compare|share|percent|rank|per month|"
                      r"by month|monthly|revenue|sales|kitna|kitne|kitni|sabse)\b|%", re.I)
NOTES_RE = re.compile(r"\b(notes?|files?|documents?|docs?|mention\w*|said|says|feedback|wrote|written|plan|why)\b", re.I)
MEMORY_CMD = re.compile(r"^\s*(?:please\s+)?(?:remember|yaad\s+rakh(?:o|na)?|note\s+down|save\s+this)\b[\s:,-]*"
                        r"(?:that\s+|ki\s+)?(?P<fact>.+)$", re.I | re.S)
TOOL_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
THINK_TAG = re.compile(r"<think>.*?</think>\s*", re.S)


def _tool(name: str, description: str, params: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
                                              "parameters": {"type": "object", "properties": params,
                                                             "required": required}}}


TOOL_SQL = _tool("run_sql", "Run one read-only DuckDB SQL query on the user's tables and get the rows back.",
                 {"sql": {"type": "string", "description": "A single SELECT query"}}, ["sql"])
TOOL_CALC = _tool("calculate", "Evaluate arithmetic exactly, e.g. (5120 - 4310) / 4310 * 100. "
                  "Functions: sum, mean, median, min, max, round, pct(a, b), growth(new, old).",
                  {"expression": {"type": "string"}}, ["expression"])
TOOL_SEARCH = _tool("search_documents", "Search the user's documents for more passages.",
                    {"query": {"type": "string"}}, ["query"])
TOOL_REMEMBER = _tool("remember", "Save a lasting fact or preference about the user for future chats.",
                      {"fact": {"type": "string"}}, ["fact"])


class Brain:
    def __init__(self, store: Store, tables: TableStore, searcher: Searcher, ollama: Ollama, settings):
        self.store = store
        self.tables = tables
        self.searcher = searcher
        self.ollama = ollama
        self.settings = settings

    # ---- prompt pieces ------------------------------------------------------------
    def memory_text(self) -> str:
        mem = self.store.memories()
        return "\n".join(f"- {m['text']}" for m in mem[-30:]) if mem else "(nothing yet)"

    def pick_tables(self, question: str, hits: list[Hit], all_tables: list[dict], limit: int = 8) -> list[dict]:
        """The most relevant tables first (small models tend to use the first table that looks plausible).
        A matching measure column ("revenue") counts more than a matching date or category column ("month")."""
        terms = _stems(question)
        card_rank = {h.locator.replace("table ", ""): i for i, h in enumerate(hits) if h.kind == "table"}

        def score(t):
            s = len(_stems(t["name"]) & terms)
            for c in t["columns"]:
                if _stems(c["name"] + " " + str(c.get("original") or "")) & terms:
                    s += 3 if c.get("role") == "measure" else 1
                s += len(_stems(" ".join(str(e) for e in (c.get("examples") or []))) & terms)
            if t["name"] in card_rank:
                s += 2 - min(2, card_rank[t["name"]])
            return -s
        return sorted(all_tables, key=score)[:limit]

    @staticmethod
    def passages_text(hits: list[Hit], start: int = 1) -> str:
        parts = []
        for i, h in enumerate(hits, start):
            where = f" ({h.locator})" if h.locator else ""
            parts.append(f"[S{i}] {h.header}{where}\n{h.text.strip()}")
        return "\n\n".join(parts)

    def liked_example(self, question: str) -> str:
        terms = set(query_terms(question))
        best, best_score = None, 0.0
        for pair in self.store.feedback_pairs():
            if pair["rating"] <= 0 and not pair.get("correction"):
                continue
            other = set(query_terms(pair["question"]))
            if not other or not terms:
                continue
            score = len(terms & other) / len(terms | other)
            if score > best_score:
                best, best_score = pair, score
        if not best or best_score < 0.35:
            return ""
        answer = best["correction"] if best.get("correction") else best["answer"]
        return (f"\n\nAn earlier answer the user marked as good (match its style, not its facts):\n"
                f"Q: {best['question'][:300]}\nA: {answer[:700]}")

    # ---- main entry --------------------------------------------------------------------
    def answer(self, question: str, chat_id: int | None = None, deep: bool = False,
               emit: Callable[[dict], None] | None = None, cancel: threading.Event | None = None,
               use_history: bool = True, use_memory: bool = True, save: bool = True) -> dict:
        emit = emit or (lambda e: None)
        cancel = cancel or threading.Event()
        started = time.perf_counter()
        question = question.strip()
        model = self.settings.get("chat_model")

        history: list[dict] = []
        if chat_id is not None and use_history:
            for m in self.store.messages(chat_id)[-8:]:
                if m["role"] in ("user", "assistant") and m["content"]:
                    history.append({"role": m["role"], "content": m["content"][:1500]})
        if save and chat_id is not None:
            self.store.add_message(chat_id, "user", question)
            if len(history) == 0:
                self.store.rename_chat(chat_id, question[:60] + ("…" if len(question) > 60 else ""))

        # 1. "remember that ..." is handled without the model: instant and exact.
        cmd = MEMORY_CMD.match(question)
        if cmd and not question.rstrip().endswith("?") and len(cmd.group("fact").strip()) > 3:
            fact = cmd.group("fact").strip().rstrip(".")
            self.store.add_memory(fact, "user")
            emit({"type": "memory", "items": self.store.memories()})
            text = f"Saved to memory: “{fact}”. I'll use it in future chats. You can edit it in Settings › Memory."
            emit({"type": "token", "text": text, "round": 0})
            return self._finish(chat_id, save, text, {"kind": "memory"}, started, emit, model)

        # 2. Evidence: passages + tables.
        emit({"type": "status", "text": "Searching your files…"})
        hits = self.searcher.search(question)
        doc_hits = [h for h in hits if h.kind == "doc"]
        all_tables = self.store.tables()
        tables = self.pick_tables(question, hits, all_tables)
        sources = [dict(h.as_dict(), tag=f"S{i}") for i, h in enumerate(doc_hits, 1)]
        emit({"type": "sources", "items": sources, "mode": self.searcher.last_mode})

        # 3. Is the model there?
        names = self.ollama.model_names() if self.ollama.is_up() else None
        if names is None or not self.ollama.has_model(model, names):
            reason = "Ollama is not running" if names is None else f"the model {model} is not downloaded yet"
            return self._offline_answer(question, reason, doc_hits, sources, chat_id, save, started, emit, model)

        caps = self.ollama.capabilities(model)
        thinking_model = "thinking" in caps
        tools_ok = "tools" in caps or not caps
        system = SYSTEM.format(
            today=dt.date.today().strftime("%A, %d %B %Y"),
            deep=DEEP_NOTE if deep and not thinking_model else "",
            sql_tips=SQL_TIPS if tables else "",
            memory=self.memory_text() if use_memory else "(not used here)",
            tables=("Tables you can query with run_sql:\n" + schema_text(tables, self.settings.number_style))
            if tables else "There are no tables yet.",
        )
        has_docs = any(f["kind"] == "doc" for f in self.store.files())
        tools = []
        if tables:
            tools.append(TOOL_SQL)
        tools.append(TOOL_CALC)
        if has_docs:
            tools.append(TOOL_SEARCH)
        tools.append(TOOL_REMEMBER)
        if not tools_ok:
            tools = []
        user_content = question
        messages: list[dict] = []
        trace = {"tools": [], "sources": sources, "evidence_texts": [h.text for h in doc_hits],
                 "evidence_values": [], "rounds": 0, "tokens": 0, "eval_seconds": 0.0}
        options = {"num_ctx": int(self.settings.get("num_ctx")), "temperature": float(self.settings.get("temperature")),
                   "num_predict": 2048 if deep else 1024}
        think = (True if deep else False) if thinking_model else None
        try:
            # 4. SQL first. Small models often do not decide to use tools, so for any question that
            #    touches the tables Manthan asks for the query itself, runs it, and hands over the rows.
            sql_results = []
            if tables and self.looks_tabular(question, tables, doc_hits):
                emit({"type": "status", "text": "Writing SQL for your tables…"})
                sql_results = self._sql_first(model, question, tables, history, trace, emit, cancel, thinking_model)
            pure_table = bool(sql_results) and not NOTES_RE.search(question)
            if pure_table:  # a smaller prompt is a faster answer: short table list, no unrelated passages
                system = SYSTEM.format(
                    today=dt.date.today().strftime("%A, %d %B %Y"), deep=DEEP_NOTE if deep and not thinking_model else "",
                    sql_tips=SQL_TIPS, memory=self.memory_text() if use_memory else "(not used here)",
                    tables="Tables you can query with run_sql:\n" + schema_text(tables, self.settings.number_style, compact=True))
            if sql_results:
                user_content += ("\n\n---\nResults from the user's tables (SQL run by Manthan; these numbers are exact):\n"
                                 + "\n\n".join(sql_results))
                extra = self._second_hop(question, trace, doc_hits) if has_docs else []
                if extra:
                    doc_hits = doc_hits + extra
                    sources[:] = [dict(h.as_dict(), tag=f"S{i}") for i, h in enumerate(doc_hits, 1)]
                    trace["evidence_texts"].extend(h.text for h in extra)
                    emit({"type": "sources", "items": sources, "mode": self.searcher.last_mode})
            if has_docs and not pure_table:
                user_content += "\n\n---\nPassages from the user's files (cite as [S1], [S2] …):\n" + (
                    self.passages_text(doc_hits) if doc_hits else "(no matching passages)")
            elif pure_table:
                sources[:] = []
                trace["evidence_texts"] = [t for t in trace["evidence_texts"] if t not in {h.text for h in doc_hits}]
                emit({"type": "sources", "items": [], "mode": self.searcher.last_mode})
            user_content += self.liked_example(question)
            messages = [{"role": "system", "content": system}] + history + [{"role": "user", "content": user_content}]
            emit({"type": "status", "text": "Thinking…" if deep else "Writing…"})
            final = self._run_rounds(model, messages, tools, think, options, trace, emit, cancel,
                                     max_rounds=6 if deep else 4)
            # 5. Guard: every number must come from the data.
            check = self._verify(final, question, trace, use_memory)
            sql_used = any(t["name"] == "run_sql" and t["ok"] for t in trace["tools"])
            needs_fix = check["unverified"] and (deep or sql_results or (tables and not sql_used and QUANT_RE.search(question)))
            if needs_fix and not cancel.is_set():
                emit({"type": "status", "text": "Double-checking the numbers…"})
                emit({"type": "redo"})
                nudge = ("These numbers in your answer are not in the data or the tool results: "
                         + ", ".join(check["unverified"][:8]) + ". "
                         + ("Use only the numbers in the SQL results above (or run_sql again), "
                            if sql_results else "Use run_sql to get the real numbers, " if tables else "")
                         + "then write the corrected final answer.")
                messages += [{"role": "assistant", "content": final}, {"role": "user", "content": nudge}]
                final = self._run_rounds(model, messages, tools, think, options, trace, emit, cancel, max_rounds=3)
                check = self._verify(final, question, trace, use_memory)
                check["rechecked"] = True
        except Cancelled:
            final = (trace.get("partial") or "").strip() + "\n\n*(stopped)*"
            check = {"checked": 0, "found": [], "derived": [], "unverified": [], "ok": True}
        except OllamaDown:
            return self._offline_answer(question, "Ollama stopped responding", doc_hits, sources, chat_id, save,
                                        started, emit, model)
        except OllamaError as exc:
            emit({"type": "error", "text": f"The model returned an error: {exc}"})
            final = f"Sorry, the model returned an error: {exc}"
            check = {"checked": 0, "found": [], "derived": [], "unverified": [], "ok": True}
        emit({"type": "verify", "result": check})
        meta = {"kind": "answer", "sources": sources, "tools": trace["tools"], "verify": check, "deep": deep,
                "model": model, "search_mode": self.searcher.last_mode,
                "trace": {"system": system, "user": user_content, "messages": _strip_system(messages)},
                "tokens": trace["tokens"], "eval_seconds": round(trace["eval_seconds"], 2), "rounds": trace["rounds"]}
        return self._finish(chat_id, save, final, meta, started, emit, model)

    # ---- SQL first ------------------------------------------------------------------------
    def looks_tabular(self, question: str, tables: list[dict], doc_hits: list[Hit]) -> bool:
        """Cheap test: is this question (also) about the tables?"""
        if QUANT_RE.search(question):
            return True
        terms = _stems(question)
        vocab: set[str] = set()
        for t in tables:
            vocab |= _stems(t["name"])
            for c in t["columns"]:
                vocab |= _stems(c["name"] + " " + str(c.get("original") or ""))
                for e in c.get("examples") or []:
                    vocab |= _stems(str(e))
        if not terms & vocab:
            return False
        if doc_hits:  # a passage that already covers most of the question means it is a document question
            covered = terms & _stems(doc_hits[0].header + " " + doc_hits[0].text)
            if len(covered) >= max(2, 0.6 * len(terms)):
                return False
        return True

    def _second_hop(self, question: str, trace: dict, doc_hits: list[Hit]) -> list[Hit]:
        """When a question also asks about the notes, search them again for what the SQL found
        (e.g. the top city), so the answer can connect the table to the documents."""
        if not NOTES_RE.search(question):
            return []
        names: list[str] = []
        for t in trace["tools"]:
            rows = ((t.get("result") or {}).get("rows") or [])[:3] if t.get("ok") else []
            for row in rows:
                names += [str(v) for v in row if isinstance(v, str) and 1 < len(v) < 60]
        if not names:
            return []
        seen = {h.chunk_id for h in doc_hits}
        extra = []
        for h in self.searcher.search(" ".join(dict.fromkeys(names)), k=4):
            if h.kind == "doc" and h.chunk_id not in seen and len(extra) < 3:
                extra.append(h)
                seen.add(h.chunk_id)
        return extra

    def _sql_first(self, model, question, tables, history, trace, emit, cancel, thinking_model) -> list[str]:
        system = SQL_SYSTEM.format(schema=schema_text(tables, self.settings.number_style),
                                   today=dt.date.today().strftime("%d %B %Y"))
        msgs = [{"role": "system", "content": system}] + history[-2:] + [{"role": "user", "content": question}]
        options = {"num_ctx": int(self.settings.get("num_ctx")), "temperature": 0, "num_predict": 400}
        results: list[str] = []
        for attempt in range(2):
            content = ""
            for chunk in self.ollama.chat_stream(model, msgs, think=False if thinking_model else None,
                                                 options=options, fmt=SQL_FORMAT, cancel=cancel):
                content += (chunk.get("message") or {}).get("content") or ""
                if chunk.get("done"):
                    trace["tokens"] += int(chunk.get("eval_count") or 0)
                    trace["eval_seconds"] += (chunk.get("eval_duration") or 0) / 1e9
            sql = _sql_from_reply(content)
            if not sql:
                return results
            sql, fixes = sql_fixups(question, sql)
            text, record = self._run_tool("run_sql", {"sql": sql}, trace, emit)
            record["by"] = "manthan"
            if fixes:
                record["fixes"] = fixes
            trace["tools"].append(record)
            if record["ok"]:
                results.append(f"```sql\n{record['result']['sql']}\n```\n{text}")
                return results
            msgs += [{"role": "assistant", "content": content},
                     {"role": "user", "content": f"That query failed: {record.get('error')}. "
                                                 + self._column_hint(question, tables)
                                                 + "Write a corrected query using only the tables and columns listed."}]
        return results

    @staticmethod
    def _column_hint(question: str, tables: list[dict]) -> str:
        """Deterministic help for the retry: which table actually has the columns the question names."""
        terms = _stems(question)
        hints = []
        for t in tables:
            cols = [c["name"] for c in t["columns"] if _stems(c["name"] + " " + str(c.get("original") or "")) & terms]
            if cols:
                hints.append(f"{', '.join(cols)} {'is a column' if len(cols) == 1 else 'are columns'} of table {t['name']}")
        return ("Hint: " + "; ".join(hints[:4]) + ". ") if hints else ""

    # ---- tool loop -----------------------------------------------------------------------
    def _run_rounds(self, model, messages, tools, think, options, trace, emit, cancel, max_rounds: int) -> str:
        content = ""
        for round_no in range(max_rounds + 1):
            use_tools = tools if round_no < max_rounds else None  # last round: must answer
            content, thinking, calls = "", "", []
            trace["partial"] = ""
            for chunk in self.ollama.chat_stream(model, messages, tools=use_tools, think=think, options=options,
                                                 cancel=cancel):
                msg = chunk.get("message") or {}
                if msg.get("thinking"):
                    thinking += msg["thinking"]
                    emit({"type": "thinking", "text": msg["thinking"]})
                if msg.get("content"):
                    content += msg["content"]
                    trace["partial"] = content
                    emit({"type": "token", "text": msg["content"], "round": trace["rounds"]})
                if msg.get("tool_calls"):
                    calls.extend(msg["tool_calls"])
                if chunk.get("done"):
                    trace["tokens"] += int(chunk.get("eval_count") or 0)
                    trace["eval_seconds"] += (chunk.get("eval_duration") or 0) / 1e9
            trace["rounds"] += 1
            if not calls and use_tools:
                calls = _text_tool_calls(content)
                if calls:
                    content = TOOL_TAG.sub("", content).strip()
            content = THINK_TAG.sub("", content).strip()
            if not calls:
                return content
            messages.append({"role": "assistant", "content": content, "tool_calls": calls})
            emit({"type": "step_end", "round": trace["rounds"] - 1, "text": content})
            for call in calls:
                fn = call.get("function") or {}
                name = fn.get("name", "")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {"raw": args}
                result_text, record = self._run_tool(name, args, trace, emit)
                trace["tools"].append(record)
                messages.append({"role": "tool", "content": result_text, "tool_name": name})
        return content

    def _run_tool(self, name: str, args: dict, trace: dict, emit) -> tuple[str, dict]:
        record = {"name": name, "args": args, "ok": True}
        if name == "run_sql":
            sql = str(args.get("sql") or args.get("query") or args.get("raw") or "")
            emit({"type": "tool_start", "name": name, "args": {"sql": sql}})
            try:
                res = self.tables.query(sql, max_rows=200, who="ai")  # the router: checked, routed, audited
                d = res.as_dict()
                record.update(result=d)
                for row in res.rows:
                    for v in row:
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            trace["evidence_values"].append(v)
                        elif isinstance(v, str):
                            trace["evidence_texts"].append(v)
                text = res.as_text(30) + f"\n({len(res.rows)}{'+' if res.truncated else ''} rows)" + _result_notes(res)
            except QueryError as exc:
                names = ", ".join(sorted(self.store.table_names())[:20])
                record.update(ok=False, error=str(exc))
                text = f"ERROR: {exc}\nFix the SQL and call run_sql again. Tables: {names}."
        elif name == "calculate":
            expr = str(args.get("expression") or args.get("expr") or args.get("raw") or "")
            emit({"type": "tool_start", "name": name, "args": {"expression": expr}})
            try:
                value = calculate(expr)
                record.update(result=value)
                if isinstance(value, (int, float)):
                    trace["evidence_values"].append(value)
                text = f"{expr} = {value}"
            except CalcError as exc:
                record.update(ok=False, error=str(exc))
                text = f"ERROR: {exc}"
        elif name == "search_documents":
            query = str(args.get("query") or args.get("raw") or "")
            emit({"type": "tool_start", "name": name, "args": {"query": query}})
            start = len(trace["sources"]) + 1
            hits = [h for h in self.searcher.search(query) if h.kind == "doc"
                    and h.chunk_id not in {s["chunk_id"] for s in trace["sources"]}]
            new = [dict(h.as_dict(), tag=f"S{i}") for i, h in enumerate(hits, start)]
            trace["sources"].extend(new)
            trace["evidence_texts"].extend(h.text for h in hits)
            record.update(result={"found": len(hits)})
            emit({"type": "sources", "items": trace["sources"], "mode": self.searcher.last_mode})
            text = self.passages_text(hits, start) if hits else "(nothing more found)"
        elif name == "remember":
            fact = str(args.get("fact") or args.get("raw") or "").strip()
            if fact:
                self.store.add_memory(fact, "auto")
                emit({"type": "memory", "items": self.store.memories()})
            record.update(result="saved" if fact else "empty")
            text = "Saved." if fact else "ERROR: empty fact"
        else:
            record.update(ok=False, error="unknown tool")
            text = f"ERROR: there is no tool called {name}."
        emit({"type": "tool", "record": record})
        return text, record

    def _verify(self, final: str, question: str, trace: dict, use_memory: bool) -> dict:
        texts = list(trace["evidence_texts"]) + [question]
        if use_memory:
            texts += [m["text"] for m in self.store.memories()]
        return check_answer(final, texts, trace["evidence_values"])

    # ---- without a model -----------------------------------------------------------------------
    def _offline_answer(self, question, reason, doc_hits, sources, chat_id, save, started, emit, model) -> dict:
        lines = [f"**The AI model is not available** ({reason}), so here is what search found in your files."]
        if doc_hits:
            for i, h in enumerate(doc_hits, 1):
                snippet = " ".join(h.text.split())[:260]
                lines.append(f"- [S{i}] **{h.file}**{' · ' + h.locator if h.locator else ''}: {snippet}…")
        else:
            lines.append("- No matching passages.")
        terms = set(query_terms(question))
        related = [i for i in self.store.insights() if terms & set(query_terms(i["title"] + " " + (i["table_name"] or "")))]
        if related:
            lines.append("\nRelated findings:")
            lines += [f"- {'💎' if i['kind'] == 'ratna' else '⚠'} {i['title']}" for i in related[:4]]
        lines.append("\nOpen **Settings › Model** to start Ollama or download the model.")
        text = "\n".join(lines)
        emit({"type": "token", "text": text, "round": 0})
        emit({"type": "offline", "reason": reason})
        meta = {"kind": "offline", "sources": sources, "reason": reason}
        return self._finish(chat_id, save, text, meta, started, emit, model)

    def _finish(self, chat_id, save, text, meta, started, emit, model) -> dict:
        seconds = time.perf_counter() - started
        meta = dict(meta)
        meta["seconds"] = round(seconds, 2)
        tokens = meta.get("tokens") or 0
        ev = meta.get("eval_seconds") or 0
        meta["tok_per_s"] = round(tokens / ev, 1) if ev else None
        mid = None
        if save and chat_id is not None:
            mid = self.store.add_message(chat_id, "assistant", text, meta)
        public_meta = {k: v for k, v in meta.items() if k != "trace"}
        emit({"type": "done", "message_id": mid, "content": text, "meta": public_meta})
        return {"message_id": mid, "content": text, "meta": meta}


MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
               "november", "december"]
MONTH_RE = re.compile(r"\b(" + "|".join(m[:3] + m[3:].join(["(?:", ")?"]) for m in MONTH_NAMES) + r")\.?,?\s+(\d{4})\b", re.I)


def sql_fixups(question: str, sql: str) -> tuple[str, list[str]]:
    """Deterministic repairs of known small-model SQL slips, each reported to the user.

    * The question names a whole month ("March 2025") but the query matches only its first day
      (date = '2025-03-01'): widen it to the whole month."""
    fixes: list[str] = []
    for m in MONTH_RE.finditer(question):
        name, year = m.group(1).lower(), int(m.group(2))
        month = next(i for i, full in enumerate(MONTH_NAMES, 1) if full.startswith(name[:3]))
        before = question[max(0, m.start() - 4):m.start()]
        if re.search(r"\d\s*(st|nd|rd|th)?\s*$", before):      # "1 March 2025" names a day, keep it
            continue
        first = f"{year:04d}-{month:02d}-01"
        nxt = f"{year + (month == 12):04d}-{(month % 12) + 1:02d}-01"
        rx = re.compile(r"(\b[\w\.\"]+)\s*=\s*(?:DATE\s*)?'" + first + r"'", re.I)
        if rx.search(sql):
            sql = rx.sub(lambda g: f"{g.group(1)} >= DATE '{first}' AND {g.group(1)} < DATE '{nxt}'", sql)
            fixes.append(f"The question asks about all of {m.group(1).title()} {year}, but the query matched only "
                         f"{first}; Manthan widened it to the whole month.")
    return sql, fixes


def _result_notes(res) -> str:
    """Plain hints that stop small models misreading a result."""
    notes = []
    if len(res.rows) >= 2 and re.search(r"\border\s+by\b", res.sql, re.I):
        first = ", ".join(f"{c} = {_plain(v)}" for c, v in zip(res.columns, res.rows[0]))
        notes.append(f"Row 1 (the top of this ordered result): {first}.")
    for i, col in enumerate(res.columns):
        seen: dict[str, str] = {}
        for row in res.rows:
            v = row[i]
            if isinstance(v, str):
                key = v.strip().lower()
                if key in seen and seen[key] != v:
                    notes.append(f"Note: '{seen[key]}' and '{v}' differ only in capital letters, so they are separate rows. "
                                 f"Use the one the question means (usually the larger, correctly spelled one) and "
                                 f"mention the duplicate spelling as a data problem.")
                    break
                seen.setdefault(key, v)
    return ("\n" + "\n".join(notes)) if notes else ""


def _plain(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)


def _stems(text: str) -> set[str]:
    """Words for rough matching: file names split at _ . -, plurals and -ing/-ed endings dropped."""
    out = set()
    for w in query_terms(re.sub(r"[_.\-]+", " ", text), limit=10_000):
        for suffix in ("ing", "ed", "es", "s"):
            if len(w) > len(suffix) + 3 and w.endswith(suffix):
                w = w[: -len(suffix)]
                break
        out.add(w)
    return out


def _sql_from_reply(content: str) -> str:
    """The SQL from a JSON reply like {"sql": "..."}; falls back to a ```sql block or a bare SELECT."""
    content = (content or "").strip()
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            return str(data.get("sql") or "").strip()
    except ValueError:
        pass
    m = SQL_IN_TEXT.search(content)
    return (m.group(1) or m.group(2)).strip() if m else ""


def _text_tool_calls(content: str) -> list[dict]:
    """Some models write <tool_call>{...}</tool_call> as text instead of a structured call."""
    calls = []
    for raw in TOOL_TAG.findall(content or ""):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("name"):
            calls.append({"function": {"name": data["name"], "arguments": data.get("arguments") or {}}})
    return calls


def _strip_system(messages: list[dict]) -> list[dict]:
    return [m for m in messages if m.get("role") != "system"]
