"""Small pure functions: number formatting/parsing, the calculator, the answer check, SQL guard."""

import pytest

from manthan.calc import CalcError, calculate
from manthan.config import ollama_url_from_env
from manthan.numbers import find_numbers, fmt_compact, fmt_number, fmt_pct
from manthan.tables import QueryError, sql_name, strip_sql
from manthan.verify import check_answer


def test_indian_and_international_grouping():
    assert fmt_number(4820113, "indian") == "48,20,113"
    assert fmt_number(4820113, "international") == "4,820,113"
    assert fmt_number(-1234.5, "indian") == "-1,234.5"
    assert fmt_number(999, "indian") == "999"
    assert fmt_compact(4820113, "indian") == "48.2 lakh"
    assert fmt_compact(123456789, "indian") == "12.3 crore"
    assert fmt_compact(320250, "international") == "320K"   # regression: was "32K"
    assert fmt_compact(10590344, "international") == "10.6M"
    assert fmt_pct(0.183) == "18.3%"
    assert fmt_pct(1.5) == "150%"


def test_find_numbers_units_and_skips():
    nums = {n.raw: n.value for n in find_numbers("Revenue was ₹48.2 lakh, up 18% to 1,20,000 cups and 3.4M views.")}
    assert nums["₹48.2 lakh"] == pytest.approx(4_820_000)
    assert nums["18%"] == 18
    assert nums["1,20,000"] == 120000
    assert nums["3.4M"] == pytest.approx(3_400_000)
    skipped = find_numbers("On 2025-03-14 and 14/03/2025 and 12 Mar 2025 at 10:30 see [S2].\n1. first item")
    assert [n.raw for n in skipped if not n.plain_small] == []


def test_calculator():
    assert calculate("1,200 + 300") == 1500
    assert calculate("growth(5120, 4310)") == pytest.approx(18.7935, rel=1e-4)
    assert calculate("mean([2, 4, 9])") == 5
    assert calculate("12,34,567 * 2") == 2469134
    for bad in ("__import__('os')", "open('x')", "9**99999", "1/0", "a.b"):
        with pytest.raises(CalcError):
            calculate(bad)


def test_check_answer_found_derived_unverified():
    evidence_values = [5120, 4310]
    r = check_answer("Sales were 5,120 against 4,310, a rise of 810 (18.8%). Profit was 777.", [], evidence_values)
    assert "5,120" in r["found"] and "4,310" in r["found"]
    derived = {d["number"] for d in r["derived"]}
    assert "810" in derived and "18.8%" in derived
    assert r["unverified"] == ["777."] or r["unverified"] == ["777"]
    assert not r["ok"]


def test_check_answer_rounding_and_lakh():
    r = check_answer("About 48.2 lakh in total.", [], [4820113])
    assert r["ok"] and r["found"]


def test_sql_guard():
    assert strip_sql("SELECT 1;") == "SELECT 1"
    assert strip_sql("```sql\nselect * from t\n```") == "select * from t"
    assert strip_sql("-- note\nWITH x AS (SELECT 1) SELECT * FROM x") .startswith("WITH")
    for bad in ("DROP TABLE t", "SELECT 1; DROP TABLE t", "INSERT INTO t VALUES (1)", "ATTACH 'x.db'",
                "COPY t TO 'x.csv'", "PRAGMA version", "INSTALL httpfs"):
        with pytest.raises(QueryError):
            strip_sql(bad)
    assert strip_sql("SELECT 'a;b' AS x") == "SELECT 'a;b' AS x"


def test_sql_names():
    assert sql_name("Revenue (₹)") == "revenue"
    assert sql_name("Order") == "order_"
    assert sql_name("2025 Sales") == "c_2025_sales"
    assert sql_name("नाम", "col_3") == "col_3"


def test_ollama_host_env(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11500")
    assert ollama_url_from_env() == "http://127.0.0.1:11500"
    monkeypatch.setenv("OLLAMA_HOST", "http://[::1]:11434")
    assert ollama_url_from_env() == "http://[::1]:11434"
    monkeypatch.delenv("OLLAMA_HOST")
    assert ollama_url_from_env() == "http://127.0.0.1:11434"
