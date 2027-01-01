"""Watches the sources you add, reads new or changed files and keeps the indexes current.

Only reads files. Never writes into your folders."""

from __future__ import annotations

import hashlib
import os
import threading
import time
import traceback
from pathlib import Path
from typing import Callable

from manthan.insights import churn_table
from manthan.ollama import Ollama, OllamaError
from manthan.readers import SKIP_DIRS, chunk_blocks, kind_of, read_document
from manthan.store import Store
from manthan.tables import TableStore, schema_text

MAX_FILES_PER_SOURCE = 20000


def file_sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def embed_text(model: str, header: str, text: str, query: bool = False) -> str:
    body = f"{header}\n{text}" if header else text
    if "nomic" in model:
        return ("search_query: " if query else "search_document: ") + body
    return body


class Indexer:
    def __init__(self, store: Store, tables: TableStore, ollama: Ollama, settings, emit: Callable[[dict], None] | None = None):
        self.store = store
        self.tables = tables
        self.ollama = ollama
        self.settings = settings
        self.emit = emit or (lambda e: None)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = {"busy": False, "phase": "idle", "done": 0, "total": 0, "current": "", "embed_pending": 0,
                      "last_scan": 0.0, "embed_error": ""}

    # ---- sources -------------------------------------------------------------
    def add_source(self, path: str) -> dict:
        p = Path(path).expanduser()
        try:
            p = p.resolve()
        except OSError:
            pass
        if not p.exists():
            raise FileNotFoundError(f"{p} does not exist")
        if p.is_file() and kind_of(p) is None:
            raise ValueError(f"Manthan cannot read {p.suffix or 'this kind of'} files yet")
        if p.is_dir() and (p == Path(p.anchor) or p == Path.home().resolve()):
            raise ValueError("Pick a specific folder, not a whole drive or your entire home folder.")
        sid = self.store.add_source(str(p), "folder" if p.is_dir() else "file")
        self.wake()
        return {"id": sid, "path": str(p)}

    def remove_source(self, source_id: int) -> None:
        with self._lock:
            names = self.store.remove_source(source_id)
            self.tables.drop(names)
        self.emit({"type": "index", "state": self.snapshot()})

    # ---- scanning ------------------------------------------------------------
    def _walk(self, root: Path) -> list[Path]:
        if root.is_file():
            return [root] if kind_of(root) else []
        found: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            for fn in filenames:
                if fn.startswith("~$") or fn.startswith("."):
                    continue  # Office lock files, hidden files
                p = Path(dirpath) / fn
                if kind_of(p):
                    found.append(p)
                    if len(found) >= MAX_FILES_PER_SOURCE:
                        return found
        return found

    def scan(self) -> dict:
        """Index new/changed files, forget deleted ones. Returns counts."""
        with self._lock:
            summary = {"new": 0, "changed": 0, "removed": 0, "errors": 0, "unchanged": 0}
            max_bytes = int(self.settings.get("max_file_mb")) * 1024 * 1024
            todo: list[tuple[dict, Path, os.stat_result]] = []
            for src in self.store.sources():
                root = Path(src["path"])
                if not root.exists():
                    continue
                seen = set()
                for p in self._walk(root):
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    seen.add(str(p))
                    if st.st_size > max_bytes:
                        continue
                    row = self.store.file_by_path(str(p))
                    if row and row["size"] == st.st_size and abs((row["mtime"] or 0) - st.st_mtime) < 1e-3 \
                            and row["status"] in ("ok", "error"):
                        summary["unchanged"] += 1
                        continue
                    todo.append((src, p, st))
                for row in self.store.files(src["id"]):
                    if row["path"] not in seen:
                        self.tables.drop(self.store.delete_file(row["id"]))
                        summary["removed"] += 1
            self.state.update(busy=bool(todo), phase="reading", done=0, total=len(todo))
            self._emit_state()
            for i, (src, p, st) in enumerate(todo):
                if self._stop.is_set():
                    break
                self.state.update(done=i, current=p.name)
                self._emit_state()
                existed = self.store.file_by_path(str(p)) is not None
                ok = self.index_file(src["id"], p, st)
                if not ok:
                    summary["errors"] += 1
                elif existed:
                    summary["changed"] += 1
                else:
                    summary["new"] += 1
            self.state.update(busy=False, phase="idle", done=len(todo), current="", last_scan=time.time())
            self._emit_state()
            return summary

    def index_file(self, source_id: int, p: Path, st: os.stat_result | None = None) -> bool:
        st = st or p.stat()
        kind = kind_of(p)
        try:
            sha = file_sha1(p)
        except OSError as exc:
            return self._fail(source_id, p, st, kind, f"cannot open: {exc}")
        row = self.store.file_by_path(str(p))
        if row and row["sha1"] == sha and row["status"] == "ok":
            # Only the timestamp changed (copied / touched): nothing to redo.
            self.store.upsert_file(source_id, str(p), p.name, p.suffix.lower(), st.st_size, st.st_mtime, sha, kind)
            self.store.set_file_status(row["id"], "ok", None)
            return True
        file_id = self.store.upsert_file(source_id, str(p), p.name, p.suffix.lower(), st.st_size, st.st_mtime, sha, kind)
        self.tables.drop(self.store.clear_file_content(file_id))
        try:
            if kind == "table":
                n = self._index_table(file_id, p)
            else:
                blocks = read_document(p)
                chunks = chunk_blocks(blocks, p.name)
                n = self.store.add_chunks(file_id, chunks)
            self.store.set_file_status(file_id, "ok", None, n)
            return True
        except Exception as exc:  # a bad file must never stop the scan
            msg = f"{type(exc).__name__}: {exc}"
            self.store.set_file_status(file_id, "error", msg[:400], 0)
            if os.environ.get("MANTHAN_DEBUG"):
                traceback.print_exc()
            return False

    def _fail(self, source_id, p, st, kind, msg) -> bool:
        fid = self.store.upsert_file(source_id, str(p), p.name, p.suffix.lower(), st.st_size, st.st_mtime, "", kind)
        self.store.set_file_status(fid, "error", msg, 0)
        return False

    def _index_table(self, file_id: int, p: Path) -> int:
        taken = set(self.store.table_names())
        infos = self.tables.ingest(p, taken)
        if not infos:
            raise ValueError("no rows found")
        style = self.settings.number_style
        chunks = []
        for info in infos:
            cols = [c.as_dict() for c in info.columns]
            self.store.save_table(info.name, file_id, info.sheet, info.n_rows, cols, info.fixes)
            meta = {"name": info.name, "file_name": p.name, "sheet": info.sheet, "n_rows": info.n_rows,
                    "columns": cols, "fixes": info.fixes}
            self.store.replace_insights(file_id, info.name, churn_table(self.tables, meta, style))
            # A "table card" so search can find the table by meaning.
            card = schema_text([meta], style)
            chunks.append((p.name + (f" › {info.sheet}" if info.sheet else ""),
                           f"Table {info.name} with columns: " + ", ".join(c["original"] for c in cols) + "\n" + card,
                           f"table {info.name}"))
        return self.store.add_chunks(file_id, chunks)

    # ---- embeddings ----------------------------------------------------------
    def embed_pending(self, batch: int = 32, max_batches: int = 1000) -> int:
        model = self.settings.get("embed_model")
        done = 0
        names = self.ollama.model_names()
        if not names or not self.ollama.has_model(model, names):
            self.state["embed_pending"] = self.store.count_without_vectors(model)
            return 0
        for _ in range(max_batches):
            if self._stop.is_set():
                break
            rows = self.store.chunks_without_vectors(model, batch)
            if not rows:
                break
            self.state.update(phase="embedding", busy=True,
                              embed_pending=self.store.count_without_vectors(model))
            self._emit_state()
            try:
                vecs = self.ollama.embed(model, [embed_text(model, r["header"], r["text"])[:6000] for r in rows])
            except OllamaError as exc:
                self.state["embed_error"] = str(exc)[:200]
                break
            self.store.save_vectors(model, [(r["id"], v) for r, v in zip(rows, vecs)])
            done += len(rows)
        self.state.update(phase="idle", busy=False, embed_pending=self.store.count_without_vectors(model))
        self._emit_state()
        return done

    # ---- background loop ---------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="manthan-indexer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def join(self, timeout: float = 10) -> None:
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan()
                self.embed_pending()
            except Exception:
                if os.environ.get("MANTHAN_DEBUG"):
                    traceback.print_exc()
            self._wake.wait(timeout=max(5, int(self.settings.get("watch_seconds"))))
            self._wake.clear()

    def snapshot(self) -> dict:
        state = dict(self.state)
        state["counts"] = self.store.counts()
        return state

    def _emit_state(self) -> None:
        self.emit({"type": "index", "state": self.snapshot()})
