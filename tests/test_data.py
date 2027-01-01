"""Reading files, loading tables, the SQL sandbox, Ratna & Vish, indexing and search."""

import csv
import datetime as dt
import os
import time
from pathlib import Path

import pytest

from manthan.readers import chunk_blocks, read_document
from manthan.tables import QueryError, TableStore


def _truth_revenue(samples: Path, city=None, month=None) -> int:
    total = 0
    with open(samples / "sales.csv", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            d = dt.datetime.strptime(row["Date"], "%d/%m/%Y")
            if city and row["City"] != city:
                continue
            if month and d.month != month:
                continue
            if row["Revenue (₹)"].strip():
                total += int(row["Revenue (₹)"].replace(",", ""))
    return total


def test_read_every_sample_format(samples):
    notes = samples / "notes"
    pdf = read_document(notes / "delhi_lease_summary.pdf")
    assert pdf[0].locator == "page 1" and "85,000" in pdf[0].text
    docx = read_document(notes / "staff_handbook.docx")
    assert any(b.heading == "Cash and refunds" and "₹200" in b.text for b in docx)
    md = read_document(notes / "supplier_call_2025-07-28.md")
    assert any(b.heading == "Milk prices" and "₹4 per litre" in b.text for b in md)
    chunks = chunk_blocks(md, "supplier_call.md")
    assert all(len(t) <= 1400 for _, t, _ in chunks)
    assert chunks[0][0].startswith("supplier_call.md")


def test_pptx_and_html(tmp_path):
    import zipfile

    slide = ('<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
             'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>'
             '<a:p><a:r><a:t>Q3 review</a:t></a:r></a:p><a:p><a:r><a:t>Revenue up 12%</a:t></a:r></a:p>'
             '</p:spTree></p:cSld></p:sld>')
    path = tmp_path / "deck.pptx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", slide)
    blocks = read_document(path)
    assert blocks[0].locator == "slide 1" and blocks[0].heading == "Q3 review" and "12%" in blocks[0].text
    page = tmp_path / "p.html"
    page.write_text("<html><script>evil()</script><h1>Title</h1><p>Hello <b>world</b></p></html>", encoding="utf-8")
    text = read_document(page)[0].text
    assert "evil" not in text and "Hello world" in text


def test_table_types_fixes_and_day_first(tmp_path, samples):
    ts = TableStore(tmp_path / "t.duckdb")
    infos = ts.ingest(samples / "sales.csv", set())
    info = infos[0]
    types = {c.name: c.type for c in info.columns}
    assert types == {"date": "date", "city": "text", "item": "text", "cups": "integer", "revenue": "integer"}
    assert any("day/month/year" in f for f in info.fixes)
    assert any("commas or currency" in f for f in info.fixes)
    # 12/06/2025 must be 12 June, not 6 December
    assert ts.scalar("SELECT COUNT(*) FROM sales WHERE date = DATE '2025-06-12'") > 0
    assert ts.scalar("SELECT SUM(revenue) FROM sales WHERE city = 'Jaipur' AND month(date) = 3") == \
        _truth_revenue(samples, "Jaipur", 3)
    ts.close()


def test_excel_title_rows_are_skipped(tmp_path, samples):
    ts = TableStore(tmp_path / "t.duckdb")
    info = ts.ingest(samples / "expenses.xlsx", set())[0]
    assert [c.name for c in info.columns] == ["month", "city", "rent", "milk", "tea_leaves", "staff", "electricity"]
    assert info.columns[0].type == "date"
    assert ts.scalar("SELECT COUNT(*) FROM expenses") == 43
    ts.close()


def test_sql_sandbox_blocks_files_network_and_writes(tmp_path, samples):
    ts = TableStore(tmp_path / "t.duckdb")
    ts.ingest(samples / "sales.csv", set())
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n", encoding="utf-8")
    for sql in (f"SELECT * FROM read_csv('{secret.as_posix()}')",
                "SELECT * FROM read_csv('https://example.com/x.csv')",
                "SELECT getenv('PATH')"):
        with pytest.raises(QueryError):
            ts.query(sql)
    with pytest.raises(QueryError):
        ts.query("DELETE FROM sales")
    with pytest.raises(QueryError):
        ts.query("WITH x AS (SELECT 1) DELETE FROM sales")
    assert ts.scalar("SELECT COUNT(*) FROM sales") == 5214
    ts.close()


def test_sql_timeout(tmp_path, samples):
    ts = TableStore(tmp_path / "t.duckdb")
    ts.ingest(samples / "sales.csv", set())
    t0 = time.time()
    with pytest.raises(QueryError, match="longer than"):
        ts.query("SELECT COUNT(*) FROM range(1000000000) a, range(1000000000) b", timeout=1)
    assert time.time() - t0 < 10
    ts.close()


def test_vish_finds_exactly_the_planted_problems(loaded):
    vish = {i["code"]: i for i in loaded.store.insights("vish") if i["table_name"] == "sales"}
    assert vish["duplicates"]["title"] == "2 duplicate rows"
    assert "14 Mar 2025" in vish["date_gaps"]["detail"] and "15 Mar 2025" in vish["date_gaps"]["detail"]
    assert vish["date_gaps"]["title"].startswith("2 days missing")
    assert "delhi" in vish["case_variants"]["title"] and "Delhi" in vish["case_variants"]["title"]
    assert vish["blanks"]["title"].startswith("Revenue (₹) is blank in 3 rows")
    out = vish["outliers"]
    assert out["title"] == "1 suspicious value in Revenue (₹)"       # the extra-zero typo, not the Diwali rush
    assert "extra zero" in out["detail"]
    rows = loaded.tables.query(out["sql"]).rows
    assert rows[0][0] == "2025-06-12" and rows[0][1] == "Mumbai"
    assert "cleaned" in vish


def test_ratna_findings_have_working_proofs(loaded, samples):
    ratna = [i for i in loaded.store.insights("ratna") if i["table_name"] == "sales"]
    codes = {i["code"] for i in ratna}
    assert {"headline", "trend", "best_worst", "top_share", "spike"} <= codes
    headline = next(i for i in ratna if i["code"] == "headline")
    assert headline["title"].startswith("Total Revenue (₹)")
    total = loaded.tables.query(headline["sql"]).rows[0][0]
    assert total == _truth_revenue(samples)
    spike = next(i for i in ratna if i["code"] == "spike")
    assert "Oct 2025" in spike["title"]                          # the Diwali week
    for i in ratna:
        assert loaded.tables.query(i["sql"]).rows is not None   # every proof query runs


def test_indexer_tracks_changes(core, tmp_path):
    folder = tmp_path / "docs"
    (folder / "sub").mkdir(parents=True)
    (folder / ".git").mkdir()
    (folder / ".git" / "config.txt").write_text("should be skipped", encoding="utf-8")
    note = folder / "sub" / "plan.md"
    note.write_text("# Plan\nWe open in Pune in May.", encoding="utf-8")
    (folder / "~$lock.docx").write_text("office lock file", encoding="utf-8")
    core.indexer.add_source(str(folder))
    s = core.indexer.scan()
    assert s["new"] == 1 and s["errors"] == 0
    assert core.store.count_chunks() == 1
    time.sleep(0.05)
    note.write_text("# Plan\nWe open in Nagpur in June.", encoding="utf-8")
    os.utime(note, (time.time() + 5, time.time() + 5))
    s = core.indexer.scan()
    assert s["changed"] == 1
    assert "Nagpur" in core.store.chunks(core.store.keyword_search("Nagpur"))[0]["text"]
    note.unlink()
    s = core.indexer.scan()
    assert s["removed"] == 1 and core.store.count_chunks() == 0


def test_broken_file_does_not_stop_the_scan(core, tmp_path):
    folder = tmp_path / "mixed"
    folder.mkdir()
    (folder / "bad.pdf").write_bytes(b"%PDF-1.4 this is not really a pdf")
    (folder / "good.txt").write_text("Chai is ready at 7 am.", encoding="utf-8")
    core.indexer.add_source(str(folder))
    s = core.indexer.scan()
    assert s["errors"] == 1 and s["new"] == 1
    bad = [f for f in core.store.files() if f["name"] == "bad.pdf"][0]
    assert bad["status"] == "error" and bad["error"]


def test_refuses_whole_drive(core):
    with pytest.raises(ValueError):
        core.indexer.add_source(str(Path.home()))


def test_remove_source_drops_tables(loaded):
    src = loaded.store.sources()[0]
    assert "sales" in loaded.tables.existing_tables()
    loaded.indexer.remove_source(src["id"])
    assert "sales" not in loaded.tables.existing_tables()
    assert loaded.store.count_chunks() == 0 and not loaded.store.insights()


def test_search_keyword_and_hybrid(loaded):
    hits = loaded.searcher.search("What did the dairy say about milk prices in August?")
    assert hits[0].file.startswith("supplier_call")
    assert loaded.searcher.last_mode == "hybrid"
    hits = loaded.searcher.search("When did the Bengaluru outlet open?")
    assert hits[0].file == "bengaluru_launch.md"
    hits = loaded.searcher.search("refund approval rules")
    assert hits[0].file == "staff_handbook.docx"


def test_total_rows_are_not_counted(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Node", "Qty"])
    for i in range(50):
        ws.append(["A" if i % 2 else "B", 10])
    ws.append(["Grand Total", 500])
    path = tmp_path / "with_total.xlsx"
    wb.save(path)
    ts = TableStore(tmp_path / "t.duckdb")
    info = ts.ingest(path, set())[0]
    assert info.n_rows == 50 and ts.scalar("SELECT SUM(qty) FROM with_total") == 500
    assert any("total row" in f for f in info.fixes)
    ts.close()
