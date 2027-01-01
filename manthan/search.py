"""Hybrid search over your documents: keyword (SQLite FTS5 / BM25) + meaning (embeddings),
fused with reciprocal-rank fusion. Works with keywords alone when no embedding model is ready."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from manthan.indexer import embed_text
from manthan.ollama import Ollama, OllamaError
from manthan.store import Store


@dataclass
class Hit:
    chunk_id: int
    file_id: int
    file: str
    path: str
    locator: str
    header: str
    text: str
    score: float
    kind: str

    def as_dict(self, snippet_chars: int = 320) -> dict:
        return {"chunk_id": self.chunk_id, "file_id": self.file_id, "file": self.file, "path": self.path,
                "locator": self.locator, "header": self.header, "snippet": self.text[:snippet_chars],
                "score": round(self.score, 4), "kind": self.kind}


class Searcher:
    def __init__(self, store: Store, ollama: Ollama, settings):
        self.store = store
        self.ollama = ollama
        self.settings = settings
        self.last_mode = "keyword"

    def _vector_ids(self, query: str, limit: int) -> list[int]:
        model = self.settings.get("embed_model")
        ids, mat = self.store.vector_matrix(model)
        if len(ids) == 0:
            return []
        try:
            qv = np.asarray(self.ollama.embed(model, [embed_text(model, "", query, query=True)])[0], dtype=np.float32)
        except OllamaError:
            return []
        if qv.shape[0] != mat.shape[1]:
            return []
        qv /= max(float(np.linalg.norm(qv)), 1e-9)
        scores = mat @ qv
        top = np.argsort(-scores)[:limit]
        return [int(ids[i]) for i in top if scores[i] > 0.2]

    def search(self, query: str, k: int | None = None, per_file: int = 2, kinds: tuple[str, ...] | None = None) -> list[Hit]:
        k = k or int(self.settings.get("top_k"))
        keyword = self.store.keyword_search(query, limit=40)
        vector = self._vector_ids(query, limit=40)
        self.last_mode = "hybrid" if vector else "keyword"
        fused: dict[int, float] = {}
        for ranked, weight in ((keyword, 1.0), (vector, 1.0)):
            for rank, cid in enumerate(ranked):
                fused[cid] = fused.get(cid, 0.0) + weight / (60 + rank)
        order = sorted(fused, key=lambda c: -fused[c])
        rows = self.store.chunks(order[: max(k * 6, 24)])
        hits: list[Hit] = []
        per: dict[int, int] = {}
        for r in rows:
            if kinds and r["kind"] not in kinds:
                continue
            if per.get(r["file_id"], 0) >= per_file:
                continue
            per[r["file_id"]] = per.get(r["file_id"], 0) + 1
            hits.append(Hit(r["id"], r["file_id"], r["name"], r["path"], r["locator"] or "", r["header"] or "",
                            r["text"], fused[r["id"]], r["kind"] or "doc"))
            if len(hits) >= k:
                break
        return hits
