"""An in-process stand-in for Ollama, used only by the tests.

It behaves like a small tool-using model: for a number question it first calls run_sql,
then answers from the tool result; for a document question it quotes passage [S1].
Embeddings are a deterministic bag-of-words hash, so search by meaning is testable."""

from __future__ import annotations

import hashlib
import json
import math
import re

from manthan.ollama import Ollama

STOP = set("what did the say about for and with from that this was were are you your our has have had how when "
           "where which who search document query".split())
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


class FakeOllama:
    def __init__(self, models=("qwen3:1.7b", "nomic-embed-text"), caps=("completion", "tools"), up=True):
        self.url = "fake://ollama"
        self.models = list(models)
        self.caps = list(caps)
        self.up = up
        self.calls: list[dict] = []
        self.script = None          # optional: fn(messages, tools) -> {"content":..., "tool_calls": [...]}
        self.hallucinate_once = False

    # status -----------------------------------------------------------------
    def version(self):
        return "0.0-fake" if self.up else None

    def is_up(self):
        return self.up

    def model_names(self):
        return list(self.models) if self.up else []

    same_model = staticmethod(Ollama.same_model)

    def has_model(self, name, names=None):
        return any(Ollama.same_model(name, n) for n in (self.models if names is None else names))

    def capabilities(self, model):
        return list(self.caps)

    def warm(self, model):
        pass

    def running(self):
        return []

    def unload(self, model):
        pass

    # embeddings ---------------------------------------------------------------
    def embed(self, model, texts):
        out = []
        for t in texts:
            vec = [0.0] * 512
            for w in re.findall(r"[a-z]+", t.lower()):
                if w in STOP or len(w) < 3:
                    continue
                w = w[:5]  # crude stemming so "prices" ~ "price"
                vec[int(hashlib.md5(w.encode()).hexdigest(), 16) % 512] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out

    # chat -----------------------------------------------------------------------
    def chat_stream(self, model, messages, tools=None, think=None, options=None, fmt=None, keep_alive="30m",
                    cancel=None):
        self.calls.append({"model": model, "messages": [dict(m) for m in messages], "tools": tools, "think": think,
                           "fmt": fmt})
        if fmt is not None:                       # the SQL-writing step (structured JSON reply)
            reply = self.sql_script(messages) if self.sql_script else self._sql_reply(messages)
        else:
            reply = self.script(messages, tools) if self.script else self._default(messages, tools)
        text = reply.get("content", "")
        for i in range(0, len(text), 7):
            if cancel is not None and cancel.is_set():
                from manthan.ollama import Cancelled
                raise Cancelled()
            yield {"message": {"role": "assistant", "content": text[i:i + 7]}, "done": False}
        final = {"role": "assistant", "content": ""}
        if reply.get("tool_calls"):
            final["tool_calls"] = reply["tool_calls"]
        yield {"message": final, "done": True, "eval_count": max(1, len(text) // 4), "eval_duration": 250_000_000}

    sql_script = None
    sql_mode = "auto"      # "auto" = write SQL for "total" questions, "empty" = never

    def _sql_reply(self, messages):
        question = messages[-1]["content"].lower()
        if self.sql_mode == "empty" or "total" not in question:
            return {"content": json.dumps({"sql": ""})}
        return {"content": json.dumps({"sql": self._sql_for(messages)})}

    @staticmethod
    def _call(name, **args):
        return {"function": {"name": name, "arguments": args}}

    @staticmethod
    def _value_from_results(messages):
        for m in reversed(messages):
            if m["role"] == "user" and "Results from the user's tables" in m["content"]:
                block = m["content"].split("Results from the user's tables", 1)[1]
                after = block.split("```", 2)[2].strip().splitlines()
                return after[1].split(" | ")[-1] if len(after) > 1 else None
        return None

    def _default(self, messages, tools):
        last = messages[-1]
        tool_names = {t["function"]["name"] for t in (tools or [])}
        if last["role"] == "tool":
            first_line = last["content"].splitlines()
            value = first_line[1].split(" | ")[-1] if len(first_line) > 1 else "nothing"
            return {"content": f"The total is {value} (from table sales)."}
        value = self._value_from_results(messages)
        if value is not None:
            if self.hallucinate_once:
                self.hallucinate_once = False
                return {"content": "The total is 98,765,432."}
            return {"content": f"The total is {value} (from table sales)."}
        question = next(m["content"] for m in reversed(messages) if m["role"] == "user").split("\n\n---")[0]
        q = question.lower()
        if q.startswith("these numbers") and "run_sql" in tool_names:
            return {"tool_calls": [self._call("run_sql", sql=self._sql_for(messages))]}
        if "total" in q and "run_sql" in tool_names:
            if self.hallucinate_once:
                self.hallucinate_once = False
                return {"content": "The total is 98,765,432."}
            return {"content": "Let me check the table.", "tool_calls": [self._call("run_sql", sql=self._sql_for(messages))]}
        m = re.search(r"\[S1\][^\n]*\n(.+)", last["content"])
        if m:
            sentence = m.group(1).split(". ")[0].strip()
            return {"content": f"According to your notes: {sentence}. [S1]"}
        return {"content": "I could not find that in your files."}

    @staticmethod
    def _sql_for(messages):
        question = next(m["content"] for m in messages if m["role"] == "user" and "total" in m["content"].lower())
        q = question.split("\n\n---")[0].lower()
        city = next((c for c in ("Delhi", "Mumbai", "Bengaluru", "Jaipur") if c.lower() in q), None)
        month = next((i + 1 for i, name in enumerate(MONTHS) if name in q), None)
        where = []
        if city:
            where.append(f"city = '{city}'")
        if month:
            where.append(f"month(date) = {month}")
        return "SELECT SUM(revenue) AS total FROM sales" + (" WHERE " + " AND ".join(where) if where else "")
