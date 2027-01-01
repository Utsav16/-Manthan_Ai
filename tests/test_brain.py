"""The orchestrator with a scripted stand-in model: tools, the number check, memory, offline mode."""

import json
import threading

from manthan.numbers import find_numbers

from test_data import _truth_revenue


def _events():
    got = []
    return got, got.append


def test_table_question_uses_sql_and_checks_numbers(loaded, samples):
    events, emit = _events()
    chat = loaded.store.new_chat()
    res = loaded.brain.answer("What was the total revenue for Jaipur in March?", chat_id=chat, emit=emit)
    truth = _truth_revenue(samples, "Jaipur", 3)
    tools = res["meta"]["tools"]
    assert tools[0]["name"] == "run_sql" and tools[0]["ok"]
    assert tools[0]["result"]["rows"][0][0] == truth
    assert any(abs(n.value - truth) < 1 for n in find_numbers(res["content"]))
    assert res["meta"]["verify"]["ok"] and res["meta"]["verify"]["checked"] >= 1
    kinds = [e["type"] for e in events]
    for k in ("status", "sources", "tool_start", "tool", "token", "verify", "done"):
        assert k in kinds
    assert tools[0].get("by") == "manthan"          # SQL-first: Manthan asked for the query itself
    assert "Results from the user's tables" in loaded.ollama.calls[-1]["messages"][-1]["content"]
    msgs = loaded.store.messages(chat)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["meta"]["trace"]["system"].startswith("You are Manthan")
    assert loaded.store.chat(chat)["title"].startswith("What was the total revenue")


def test_made_up_number_triggers_a_recheck(loaded, samples):
    loaded.ollama.hallucinate_once = True
    events, emit = _events()
    res = loaded.brain.answer("What was the total revenue for Delhi in July?", emit=emit, save=False)
    assert "redo" in [e["type"] for e in events]
    assert res["meta"]["verify"].get("rechecked")
    assert "98,765,432" not in res["content"]
    assert any(abs(n.value - _truth_revenue(samples, "Delhi", 7)) < 1 for n in find_numbers(res["content"]))


def test_document_question_cites_the_passage(loaded):
    res = loaded.brain.answer("What did the dairy say about milk prices?", save=False)
    assert res["meta"]["sources"][0]["file"].startswith("supplier_call")
    assert "[S1]" in res["content"]
    system = loaded.ollama.calls[-1]["messages"][0]["content"]
    assert "TABLE sales" in system and "What you know about the user" in system
    user = loaded.ollama.calls[-1]["messages"][-1]["content"]
    assert "[S1] supplier_call" in user


def test_remember_command_needs_no_model(loaded):
    calls_before = len(loaded.ollama.calls)
    res = loaded.brain.answer("Remember that I manage the Jaipur outlet", save=False)
    assert "Saved to memory" in res["content"]
    assert len(loaded.ollama.calls) == calls_before
    assert loaded.store.memories()[0]["text"] == "I manage the Jaipur outlet"
    loaded.brain.answer("What did the dairy say about milk prices?", save=False)
    assert "I manage the Jaipur outlet" in loaded.ollama.calls[-1]["messages"][0]["content"]
    loaded.brain.answer("yaad rakho ki mujhe short answers pasand hain", save=False)
    assert loaded.store.memories()[-1]["text"] == "mujhe short answers pasand hain"
    # a question starting with "remember" is a question, not a command
    loaded.brain.answer("Remember what the dairy said about prices?", save=False)
    assert len(loaded.store.memories()) == 2


def test_offline_answer_still_helps(loaded):
    loaded.ollama.up = False
    events, emit = _events()
    res = loaded.brain.answer("milk prices from the dairy", emit=emit, save=False)
    assert res["meta"]["kind"] == "offline"
    assert "supplier_call" in res["content"]
    assert "offline" in [e["type"] for e in events]


def test_missing_model_is_explained(loaded):
    loaded.ollama.models = ["nomic-embed-text"]
    res = loaded.brain.answer("total revenue for Mumbai", save=False)
    assert res["meta"]["kind"] == "offline" and "not downloaded" in res["meta"]["reason"]


def test_text_tool_calls_are_understood(loaded, samples):
    loaded.ollama.sql_mode = "empty"   # test the model's own tool use, not SQL-first

    def script(messages, tools):
        if messages[-1]["role"] == "tool":
            value = messages[-1]["content"].splitlines()[1]
            return {"content": f"Mumbai made {value} in total."}
        return {"content": '<tool_call>{"name": "run_sql", "arguments": {"sql": "SELECT SUM(revenue) FROM sales WHERE city = \'Mumbai\'"}}</tool_call>'}
    loaded.ollama.script = script
    res = loaded.brain.answer("total revenue for Mumbai", save=False)
    assert res["meta"]["tools"][0]["ok"]
    assert str(_truth_revenue(samples, "Mumbai")) in res["content"].replace(",", "")


def test_sql_error_is_fed_back(loaded):
    loaded.ollama.sql_mode = "empty"
    state = {"n": 0}

    def script(messages, tools):
        state["n"] += 1
        if state["n"] == 1:
            return {"tool_calls": [{"function": {"name": "run_sql", "arguments": {"sql": "SELECT SUM(amount) FROM sales"}}}]}
        if messages[-1]["role"] == "tool" and messages[-1]["content"].startswith("ERROR"):
            assert "Tables:" in messages[-1]["content"]
            return {"tool_calls": [{"function": {"name": "run_sql", "arguments": {"sql": "SELECT COUNT(*) FROM sales"}}}]}
        return {"content": "There are 5214 rows."}
    loaded.ollama.script = script
    res = loaded.brain.answer("total rows", save=False)
    assert [t["ok"] for t in res["meta"]["tools"]] == [False, True]
    assert res["meta"]["verify"]["ok"]


def test_stop_button(loaded):
    cancel = threading.Event()

    def script(messages, tools):
        cancel.set()
        return {"content": "This answer is long and will be stopped midway. " * 20}
    loaded.ollama.script = script
    res = loaded.brain.answer("What did the dairy say?", save=False, cancel=cancel)
    assert res["content"].endswith("*(stopped)*")


def test_thinking_models_get_think_flag(loaded):
    loaded.ollama.caps = ["completion", "tools", "thinking"]
    loaded.brain.answer("What did the dairy say?", save=False, deep=True)
    assert loaded.ollama.calls[-1]["think"] is True
    loaded.brain.answer("What did the dairy say?", save=False, deep=False)
    assert loaded.ollama.calls[-1]["think"] is False
    loaded.ollama.caps = ["completion", "tools"]
    loaded.brain.answer("What did the dairy say?", save=False, deep=True)
    assert loaded.ollama.calls[-1]["think"] is None
    assert "Think carefully" in loaded.ollama.calls[-1]["messages"][0]["content"]


def test_feedback_example_is_reused(loaded):
    chat = loaded.store.new_chat()
    res = loaded.brain.answer("What did the dairy say about milk prices?", chat_id=chat)
    loaded.store.set_feedback(res["message_id"], 1)
    loaded.brain.answer("What did the dairy say about the milk price?", save=False)
    assert "An earlier answer the user marked as good" in loaded.ollama.calls[-1]["messages"][-1]["content"]
    pairs = loaded.store.feedback_pairs()
    assert pairs[0]["question"].startswith("What did the dairy") and json.dumps(pairs[0]["meta"])


def test_sql_first_repairs_a_broken_query(loaded, samples):
    replies = iter(['{"sql": "SELECT SUM(amount) FROM sales"}',
                    '{"sql": "SELECT SUM(revenue) AS total FROM sales WHERE city = \'Mumbai\'"}'])
    loaded.ollama.sql_script = lambda messages: {"content": next(replies)}
    res = loaded.brain.answer("How much did Mumbai sell in total?", save=False)
    assert [t["ok"] for t in res["meta"]["tools"]] == [False, True]
    assert str(_truth_revenue(samples, "Mumbai")) in res["content"].replace(",", "")
    sql_calls = [c for c in loaded.ollama.calls if c["fmt"]]
    assert "That query failed" in sql_calls[1]["messages"][-1]["content"]


def test_document_questions_skip_sql(loaded):
    loaded.brain.answer("What are the opening hours in the staff handbook?", save=False)
    assert not any(c["fmt"] for c in loaded.ollama.calls)


def test_sql_reply_parsing():
    from manthan.brain import _sql_from_reply

    assert _sql_from_reply('{"sql": "SELECT 1"}') == "SELECT 1"
    assert _sql_from_reply('{"sql": ""}') == ""
    assert _sql_from_reply("Here:\n```sql\nSELECT 2\n```") == "SELECT 2"
    assert _sql_from_reply("SELECT 3 FROM t") == "SELECT 3 FROM t"
    assert _sql_from_reply("no idea") == ""


def test_second_hop_reads_notes_about_what_sql_found(loaded):
    loaded.ollama.sql_script = lambda messages: {"content": '{"sql": "SELECT city, SUM(revenue) AS total FROM sales '
                                                             'GROUP BY city ORDER BY total DESC LIMIT 3"}'}
    res = loaded.brain.answer("Which city brings the most revenue, and what do my notes say about it?", save=False)
    files = [s["file"] for s in res["meta"]["sources"]]
    assert "customer_feedback.txt" in files
    user = loaded.ollama.calls[-1]["messages"][-1]["content"]
    assert "# | city | total" in user and "\n1 | Delhi | " in user      # ranked, numbered rows
    assert any(ch.isdigit() and "," in line for line in user.splitlines() if line.startswith("1 | Delhi") for ch in line)


def test_most_relevant_table_comes_first_and_retries_get_a_hint(loaded):
    tables = loaded.brain.pick_tables("In which month was the total revenue highest?", [], loaded.store.tables())
    assert tables[0]["name"] == "sales"
    hint = loaded.brain._column_hint("In which month was the total Revenue highest?", loaded.store.tables())
    assert "revenue is a column of table sales" in hint


def test_sql_fixups_widen_a_month_to_the_whole_month():
    from manthan.brain import sql_fixups

    sql, fixes = sql_fixups("What was the total revenue in Jaipur in March 2025?",
                            "SELECT SUM(revenue) FROM sales WHERE date = '2025-03-01' AND city = 'Jaipur'")
    assert "date >= DATE '2025-03-01' AND date < DATE '2025-04-01'" in sql and fixes
    sql, fixes = sql_fixups("Sales in Dec 2025?", "SELECT SUM(x) FROM t WHERE d = DATE '2025-12-01'")
    assert "d < DATE '2026-01-01'" in sql and fixes
    same, none = sql_fixups("What happened on 1 March 2025?", "SELECT * FROM t WHERE date = '2025-03-01'")
    assert none == [] and same.endswith("'2025-03-01'")
    same, none = sql_fixups("Total in March 2025?", "SELECT SUM(x) FROM t WHERE month(date) = 3")
    assert none == []


def test_result_notes_name_row_one_and_case_variants(loaded):
    from manthan.brain import _result_notes

    res = loaded.router.query("SELECT city, SUM(revenue) AS total FROM sales GROUP BY 1 ORDER BY 2 DESC", who="ai")
    notes = _result_notes(res)
    assert "Row 1 (the top of this ordered result): city = Delhi, total = " in notes
    assert "'Delhi' and 'delhi' differ only in capital letters" in notes


def test_month_fixup_is_applied_in_the_sql_first_step(loaded, samples):
    loaded.ollama.sql_script = lambda messages: {"content": '{"sql": "SELECT SUM(revenue) AS total FROM sales '
                                                             'WHERE date = \'2025-03-01\' AND city = \'Jaipur\'"}'}
    res = loaded.brain.answer("What was the total revenue in Jaipur in March 2025?", save=False)
    rec = res["meta"]["tools"][0]
    assert rec["fixes"] and rec["result"]["rows"][0][0] == _truth_revenue(samples, "Jaipur", 3)
