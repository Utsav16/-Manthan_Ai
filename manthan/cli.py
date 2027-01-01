"""Command line. `manthan` with no arguments opens the window; everything else works in a terminal too."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from manthan import __version__, config


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _core():
    from manthan.core import Core

    return Core()


def _ensure_ollama(c, quiet: bool = False) -> bool:
    if c.ollama.is_up():
        return True
    if not c.settings.get("start_ollama"):
        return False
    ok, state = c.service.ensure_running()
    if not quiet and not ok:
        print(f"(Ollama: {state})", file=sys.stderr)
    return ok


def _prepare(c, quiet: bool = False) -> None:
    c.databases.connect_all()
    summary = c.indexer.scan()
    if not quiet and (summary["new"] or summary["changed"] or summary["removed"]):
        print(f"(index: {summary['new']} new, {summary['changed']} changed, {summary['removed']} removed)", file=sys.stderr)
    pending = c.store.count_without_vectors(c.settings.get("embed_model"))
    if pending and c.ollama.is_up() and c.ollama.has_model(c.settings.get("embed_model")):
        if not quiet:
            print(f"(learning the meaning of {pending} passages…)", file=sys.stderr)
        c.indexer.embed_pending()


def cmd_ask(args) -> int:
    c = _core()
    try:
        _ensure_ollama(c, args.json)
        _prepare(c, args.json)
        events: list[dict] = []

        def emit(e):
            events.append(e)
            if args.json:
                return
            t = e.get("type")
            if t == "token":
                print(e["text"], end="", flush=True)
            elif t == "tool_start":
                arg = e["args"].get("sql") or e["args"].get("expression") or e["args"].get("query") or ""
                print(f"\n[{e['name']}] {' '.join(arg.split())[:300]}", file=sys.stderr, flush=True)
            elif t == "tool" and not e["record"].get("ok"):
                print(f"[{e['record']['name']} failed] {e['record'].get('error', '')}", file=sys.stderr, flush=True)
            elif t == "step_end":
                print(file=sys.stderr)
            elif t == "redo":
                print("\n[re-checking numbers…]", file=sys.stderr, flush=True)
            elif t == "verify":
                r = e["result"]
                if r["checked"]:
                    mark = "✓" if r["ok"] else "⚠"
                    tail = "" if r["ok"] else " not found: " + ", ".join(r["unverified"])
                    print(f"\n\n[{mark} {r['checked']} number(s) checked against your data{tail}]", file=sys.stderr)

        res = c.brain.answer(args.question, chat_id=None, deep=args.deep, emit=emit, save=False)
        if args.json:
            out = {"answer": res["content"], "meta": {k: v for k, v in res["meta"].items() if k != "trace"}}
            print(json.dumps(out, ensure_ascii=False, default=str, indent=2))
        else:
            src = res["meta"].get("sources") or []
            if src:
                print("\nSources: " + "; ".join(f"[{s['tag']}] {s['file']}{' ' + s['locator'] if s['locator'] else ''}"
                                                for s in src), file=sys.stderr)
            print()
        return 0
    finally:
        c.close()


def cmd_chat(args) -> int:
    c = _core()
    try:
        _ensure_ollama(c)
        _prepare(c)
        chat_id = c.store.new_chat("Terminal chat")
        print("Manthan terminal chat. Type your question; an empty line or Ctrl+C quits.\n")
        while True:
            try:
                q = input("you › ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not q:
                break
            print("manthan › ", end="", flush=True)

            def emit(e):
                if e.get("type") == "token":
                    print(e["text"], end="", flush=True)
                elif e.get("type") == "tool_start":
                    print(f"\n  [{e['name']}]", end="\n", flush=True)
            c.brain.answer(q, chat_id=chat_id, emit=emit)
            print("\n")
        return 0
    finally:
        c.close()


def cmd_add(args) -> int:
    c = _core()
    try:
        for p in args.paths:
            try:
                info = c.indexer.add_source(p)
                print(f"added {info['path']}")
            except (OSError, ValueError) as exc:
                print(f"skipped {p}: {exc}", file=sys.stderr)
        summary = c.indexer.scan()
        print(f"read {summary['new'] + summary['changed']} file(s), {summary['errors']} error(s)")
        if c.ollama.is_up():
            c.indexer.embed_pending()
        return 0
    finally:
        c.close()


def cmd_sources(args) -> int:
    c = _core()
    try:
        rows = c.store.sources()
        if not rows:
            print("No sources yet. Add one with: manthan add <folder or file>")
        for s in rows:
            print(f"{s['id']:>3}  {s['path']}  ({s['n_files']} files, {s['n_chunks']} passages, {s['n_errors'] or 0} errors)")
        return 0
    finally:
        c.close()


def cmd_remove(args) -> int:
    c = _core()
    try:
        for s in c.store.sources():
            if str(s["id"]) == args.source or Path(s["path"]) == Path(args.source).expanduser().resolve():
                c.indexer.remove_source(s["id"])
                print(f"removed {s['path']}")
                return 0
        print("no such source", file=sys.stderr)
        return 1
    finally:
        c.close()


def cmd_scan(args) -> int:
    c = _core()
    try:
        _ensure_ollama(c, quiet=True)
        print(c.indexer.scan())
        if c.ollama.is_up():
            print(f"embedded {c.indexer.embed_pending()} passages")
        return 0
    finally:
        c.close()


def cmd_insights(args) -> int:
    c = _core()
    try:
        kind = "vish" if args.vish else "ratna" if args.ratna else None
        rows = c.store.insights(kind)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, default=str, indent=2))
            return 0
        if not rows:
            print("No findings yet. Add a CSV or Excel file first.")
        for i in rows:
            tag = "RATNA" if i["kind"] == "ratna" else "VISH "
            print(f"{tag}  {i['title']}\n       {i['detail']}\n       ({i['file_name']} · {i['table_name']})\n")
        return 0
    finally:
        c.close()


def cmd_sample(args) -> int:
    c = _core()
    try:
        src = config.package_dir() / "samples"
        dst = c.home / "samples"
        if not dst.exists():
            shutil.copytree(src, dst)
        c.indexer.add_source(str(dst))
        summary = c.indexer.scan()
        print(f"sample data added from {dst}: {summary['new'] + summary['changed']} files read")
        return 0
    finally:
        c.close()


def doctor_checks() -> list[dict]:
    checks = []

    def add(name, ok, detail="", fix=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "fix": fix})

    v = sys.version_info
    add("Python 3.10+", v >= (3, 10), f"{v.major}.{v.minor}.{v.micro}", "Install Python 3.12 from python.org")
    for mod in ("duckdb", "numpy", "openpyxl", "pypdf", "webview"):
        try:
            m = importlib.import_module(mod)
            add(f"package {mod}", True, getattr(m, "__version__", ""))
        except Exception as exc:  # pragma: no cover - depends on the machine
            add(f"package {mod}", False, str(exc)[:120], f"pip install {mod if mod != 'webview' else 'pywebview'}")
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        add("SQLite full-text search (FTS5)", True)
    except sqlite3.OperationalError:
        add("SQLite full-text search (FTS5)", False, "keyword search falls back to a slower method")
    if sys.platform.startswith("linux"):
        gui = any(importlib.util.find_spec(m) for m in ("PyQt6", "PyQt5", "PySide6", "gi"))
        add("window toolkit (Qt or GTK)", gui, "", "pip install 'pywebview[qt]'  (or use: manthan chat)")
    home = config.home()
    add("data folder writable", home.exists(), str(home))
    free_gb = shutil.disk_usage(home).free / 1024**3
    add("free disk space", free_gb > 4, f"{free_gb:.1f} GB free", "Models need about 3 GB")
    ram = config.total_ram_gb()
    add("memory (RAM)", ram == 0 or ram >= 6, f"{ram:.1f} GB", "8 GB or more recommended")
    from manthan.ollama import Ollama, find_ollama_binary

    settings = config.Settings()
    binary = find_ollama_binary()
    add("Ollama installed", binary is not None, binary or "", "Install from https://ollama.com/download")
    o = Ollama(settings.ollama_url)
    ver = o.version()
    add("Ollama running", ver is not None, f"v{ver} at {o.url}" if ver else o.url, "Run: ollama serve  (Manthan starts it too)")
    if ver:
        names = o.model_names()
        for key in ("chat_model", "embed_model"):
            m = settings.get(key)
            add(f"model {m}", o.has_model(m, names), "", f"ollama pull {m}")
    return checks


def cmd_doctor(args) -> int:
    checks = doctor_checks()
    if args.json:
        print(json.dumps({"version": __version__, "checks": checks, "machine": config.machine_summary()}, indent=2))
    else:
        print(f"Manthan {__version__} on {config.machine_summary()['os']}\n")
        for ch in checks:
            mark = "✓" if ch["ok"] else "✗"
            line = f" {mark} {ch['check']}" + (f"  ({ch['detail']})" if ch["detail"] else "")
            print(line)
            if not ch["ok"] and ch["fix"]:
                print(f"     → {ch['fix']}")
    core_ok = all(ch["ok"] for ch in checks if ch["check"].startswith(("Python", "package", "data folder")))
    return 0 if core_ok else 1


def cmd_models(args) -> int:
    from manthan.ollama import Ollama, OllamaService

    settings = config.Settings()
    o = Ollama(settings.ollama_url)
    service = OllamaService(o, config.home() / "logs")
    if not o.is_up():
        ok, state = service.ensure_running()
        if not ok:
            print(f"Ollama is not running ({state}). Install it from https://ollama.com/download", file=sys.stderr)
            return 1
    try:
        return _models(args, settings, o)
    finally:
        service.stop()  # only stops a server this command started


def _models(args, settings, o) -> int:
    wanted = []
    if args.pull:
        wanted.append(args.pull)
    if args.pull_recommended:
        wanted += [config.recommended_chat_model(), settings.get("embed_model")]
        settings.set("chat_model", config.recommended_chat_model())
    for name in wanted:
        if o.has_model(name):
            print(f"{name}: already downloaded")
            continue
        print(f"downloading {name} …")
        last = [""]

        def progress(item):
            total, done = item.get("total"), item.get("completed")
            msg = item.get("status", "")
            if total and done:
                msg = f"{msg} {done / total:5.1%}"
            if msg != last[0]:
                print(f"\r  {msg:<60}", end="", flush=True)
                last[0] = msg
        o.pull(name, on_progress=progress)
        print(f"\r  {name}: ready{' ' * 50}")
    for n in o.model_names():
        mark = "*" if o.same_model(n, settings.get("chat_model")) or o.same_model(n, settings.get("embed_model")) else " "
        print(f" {mark} {n}")
    return 0


def cmd_exam(args) -> int:
    from manthan.exam import make_questions, run_exam

    c = _core()
    try:
        _ensure_ollama(c, quiet=args.json)
        _prepare(c, quiet=args.json)
        c.databases.connect_all()
        qs = make_questions(c.router.internal(), c.store.tables(), n=args.n, seed=args.seed, style=c.settings.number_style)
        if not qs:
            print("No tables to write an exam from. Add a CSV or Excel file first.", file=sys.stderr)
            return 1

        def emit(e):
            if args.json:
                return
            if e.get("phase") == "question":
                print(f"[{e['i'] + 1}/{e['n']}] {e['question']}", flush=True)
            elif e.get("phase") == "graded":
                print("    ✓ correct" if e["correct"] else "    ✗ wrong", flush=True)
        summary = run_exam(c.brain, qs, emit=emit)
        c.store.set_meta("last_exam", summary)
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, default=str, indent=2))
        else:
            print(f"\nPariksha: {summary['score']}/{summary['total']} with {summary['model']} in {summary['seconds']}s")
        return 0
    finally:
        c.close()


def cmd_train(args) -> int:
    from manthan.training import export_dataset, import_gguf

    c = _core()
    try:
        if args.action == "export":
            r = export_dataset(c.store, c.router.internal(), c.settings, c.home / "training",
                               blocked=c.databases.blocked_views())
            print(f"wrote {r['examples']} examples ({r['from_feedback']} from feedback, {r['from_exam']} from the exam)")
            print(f"folder: {r['folder']}  (see HOW_TO_TRAIN.md)")
            return 0
        if not args.file:
            print("usage: manthan train import path/to/model.gguf", file=sys.stderr)
            return 2
        _ensure_ollama(c)
        name = import_gguf(Path(args.file), args.name, c.settings.get("chat_model"), c.ollama)
        print(f"created Ollama model {name}. Compare with: manthan exam, then switch in Settings › Model.")
        return 0
    finally:
        c.close()


def cmd_db(args) -> int:
    from manthan.databases import KINDS, DatabaseError, DatabaseManager

    c = _core()
    try:
        if args.action == "list":
            c.databases.connect_all()
            rows = c.databases.status()
            if not rows:
                print("No databases connected. Example: manthan db add sqlite shop --path shop.sqlite --all-tables")
            for d in rows:
                print(f"{d['name']:<14} {d['label']}  ({len(d['tables'])} tables, "
                      f"{'connected' if d['connected'] else 'not connected'})")
            return 0
        if args.action == "remove":
            args.name = args.name or args.kind       # `manthan db remove shop`
            db = next((d for d in c.store.databases() if d["name"] == args.name), None)
            if not db:
                print("no such database", file=sys.stderr)
                return 1
            c.databases.remove(db["id"])
            print(f"disconnected {args.name}: its tables, findings and saved password were removed")
            return 0
        # add
        if args.kind not in KINDS:
            print(f"kind must be one of: {', '.join(KINDS)}", file=sys.stderr)
            return 2
        server = KINDS[args.kind]["server"]
        params = ({"host": args.host, "port": args.port or KINDS[args.kind]["port"], "database": args.database,
                   "user": args.user} if server else {"path": args.path})
        password = None
        if server:
            import getpass

            password = os.environ.get("MANTHAN_DB_PASSWORD") or getpass.getpass(f"Password for {args.user}: ")
        try:
            tables = DatabaseManager.inspect(args.kind, params, password)
            chosen = [t for t in tables if args.all_tables or t["table"] in (args.table or []) or t["name"] in (args.table or [])]
            if not chosen:
                print("Tables found (pick with --table, or use --all-tables):")
                for t in tables:
                    print("  " + t["table"])
                return 1
            result = c.databases.add(args.kind, args.name, params, password, [{"table": t["table"]} for t in chosen],
                                     args.allow_training)
        except DatabaseError as exc:
            print(f"could not connect: {exc}", file=sys.stderr)
            return 1
        print(f"connected {result['name']}: {result['tables']} table(s), read-only. Password: {result['password_saved']}.")
        for t in c.store.tables():
            if t["name"].startswith(result["name"] + "__"):
                print(f"  {t['name']}  ({t['n_rows']:,} rows)")
        return 0
    finally:
        c.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="manthan", description="Manthan: a private AI that churns your files into answers.")
    p.add_argument("--version", action="version", version=f"manthan {__version__}")
    p.add_argument("--debug", action="store_true", help="open the window with developer tools")
    p.add_argument("--smoke-window", action="store_true", help=argparse.SUPPRESS)  # CI: open, check, close
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("ask", help="ask one question in the terminal")
    s.add_argument("question")
    s.add_argument("--deep", action="store_true", help="think more carefully (slower)")
    s.add_argument("--json", action="store_true", help="print the answer and its evidence as JSON")
    s.set_defaults(func=cmd_ask)
    sub.add_parser("chat", help="chat in the terminal (no window needed)").set_defaults(func=cmd_chat)
    s = sub.add_parser("add", help="add folders or files")
    s.add_argument("paths", nargs="+")
    s.set_defaults(func=cmd_add)
    sub.add_parser("sources", help="list what Manthan reads").set_defaults(func=cmd_sources)
    s = sub.add_parser("remove", help="stop reading a source (by id or path)")
    s.add_argument("source")
    s.set_defaults(func=cmd_remove)
    sub.add_parser("scan", help="re-read new and changed files now").set_defaults(func=cmd_scan)
    s = sub.add_parser("insights", help="show Ratna (findings) and Vish (data problems)")
    s.add_argument("--ratna", action="store_true")
    s.add_argument("--vish", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_insights)
    sub.add_parser("sample", help="add the made-up sample data").set_defaults(func=cmd_sample)
    s = sub.add_parser("doctor", help="check that everything is installed")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_doctor)
    s = sub.add_parser("models", help="list or download models")
    s.add_argument("--pull", metavar="NAME")
    s.add_argument("--pull-recommended", action="store_true", help="download the models that suit this computer")
    s.set_defaults(func=cmd_models)
    s = sub.add_parser("exam", help="Pariksha: test the model on questions written from your tables")
    s.add_argument("-n", type=int, default=10)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_exam)
    s = sub.add_parser("db", help="connect a database (read-only): list | add | remove")
    s.add_argument("action", choices=["list", "add", "remove"])
    s.add_argument("kind", nargs="?", help="postgres | mysql | sqlite | duckdb (for add)")
    s.add_argument("name", nargs="?", help="a short name, used as the table prefix")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int)
    s.add_argument("--database")
    s.add_argument("--user")
    s.add_argument("--path", help="the .sqlite / .duckdb file")
    s.add_argument("--table", action="append", help="a table to include (repeat); default: ask")
    s.add_argument("--all-tables", action="store_true")
    s.add_argument("--allow-training", action="store_true", help="allow these tables in training exports")
    s.set_defaults(func=cmd_db)
    s = sub.add_parser("train", help="export training data or import a fine-tuned model")
    s.add_argument("action", choices=["export", "import"])
    s.add_argument("file", nargs="?")
    s.add_argument("--name", default="manthan-tuned")
    s.set_defaults(func=cmd_train)
    return p


def main(argv: list[str] | None = None) -> int:
    _utf8()
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        return gui_main(debug=args.debug, smoke=args.smoke_window)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


def gui_main(debug: bool = False, smoke: bool = False) -> int:
    try:
        from manthan.app import run
    except ImportError as exc:
        print(f"The window cannot open ({exc}). Use `manthan chat` in the terminal, or run `manthan doctor`.",
              file=sys.stderr)
        return 1
    try:
        return run(debug=debug, smoke=smoke)
    except Exception as exc:  # e.g. no GUI toolkit on Linux
        print(f"The window could not open: {exc}\nTry `manthan doctor`, or use `manthan chat` in the terminal.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
