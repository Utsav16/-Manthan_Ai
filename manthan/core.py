"""Wires the parts together. Used by the desktop window and the command line."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from manthan import __version__, config
from manthan.brain import Brain
from manthan.databases import DatabaseManager, QueryRouter
from manthan.indexer import Indexer
from manthan.ollama import Ollama, OllamaService, find_ollama_binary
from manthan.search import Searcher
from manthan.store import Store
from manthan.tables import TableStore


class Core:
    def __init__(self, home: Path | None = None, emit: Callable[[dict], None] | None = None):
        self.home = home or config.home()
        self.home.mkdir(parents=True, exist_ok=True)
        self._emit = emit
        self.settings = config.Settings(self.home / "settings.json")
        self.store = Store(self.home / "manthan.db")
        self.tables = TableStore(self.home / "tables.duckdb", day_first=config.prefers_day_first())
        self.ollama = Ollama(self.settings.ollama_url)
        self.service = OllamaService(self.ollama, self.home / "logs")
        self.indexer = Indexer(self.store, self.tables, self.ollama, self.settings, self.emit)
        self.databases = DatabaseManager(self.store, self.settings, emit=self.emit)
        self.router = QueryRouter(self.tables, self.databases, self.home / "logs" / "queries.jsonl")
        self.searcher = Searcher(self.store, self.ollama, self.settings)
        self.brain = Brain(self.store, self.router, self.searcher, self.ollama, self.settings)
        self.cancel = threading.Event()
        self.closed = False

    def emit(self, event: dict) -> None:
        if self._emit:
            self._emit(event)

    def set_emitter(self, emit: Callable[[dict], None]) -> None:
        self._emit = emit

    def status(self) -> dict:
        version = self.ollama.version()
        names = self.ollama.model_names() if version else []
        chat = self.settings.get("chat_model")
        embed = self.settings.get("embed_model")
        return {
            "version": __version__,
            "ollama": {"up": bool(version), "version": version, "installed": find_ollama_binary() is not None,
                       "url": self.ollama.url, "models": names, "started_by_us": self.service.started_by_us},
            "chat_model": chat, "chat_ready": bool(version) and self.ollama.has_model(chat, names),
            "embed_model": embed, "embed_ready": bool(version) and self.ollama.has_model(embed, names),
            "index": self.indexer.snapshot(),
            "machine": config.machine_summary(),
            "home": str(self.home),
            "fts": self.store.fts,
            "databases": self.databases.status(),
        }

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.cancel.set()
        self.indexer.stop()
        self.indexer.join(timeout=10)
        self.databases.close()
        self.tables.close()
        self.service.stop()
        self.store.close()
