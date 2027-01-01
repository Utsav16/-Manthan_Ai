"""The desktop window: a native window (pywebview) showing the UI, with a direct
JavaScript <-> Python bridge. No web server and no network port are used."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from manthan import __version__, config
from manthan.core import Core
from manthan.databases import KINDS, DatabaseError, DatabaseManager
from manthan.exam import make_questions, run_exam
from manthan.readers import DOC_EXTS, TABLE_EXTS
from manthan.tables import QueryError

_STATE: dict = {}  # holds the Core; deliberately not an attribute of the JS API object


def core() -> Core:
    return _STATE["core"]


def build_html(theme: str = "light") -> str:
    ui = config.package_dir() / "ui"
    html = (ui / "index.html").read_text(encoding="utf-8")
    css = (ui / "app.css").read_text(encoding="utf-8")
    js = "\n".join((ui / name).read_text(encoding="utf-8") for name in ("md.js", "chart.js", "app.js"))
    return (html.replace("/*CSS*/", css).replace("/*THEME*/", theme)
            .replace("/*JS*/", js.replace("</script", "<\\/script")))


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - opens with the user's default app
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class EventPump:
    """Collects events from worker threads and delivers them to the page in small batches."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.window = None
        self._thread = threading.Thread(target=self._run, name="manthan-events", daemon=True)
        self._thread.start()

    def push(self, event: dict) -> None:
        self.q.put(event)

    def _run(self) -> None:
        while True:
            first = self.q.get()
            batch = [first]
            deadline = time.time() + 0.04
            while time.time() < deadline:
                try:
                    batch.append(self.q.get(timeout=max(0.0, deadline - time.time())))
                except queue.Empty:
                    break
            merged: list[dict] = []
            for e in batch:  # merge consecutive token/thinking events into one
                if merged and e.get("type") in ("token", "thinking") and merged[-1].get("type") == e["type"] \
                        and merged[-1].get("round") == e.get("round"):
                    merged[-1] = dict(merged[-1], text=merged[-1]["text"] + e["text"])
                else:
                    merged.append(e)
            if self.window is None:
                continue
            try:
                self.window.run_js("window.Manthan && Manthan.onEvents(" + json.dumps(merged, default=str) + ")")
            except Exception:
                pass


class Api:
    """Every public method here can be called from the page as window.pywebview.api.<name>()."""

    def __init__(self, pump: EventPump):
        self._pump = pump
        self._busy = False
        self._lock = threading.Lock()

    # ---- start-up & status --------------------------------------------------------
    def init(self):
        c = core()
        settings = c.settings.all()
        settings["last_exam"] = c.store.get_meta("last_exam")
        sample_dir = config.package_dir() / "samples"
        return {"settings": settings, "number_style": c.settings.number_style, "status": c.status(),
                "chats": c.store.chats(), "insights": c.store.insights(), "memory": c.store.memories(),
                "sample_dir": str(sample_dir) if sample_dir.exists() else None, "version": __version__}

    def status(self):
        return core().status()

    def number_style(self):
        return core().settings.number_style

    # ---- chats ----------------------------------------------------------------------
    def chats(self):
        return core().store.chats()

    def messages(self, chat_id):
        rows = core().store.messages(int(chat_id))
        for r in rows:
            r["meta"].pop("trace", None)
        return rows

    def delete_chat(self, chat_id):
        core().store.delete_chat(int(chat_id))
        return True

    def delete_all_chats(self):
        core().store.delete_all_chats()
        return True

    def export_chat(self, chat_id):
        """Save a chat as Markdown (answers, the SQL behind them and the sources)."""
        import webview

        c = core()
        chat = c.store.chat(int(chat_id))
        if not chat:
            return {"error": "No such chat"}
        lines = [f"# {chat['title']}", "", f"*Exported from Manthan on {time.strftime('%d %b %Y %H:%M')}*", ""]
        for m in c.store.messages(int(chat_id)):
            if m["role"] == "user":
                lines += [f"## {m['content']}", ""]
                continue
            lines += [m["content"], ""]
            meta = m.get("meta") or {}
            for t in meta.get("tools", []):
                if t.get("name") == "run_sql" and t.get("ok"):
                    lines += ["```sql", t["args"].get("sql", ""), "```", ""]
            cited = [s for s in meta.get("sources", []) if f"[{s['tag']}]" in (m["content"] or "")]
            if cited:
                lines += ["Sources: " + "; ".join(f"[{s['tag']}] {s['file']}{' ' + s['locator'] if s['locator'] else ''}"
                                                  for s in cited), ""]
            v = meta.get("verify") or {}
            if v.get("checked"):
                lines += [f"*{v['checked']} number(s) checked against the data"
                          + ("" if v.get("ok") else f"; not found: {', '.join(v.get('unverified', []))}") + "*", ""]
        win = self._pump.window
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in chat["title"])[:60].strip() or "chat"
        target = win.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{safe}.md") if win else None
        if not target:
            return {"cancelled": True}
        path = Path(target if isinstance(target, str) else target[0])
        path.write_text("\n".join(lines), encoding="utf-8")
        return {"path": str(path)}

    def rename_chat(self, chat_id, title):
        core().store.rename_chat(int(chat_id), str(title))
        return True

    def send(self, chat_id, text, deep=False):
        text = str(text or "").strip()
        if not text:
            return {"error": "Type a question first."}
        with self._lock:
            if self._busy:
                return {"error": "Still answering the previous question."}
            self._busy = True
        c = core()
        if not chat_id:
            chat_id = c.store.new_chat(text[:60])
        c.cancel.clear()
        threading.Thread(target=self._answer, args=(int(chat_id), text, bool(deep)), daemon=True).start()
        return {"chat_id": int(chat_id)}

    def _answer(self, chat_id: int, text: str, deep: bool) -> None:
        c = core()
        try:
            c.brain.answer(text, chat_id=chat_id, deep=deep, emit=self._pump.push, cancel=c.cancel)
        except Exception as exc:  # never leave the UI waiting
            self._pump.push({"type": "error", "text": f"Something went wrong: {exc}"})
            self._pump.push({"type": "done", "message_id": None, "content": f"Sorry, something went wrong: {exc}",
                             "meta": {}})
        finally:
            with self._lock:
                self._busy = False

    def stop(self):
        core().cancel.set()
        return True

    def feedback(self, message_id, rating, correction=None):
        if message_id:
            core().store.set_feedback(int(message_id), int(rating), correction)
        return True

    # ---- data sources -----------------------------------------------------------------
    def sources(self):
        c = core()
        dbs = {f"db://{d['name']}": d for d in c.databases.status()}
        out = []
        for s in c.store.sources():
            if s["path"] in dbs:
                s = dict(s, db=dbs[s["path"]])
            out.append(s)
        return out

    def files(self, source_id):
        return core().store.files(int(source_id))

    def _add(self, paths) -> dict:
        added, errors = 0, []
        for p in paths or []:
            try:
                core().indexer.add_source(str(p))
                added += 1
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        return {"added": added, "error": "; ".join(errors) if errors else None}

    def add_folder(self):
        import webview

        win = self._pump.window
        picked = win.create_file_dialog(webview.FileDialog.FOLDER) if win else None
        return self._add(picked) if picked else {"added": 0}

    def add_files(self):
        import webview

        win = self._pump.window
        patterns = ";".join(f"*{e}" for e in sorted(DOC_EXTS | TABLE_EXTS))
        picked = win.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                        file_types=(f"Files Manthan can read ({patterns})", "All files (*.*)")) if win else None
        return self._add(picked) if picked else {"added": 0}

    def add_paths(self, paths):
        return self._add(paths)

    def load_samples(self):
        c = core()
        src = config.package_dir() / "samples"
        dst = c.home / "samples"
        if not dst.exists():
            shutil.copytree(src, dst)
        c.indexer.add_source(str(dst))
        return {"ok": True, "path": str(dst)}

    def remove_source(self, source_id):
        c = core()
        src = c.store.source(int(source_id))
        if src and src["path"].startswith("db://"):
            db = next((d for d in c.store.databases() if f"db://{d['name']}" == src["path"]), None)
            if db:
                c.databases.remove(db["id"])
                return True
        c.indexer.remove_source(int(source_id))
        return True

    # ---- databases ------------------------------------------------------------------------
    def db_kinds(self):
        return {k: {"label": v["label"], "port": v.get("port"), "server": v["server"]} for k, v in KINDS.items()}

    def db_pick_file(self):
        import webview

        win = self._pump.window
        picked = win.create_file_dialog(webview.FileDialog.OPEN, file_types=(
            "Database files (*.sqlite;*.sqlite3;*.db;*.duckdb)", "All files (*.*)")) if win else None
        return picked[0] if picked else None

    def db_inspect(self, kind, params, password=None):
        try:
            return {"tables": DatabaseManager.inspect(str(kind), dict(params or {}), password or None)}
        except DatabaseError as exc:
            return {"error": str(exc)}

    def db_add(self, kind, name, params, password, selections, allow_training=False):
        try:
            result = core().databases.add(str(kind), str(name or ""), dict(params or {}), password or None,
                                          list(selections or []), bool(allow_training))
        except DatabaseError as exc:
            return {"error": str(exc)}
        self._pump.push({"type": "index", "state": core().indexer.snapshot()})
        return result

    def db_tables(self, db_id):
        c = core()
        eng = c.databases.engine(int(db_id))
        if not eng:
            return {"error": "Not connected. Reconnect first."}
        cfg = c.databases.config(int(db_id))
        chosen = {t["table"]: t for t in cfg.tables}
        tables = eng.list_tables()
        for t in tables:
            sel = chosen.get(t["table"])
            t["selected"] = bool(sel)
            for col in t["columns"]:
                if sel and col["name"] in (sel.get("columns") or {}):
                    col["policy"] = sel["columns"][col["name"]]
        return {"tables": tables, "allow_training": cfg.allow_training, "name": cfg.name, "label": cfg.label}

    def db_update(self, db_id, selections, allow_training=False):
        try:
            core().databases.update_tables(int(db_id), list(selections or []), bool(allow_training))
        except DatabaseError as exc:
            return {"error": str(exc)}
        self._pump.push({"type": "index", "state": core().indexer.snapshot()})
        return {"ok": True}

    def db_reconnect(self, db_id, password=None):
        try:
            core().databases.connect(int(db_id), password or None)
            return {"ok": True}
        except DatabaseError as exc:
            return {"error": str(exc)}

    def db_audit(self, limit=200):
        path = core().home / "logs" / "queries.jsonl"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()[-int(limit):]
        return [json.loads(line) for line in reversed(lines) if line.strip()]

    def rescan(self):
        core().indexer.wake()
        return True

    def chunk_text(self, chunk_id):
        rows = core().store.chunks([int(chunk_id)])
        return rows[0]["text"] if rows else ""

    def open_file(self, file_id):
        row = core().store.file(int(file_id))  # only files Manthan has indexed
        if row and Path(row["path"]).exists():
            open_path(Path(row["path"]))
            return True
        return False

    def open_home(self, sub=""):
        sub = str(sub or "")
        if sub not in ("", "training", "samples", "logs"):
            return False
        path = core().home / sub
        path.mkdir(parents=True, exist_ok=True)
        open_path(path)
        return True

    def open_url(self, url):
        url = str(url or "")
        if url.startswith("https://") or url.startswith("http://"):
            webbrowser.open(url)
            return True
        return False

    # ---- insights ---------------------------------------------------------------------
    def insights(self):
        return core().store.insights()

    def dismiss_insight(self, insight_id):
        core().store.dismiss_insight(int(insight_id))
        return True

    def proof(self, insight_id):
        c = core()
        row = c.store.insight(int(insight_id))
        if not row or not row.get("sql"):
            return {"error": "No proof query for this finding."}
        try:
            return c.router.query(row["sql"], max_rows=200, trusted=True, who="proof").as_dict()
        except QueryError as exc:
            return {"error": str(exc), "sql": row["sql"]}

    # ---- memory -------------------------------------------------------------------------
    def memory_add(self, text):
        core().store.add_memory(str(text), "user")
        return core().store.memories()

    def memory_update(self, memory_id, text):
        core().store.update_memory(int(memory_id), str(text))
        return core().store.memories()

    def memory_delete(self, memory_id):
        core().store.delete_memory(int(memory_id))
        return core().store.memories()

    # ---- models & settings ------------------------------------------------------------------
    def models(self):
        c = core()
        catalog = [dict(m, kind="chat") for m in config.CHAT_MODELS] + [dict(m, kind="embed") for m in config.EMBED_MODELS]
        return {"installed": c.ollama.model_names() if c.ollama.is_up() else [], "catalog": catalog,
                "chat_model": c.settings.get("chat_model"), "embed_model": c.settings.get("embed_model"),
                "recommended": config.recommended_chat_model(), "ram_gb": round(config.total_ram_gb(), 1),
                "status": c.status()}

    def set_setting(self, key, value):
        c = core()
        c.settings.set(str(key), value)
        if key == "embed_model":
            c.indexer.wake()
        if key == "ollama_url":
            c.ollama.url = c.settings.ollama_url
        return c.settings.all()

    def install_ollama(self):
        """Started only by the user's click on "Install Ollama"."""
        threading.Thread(target=self._install_ollama, daemon=True).start()
        return True

    def _install_ollama(self):
        from manthan.ollama import install_ollama

        say = lambda text: self._pump.push({"type": "toast", "text": text})  # noqa: E731
        try:
            ok, how = install_ollama(say)
        except Exception as exc:
            ok, how = False, str(exc)
        if ok:
            say(f"Ollama {how}. Starting it…")
            started, state = core().service.ensure_running()
            say("Ollama is running. Next: download a model in Settings › Model." if started else f"Ollama: {state}")
        else:
            say(f"Ollama was not installed: {how}")
        self._pump.push({"type": "offline", "reason": "status"})

    def start_ollama(self):
        ok, state = core().service.ensure_running()
        if ok:
            core().indexer.wake()
        return {"ok": ok, "state": state}

    def pull(self, model):
        model = str(model)
        threading.Thread(target=self._pull, args=(model,), daemon=True).start()
        return True

    def _pull(self, model: str) -> None:
        c = core()
        last = [0.0]

        def progress(item):
            now = time.time()
            if now - last[0] > 0.25 or item.get("status") == "success":
                last[0] = now
                self._pump.push(dict(item, type="pull", model=model))
        try:
            c.ollama.pull(model, on_progress=progress)
            self._pump.push({"type": "pull", "model": model, "status": "success"})
            c.indexer.wake()
        except Exception as exc:
            self._pump.push({"type": "pull", "model": model, "status": "error", "error": str(exc)})

    # ---- Pariksha & training -----------------------------------------------------------------
    def exam_run(self, n=10):
        threading.Thread(target=self._exam, args=(int(n),), daemon=True).start()
        return True

    def _exam(self, n: int) -> None:
        c = core()
        try:
            qs = make_questions(c.router.internal(), c.store.tables(), n=n, style=c.settings.number_style)
            if not qs:
                self._pump.push({"type": "exam", "phase": "error", "text": "Add a table (CSV or Excel) first: the exam is written from your tables."})
                return
            summary = run_exam(c.brain, qs, emit=self._pump.push)
            c.store.set_meta("last_exam", summary)
        except Exception as exc:
            self._pump.push({"type": "exam", "phase": "error", "text": f"Exam failed: {exc}"})

    def train_export(self):
        from manthan.training import export_dataset

        c = core()
        return export_dataset(c.store, c.router.internal(), c.settings, c.home / "training",
                              blocked=c.databases.blocked_views())

    def train_import(self):
        import webview

        from manthan.training import import_gguf

        c = core()
        win = self._pump.window
        picked = win.create_file_dialog(webview.FileDialog.OPEN, file_types=("GGUF model (*.gguf)",)) if win else None
        if not picked:
            return {"cancelled": True}
        old = c.settings.get("chat_model")
        name = "manthan-tuned:" + time.strftime("%Y%m%d-%H%M")
        try:
            import_gguf(Path(picked[0]), name, old, c.ollama)
            qs = make_questions(c.router.internal(), c.store.tables(), n=10, seed=99, style=c.settings.number_style)
            old_score = run_exam(c.brain, qs)["score"]
            c.settings.set("chat_model", name)
            try:
                new_score = run_exam(c.brain, qs)["score"]
            finally:
                c.settings.set("chat_model", old)
            return {"name": name, "new_score": new_score, "old_score": old_score, "total": len(qs), "old_model": old}
        except Exception as exc:
            return {"error": str(exc)}


def _already_running(lock: Path) -> bool:
    try:
        pid = int(lock.read_text().strip())
    except (OSError, ValueError):
        return False
    if pid == os.getpid():
        return False
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run(debug: bool = False, core_factory=None, smoke: bool = False) -> int:
    """Open the window. `core_factory(home, emit)` lets developer tools swap parts (e.g. a test model)."""
    if sys.platform.startswith("linux"):
        # Ubuntu 24.04+ blocks the user namespaces Chromium's sandbox needs, so Qt WebEngine would not start.
        # The window only ever shows Manthan's own local page (remote content is blocked by its CSP).
        try:
            if Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip() == "1":
                os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
        except OSError:
            pass
    import webview
    from webview.dom import DOMEventHandler

    home = config.home()
    lock = home / "app.lock"
    if _already_running(lock):
        webview.create_window("Manthan", html="<body style='font:15px sans-serif;padding:30px'>Manthan is already "
                              "open in another window.</body>", width=420, height=160)
        webview.start()
        return 1
    lock.write_text(str(os.getpid()))

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Manthan.App")
        except Exception:
            pass

    pump = EventPump()
    c = core_factory(home, pump.push) if core_factory else Core(home, emit=pump.push)
    _STATE["core"] = c
    api = Api(pump)
    theme = c.settings.get("theme")
    bg = "#1b1e26" if theme == "dark" else "#fffdf8"
    window = webview.create_window("Manthan", html=build_html("dark" if theme == "dark" else "light"), js_api=api,
                                   width=1320, height=860, min_size=(900, 600), background_color=bg, text_select=True)
    pump.window = window

    def on_drop(event):
        files = (event.get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        result = api.add_paths(paths) if paths else {"added": 0, "error": "Drop files from your computer (not from a browser)."}
        pump.push(dict(result, type="dropped"))

    def startup():
        window.events.loaded.wait(30)
        try:
            window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
            window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True)
        except Exception:
            pass
        try:
            c.databases.connect_all()   # reconnect saved databases (passwords come from the OS keychain)
        except Exception:
            pass
        try:
            if c.settings.get("start_ollama"):
                c.service.ensure_running()
            if c.closed:
                return
            c.indexer.start()
            if c.status()["chat_ready"]:
                c.ollama.warm(c.settings.get("chat_model"))
        except Exception:
            pass  # the window may already be closing; nothing here is essential

    def on_closed():
        try:
            c.close()
        finally:
            try:
                lock.unlink()
            except OSError:
                pass

    window.events.closed += on_closed
    result = {"ok": False, "detail": "window never loaded"}

    def smoke_test():
        """Open, check that the UI booted and can call Python, then close (used by CI on every OS)."""
        if not window.events.loaded.wait(60):
            window.destroy()
            return
        for _ in range(60):
            time.sleep(0.5)
            try:
                state = window.evaluate_js("JSON.stringify({brand: !!document.querySelector('.brand .word'), "
                                           "composer: !!document.querySelector('#composer-input'), "
                                           "checks: document.querySelectorAll('.check').length})")
            except Exception as exc:  # pragma: no cover - platform specific
                state = json.dumps({"error": str(exc)})
            data = json.loads(state) if isinstance(state, str) else (state or {})
            if data.get("brand") and data.get("composer") and data.get("checks", 0) >= 3:
                result.update(ok=True, detail=data)
                break
            result["detail"] = data
        if result["ok"]:  # layout: in a short window the chat must scroll inside, not spill past the bottom
            try:
                window.resize(1100, 560)
                time.sleep(1.5)
                layout = json.loads(window.evaluate_js(
                    "JSON.stringify({inner: window.innerHeight, main: document.querySelector('#main').getBoundingClientRect().height,"
                    " overflowY: getComputedStyle(document.querySelector('#scroller')).overflowY})"))
                fits = layout["main"] <= layout["inner"] + 2 and layout["overflowY"] in ("auto", "scroll")
                result["layout"] = layout
                if not fits:
                    result.update(ok=False, detail=f"the chat area does not scroll: {layout}")
            except Exception as exc:  # pragma: no cover - platform specific
                result["layout"] = f"not checked: {exc}"
        window.destroy()

    icon = config.package_dir() / "assets" / ("manthan.ico" if sys.platform == "win32" else "manthan.png")
    if smoke:
        threading.Thread(target=smoke_test, daemon=True).start()
    webview.start(startup, debug=debug, icon=str(icon) if icon.exists() else None, private_mode=True)
    if smoke:
        print(json.dumps({"smoke_window": result}), flush=True)
        return 0 if result["ok"] else 1
    return 0
