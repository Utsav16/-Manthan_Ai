<p align="center"><img src="manthan/assets/manthan.png" width="96" alt="Manthan logo: a churning spiral"></p>

<h1 align="center">Manthan</h1>
<p align="center"><b>Your data, churned into answers.</b><br>
A private AI for your own files: tables, notes, PDFs and Word documents. It runs on your computer with Ollama, in its own window, like ChatGPT, but nothing leaves the machine.</p>

<p align="center">
<a href="https://utsav16.github.io/-Manthan_Ai/"><b>Website + live proof</b></a> ·
<a href="#install">Install</a> ·
<a href="#how-it-works">How it works</a> ·
<a href="#teach-it-your-data-optional">Training</a> ·
<a href="https://github.com/Utsav16/-Manthan_Ai/actions/workflows/ci.yml"><img src="https://github.com/Utsav16/-Manthan_Ai/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
</p>

---

*Manthan* (मंथन) is the churning of the ocean in the old story: first the poison (vish) came up, then the treasures (ratna), and finally the nectar (amrit). Manthan does the same with your files:

| | What you get |
|---|---|
| **Vish** (the poison comes up first) | Problems in your data, found on their own the moment you add a table: duplicate rows, blanks, a value with an extra zero typed, "Delhi" vs "delhi", missing days, numbers saved as text, future dates. |
| **Ratna** (the treasures) | Findings before you ask: totals, month-on-month change, best and worst month, who brings the biggest share, the fastest mover, the busiest day. Every finding carries the SQL query that proves it. |
| **Your database** | Connect PostgreSQL, MySQL/MariaDB, SQLite or DuckDB and Manthan becomes a local AI for it: read-only, only the tables and columns you allow, sensitive columns masked, every query checked and logged. |
| **Amrit** (the nectar) | Answers to your questions in plain English, Hindi or Hinglish. Numbers come from real SQL on your tables, never from the model's memory, and **every number in the answer is checked against your data** before you see it. |

<p align="center"><img src="site/img/answer.png" width="860" alt="Manthan answering a number question: the SQL it ran, the result table and the number check"></p>
<p align="center"><sub>Real answers from Qwen3 1.7B, recorded by CI on GitHub's machines and shown in the app window. Left: chats. Middle: the answer, the SQL it ran and the verified number. Right: Ratna and Vish.</sub></p>

## Install

One command. It installs Python if needed, Manthan, [Ollama](https://ollama.com) and the right model for your computer's memory, then opens the app.

**Windows** (PowerShell):
```powershell
irm https://raw.githubusercontent.com/Utsav16/-Manthan_Ai/main/get.ps1 | iex
```
**macOS / Linux** (Terminal):
```sh
curl -fsSL https://raw.githubusercontent.com/Utsav16/-Manthan_Ai/main/get.sh | sh
```

Then open **Manthan** from the Start menu / Applications, or type `manthan`.

- **Needs:** 8 GB RAM or more (16 GB is comfortable), about 4 GB of disk for the models. No graphics card needed.
- **Model choice:** 12 GB+ RAM gets Qwen3 4B; smaller machines get Qwen3 1.7B. You can switch in Settings › Model.
- **Already have Python?** `pip install "manthan @ https://github.com/Utsav16/-Manthan_Ai/archive/refs/heads/main.zip"` then `manthan` (add `[qt]` on Linux).
- **Uninstall:** Windows: delete `%LOCALAPPDATA%\Manthan`, the Manthan shortcuts and `%USERPROFILE%\.manthan`. macOS/Linux: `rm -rf ~/.manthan ~/.local/bin/manthan` and the launcher.

## Works offline

The internet is needed once, to install Python packages, Ollama and the models. After that, nothing leaves your computer and nothing needs the internet: the model runs in Ollama on `127.0.0.1`, search, tables, chats and memory are local files, and the AI's SQL has network access switched off. CI **proves** this on every change. It cuts a Linux machine off from the internet (a network namespace with only loopback), checks that the internet really is unreachable, and then runs the real model on the sample data.

## Using it

1. **Add data**: a folder, some files, or drag them onto the window. It reads CSV, TSV, Excel, PDF (with text), Word, PowerPoint, Markdown, text, HTML and JSON. It only *reads*; it never changes or moves your files, and it picks up new and edited files by itself.
2. **Look at the panel on the right**: Ratna and Vish are already there. Click **Proof** to see the rows and the chart behind any finding.
3. **Ask**: *"Which city brings the most revenue?"*, *"Why did sales fall in July?"*, *"Supplier ne milk price ke baare mein kya kaha?"*. Open **How I got this** to see the passages it read, the SQL it ran and the result table.
4. **Think deeply** (switch under the box): slower, but it plans, checks every number and re-checks itself once if something does not match.
5. **Teach it**: 👍 good answers, 👎 and correct the bad ones. Say *"remember that I manage the Jaipur outlet"* and it remembers for every chat (Settings › Memory).

Try it first with the built-in **sample data**: a made-up tea-stall chain with a year of sales, costs and notes, and a few problems planted on purpose for Vish to find.

## Connect a database (read-only)

Settings › Your data › **Connect a database**, or in a terminal:

```sh
manthan db add postgres shop --host 127.0.0.1 --database shop --user manthan_ro --all-tables   # asks for the password
manthan db add sqlite crm --path ~/crm.sqlite --table customers --table orders
manthan db list
```

Tick the tables the AI may see and, for each column, choose **Show**, **Mask** or **Hide**. Sensitive-looking columns (email, phone, address, passwords, tokens…) start masked or hidden. After that you ask questions in plain language, and Ratna, Vish and Pariksha work on those tables too.

How it is kept safe, layer by layer:

| Layer | What it does |
|---|---|
| Your login | Use a read-only database user. The password goes to the OS keychain (Windows Credential Manager, macOS Keychain, Secret Service on Linux), never into Manthan's files, and the AI never sees it. |
| Read-only connection | The database is attached `READ_ONLY` inside a private DuckDB engine. CI checks that writes fail **even with an owner login** that could write. |
| Views, not tables | The AI only sees views of the tables you ticked. Hidden columns are left out. Masked columns show as stable pseudonyms (`masked-3f2a9c1e`), so counts and joins still work but the real values never reach the model. |
| Locked engine | After the views are built, file access, network access and new attachments are switched off, and the configuration is locked. |
| Query check | Every AI query is parsed before it runs. It must be one `SELECT` using only the approved views. Raw tables (even by name), system tables, table functions and joins across sources are refused. |
| Limits and log | Each query has a time limit and a row limit. Every AI query, allowed or refused, goes to `logs/queries.jsonl` (Settings › Your data › Show the query log). |
| Training privacy | Database tables are left out of training exports unless you allow it for that database. |

CI tests all of this against real PostgreSQL 16 and MySQL 8.4 servers on every change. Masking keeps real values out of the AI's sight and out of its answers. It does not encrypt your database.

**Creating a read-only user** (recommended; takes a minute):

```sql
-- PostgreSQL
CREATE ROLE manthan_ro LOGIN PASSWORD 'choose-a-password';
GRANT USAGE ON SCHEMA public TO manthan_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO manthan_ro;
ALTER ROLE manthan_ro SET statement_timeout = '30s';

-- MySQL / MariaDB
CREATE USER 'manthan_ro'@'localhost' IDENTIFIED BY 'choose-a-password';
GRANT SELECT ON shop.* TO 'manthan_ro'@'localhost';
```

PostgreSQL and MySQL need a small DuckDB connector that downloads once, the first time you connect. After that it works without the internet.

## How it works

```
┌──────────────────────────────── YOUR COMPUTER ────────────────────────────────┐
│                                                                               │
│  DESKTOP WINDOW (pywebview: Edge WebView2 / WebKit / Qt)                      │
│    chats · answer with steps, chart, sources · Ratna/Vish panel · settings    │
│                  │ direct JavaScript ↔ Python bridge, no network port         │
│  ORCHESTRATOR ───┴──────────────────────────────────────────────┐             │
│    question → search → tables → model with tools → number check  │             │
│        │            │              │               │             │   OLLAMA    │
│   ┌────▼────┐  ┌────▼─────┐   ┌────▼─────┐   ┌─────▼────┐        └──► Qwen3 +  │
│   │ SEARCH  │  │   SQL    │   │  CALC    │   │  MEMORY  │            embed     │
│   │ BM25 +  │  │ DuckDB,  │   │ safe     │   │ you,     │            model     │
│   │ meaning │  │ read-only│   │ maths    │   │ feedback │         (localhost)  │
│   └────▲────┘  └────▲─────┘   └──────────┘   └──────────┘                      │
│        │            │                                                          │
│   INDEXER: watches your folders, reads (never writes), cleans tables,          │
│            finds Ratna & Vish with plain SQL                                   │
│        ▲                                                                       │
│   YOUR FILES (added by you, whenever you like)                                 │
└────────────────────────────────────────────────────────────────────────────────┘
          optional: training data you export ──► Kaggle free GPU (LoRA) ──► back into Ollama
```

- **Search** is hybrid: SQLite full-text search (BM25) plus embeddings from Ollama, merged with reciprocal-rank fusion. It still works, with keywords only, while the embedding model is missing.
- **Tables** go into DuckDB. Every column's type is decided by Manthan itself: `"1,240"`, `₹500` and `(300)` become numbers, `12/06/2025` is read day-first (June, not December), spaces are trimmed, and each fix is reported.
- **The model** (Qwen3 by default) gets the relevant passages, the table layouts and four tools: `run_sql`, `calculate`, `search_documents`, `remember`. Text-style tool calls (`<tool_call>…</tool_call>`) are understood too.
- **The number check** collects every number in the SQL results, calculations, passages and your question. A number in the answer that is not there, and cannot be worked out from two of them (sum, difference, ratio, % change), is flagged. If that happens on a number question without SQL, Manthan makes the model re-check once with SQL before showing the answer.
- **Pariksha** (exam): Manthan writes an exam from *your* tables, with the right answers computed by SQL, and scores the model on it. This is how you know how far to trust it on your data, and whether a fine-tuned model is actually better.

<p align="center"><img src="site/img/findings.png" width="860" alt="A ranking answered with SQL and a chart, with data problems listed on the right"></p>
<p align="center"><sub>A ranking answered with SQL and a chart. The lowercase "delhi" bar is a real data problem, and Vish lists it on the right.</sub></p>

## Screenshots

| | |
|---|---|
| ![Choose what the AI may see: tick tables, and for each column Show, Mask or Hide](site/img/db_privacy.png) | ![The query log: every AI query, allowed or refused, with where it ran](site/img/query_log.png) |
| **Connect a database:** tick tables, and for each column choose Show, Mask or Hide. Email and phone start masked, password_hash hidden. | **Query log:** every SQL query the AI wrote, allowed or refused, with the database it ran on. These are example queries. |
| ![Your data: folders and a connected database, read-only](site/img/db_sources.png) | ![Dark theme: a question about notes answered from the cited passage](site/img/dark.png) |
| **Your data:** a folder and a connected SQLite database, read-only and kept out of training exports. | **Dark theme:** a real answer from Qwen3 1.7B (recorded by CI) about the supplier's notes, citing the passage. |

The database screenshots use a made-up SQLite shop database.

## Privacy and safety

- Files, index, chats and memory stay on your computer (`~/.manthan`). There are no accounts and no telemetry.
- The app opens **no network port**: the window talks to Python directly. Only Ollama listens, and only on `127.0.0.1`.
- The model's SQL runs on a **read-only** DuckDB connection with file and network access switched off, one statement at a time, with a time limit. It can read your tables and nothing else.
- Everything shown in the window is HTML-escaped, and the page's Content-Security-Policy blocks all remote content.
- Training data leaves your computer only if **you** upload it to Kaggle. Don't upload data you are not allowed to share (work data usually isn't).
- Connected databases are read-only, with an allowlist, masking and an audit log (see [Connect a database](#connect-a-database-read-only)). For a company database, check your company's rules first, even though the data stays on your computer.

## Teach it your data (optional)

Day to day, Manthan learns without training: new files are searchable at once, memory carries your preferences, and 👍 answers become style examples.

To really fine-tune the model on your data:

1. Settings › Pariksha & training › **Export training data**, or `manthan train export`. This writes `train.jsonl` from your 👍 answers, your corrections and hundreds of exam questions paired with the exact SQL, so the model learns *your* tables. It also writes a ready Kaggle notebook and `HOW_TO_TRAIN.md`.
2. On Kaggle (free T4 GPU), upload the data privately, import the notebook and run it. It fine-tunes Qwen3 4B with LoRA (Unsloth) and saves a 4-bit GGUF, in about an hour.
3. **Import tuned model** in Settings (or `manthan train import model.gguf`). Manthan registers it with Ollama using the base model's chat template, runs Pariksha on the old and the new model, and only suggests switching if the new one scores higher.

Status: the export and the template rendering are tested in CI; the Kaggle notebook itself has not been run by CI (it needs a GPU and a Kaggle account).

## Command line

```
manthan                     open the window
manthan ask "question"      answer in the terminal (--deep, --json)
manthan chat                terminal chat (no window needed)
manthan add <folder|file>   add data          manthan sources / remove <id>
manthan db add|list|remove  connect a database (read-only, masked columns, audit log)
manthan insights            Ratna and Vish    (--vish / --ratna / --json)
manthan exam -n 10          Pariksha on your tables
manthan doctor              check the installation
manthan models --pull-recommended
manthan train export | import <file.gguf>
```

## What the real model taught us

The first CI run with a real Qwen3 1.7B was humbling, and useful. On document questions it was good (right passage, all four numbers verified, about 11 s). On table questions it often **never called SQL**. It answered "there is no data for Jaipur in March" (there was) and scored **1/6 on Pariksha**. Small models don't reliably decide to use tools by themselves.

So Manthan no longer leaves that choice to the model (the numbers below are from the next CI run). For any question that touches your tables, it:
1. asks the model for **only the SQL**, in a strict JSON format;
2. runs it, and repairs it once if DuckDB returns an error;
3. gives the exact rows to the answer step.

Result on the next run: **Pariksha 5/6** and the exact Jaipur total (141,900), every number verified. One answer still read the wrong row of a ranked result (it picked the `delhi` spelling variant), so result rows are now numbered, with digits grouped. Passages are cited only for facts taken from them. A second search hop looks in your notes for what the SQL found (for example "Delhi") when you ask what the notes say. The training export teaches both steps (question → SQL, and SQL results → answer), using the exam's exact SQL. The website's live proof shows how the current version does.

## Speed and honesty

A local model on a laptop CPU is slower than ChatGPT. Answers start after a few seconds and a number question takes two model calls (one to write SQL, one to answer). The CI panel on the [website](https://utsav16.github.io/-Manthan_Ai/) shows real timings, tokens per second and the Pariksha score of Qwen3 1.7B on GitHub's machines, updated on every change. Small models do make mistakes; that is why every answer shows its SQL, its sources and the number check, and why Pariksha exists.

Not done yet: OCR for scanned PDFs, password-protected files, and images.

## Development

```sh
git clone https://github.com/Utsav16/-Manthan_Ai.git manthan && cd manthan
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -m "not ollama"             # everything except the real-model test
python scripts/dev_app.py          # open the real window with the test model (no Ollama needed)
```

CI runs on every push, on Windows, macOS and Linux:
- the test suite (Python 3.10 and 3.13);
- the one-command installer, followed by a check of the installed app that includes opening the real window;
- an end-to-end run with a real Qwen3 1.7B in Ollama, once normally and once with the internet cut off, with the results published to the website;
- database tests against real PostgreSQL and MySQL servers.

Sample data: `python scripts/make_samples.py` (everything in it is invented). Icon: `python scripts/make_icon.py`.

## License

MIT. Made with Python, pywebview, DuckDB, SQLite, NumPy, openpyxl, pypdf and Ollama.
