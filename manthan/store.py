"""SQLite storage: sources, files, text chunks (+ full-text index), vectors, chats,
messages, memory, feedback, insights and table metadata."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import numpy as np

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, added_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  path TEXT UNIQUE NOT NULL, name TEXT NOT NULL, ext TEXT, size INTEGER, mtime REAL, sha1 TEXT,
  kind TEXT, status TEXT, error TEXT, n_chunks INTEGER DEFAULT 0, indexed_at REAL);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  ord INTEGER, header TEXT, text TEXT NOT NULL, locator TEXT);
CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id);
CREATE TABLE IF NOT EXISTS vectors(
  chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
  model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS tables_meta(
  name TEXT PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  sheet TEXT, n_rows INTEGER, n_cols INTEGER, columns_json TEXT, fixes_json TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS insights(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, code TEXT, table_name TEXT,
  file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  severity REAL, title TEXT, detail TEXT, sql TEXT, created_at REAL, dismissed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS chats(
  id INTEGER PRIMARY KEY, title TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT, meta_json TEXT, created_at REAL);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat_id);
CREATE TABLE IF NOT EXISTS memory(
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, source TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS databases(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, params_json TEXT NOT NULL,
  tables_json TEXT NOT NULL, allow_training INTEGER DEFAULT 0, last_error TEXT, added_at REAL);
CREATE TABLE IF NOT EXISTS feedback(
  message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
  rating INTEGER NOT NULL, correction TEXT, created_at REAL);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  header, text, content='chunks', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, header, text) VALUES (new.id, new.header, new.text); END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, header, text) VALUES('delete', old.id, old.header, old.text); END;
"""

STOPWORDS = set("""
a an and are as at be but by can could did do does for from had has have how i if in into is it its
me my of on or our so than that the their them then there these they this to was we were what when
where which who whom why will with you your please tell show give about any all also just much many
hai hain ka ki ke ko se me mein kya kaise kitna kitne kitni aur ya bhi tha thi the
""".split())

WORD_RE = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)


def query_terms(text: str, limit: int = 24) -> list[str]:
    seen: list[str] = []
    for word in WORD_RE.findall(text.lower()):
        if len(word) < 2 or word in STOPWORDS or word in seen:
            continue
        seen.append(word)
    return seen[:limit]


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        try:
            self.db.executescript(FTS_SCHEMA)
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False  # SQLite built without FTS5: fall back to LIKE search
        self.db.commit()
        self._vec_cache: dict[str, tuple[int, np.ndarray, np.ndarray]] = {}
        self._vec_version = 0

    # ---- helpers ---------------------------------------------------------
    def _all(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> dict | None:
        with self._lock:
            row = self.db.execute(sql, args).fetchone()
            return dict(row) if row else None

    def _exec(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.lastrowid

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # ---- meta ------------------------------------------------------------
    def get_meta(self, key: str, default=None):
        row = self._one("SELECT value FROM meta WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set_meta(self, key: str, value) -> None:
        self._exec("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value)))

    # ---- sources & files -------------------------------------------------
    def add_source(self, path: str, kind: str) -> int:
        existing = self._one("SELECT id FROM sources WHERE path=?", (path,))
        if existing:
            return existing["id"]
        return self._exec("INSERT INTO sources(path,kind,added_at) VALUES(?,?,?)", (path, kind, time.time()))

    def sources(self) -> list[dict]:
        return self._all("""
            SELECT s.*, COUNT(f.id) AS n_files,
                   SUM(CASE WHEN f.status='error' THEN 1 ELSE 0 END) AS n_errors,
                   SUM(CASE WHEN f.kind='table' THEN 1 ELSE 0 END) AS n_tables,
                   COALESCE(SUM(f.n_chunks),0) AS n_chunks
            FROM sources s LEFT JOIN files f ON f.source_id=s.id
            GROUP BY s.id ORDER BY s.added_at""")

    def source(self, source_id: int) -> dict | None:
        return self._one("SELECT * FROM sources WHERE id=?", (source_id,))

    def remove_source(self, source_id: int) -> list[str]:
        """Delete a source and everything indexed from it. Returns DuckDB table names to drop."""
        names = [r["name"] for r in self._all(
            "SELECT t.name FROM tables_meta t JOIN files f ON f.id=t.file_id WHERE f.source_id=?", (source_id,))]
        with self._lock:
            self.db.execute("DELETE FROM sources WHERE id=?", (source_id,))
            self.db.commit()
        self._bump_vectors()
        return names

    def files(self, source_id: int | None = None) -> list[dict]:
        if source_id is None:
            return self._all("SELECT * FROM files ORDER BY path")
        return self._all("SELECT * FROM files WHERE source_id=? ORDER BY path", (source_id,))

    def file(self, file_id: int) -> dict | None:
        return self._one("SELECT * FROM files WHERE id=?", (file_id,))

    def file_by_path(self, path: str) -> dict | None:
        return self._one("SELECT * FROM files WHERE path=?", (path,))

    def upsert_file(self, source_id: int, path: str, name: str, ext: str, size: int, mtime: float,
                    sha1: str, kind: str) -> int:
        row = self.file_by_path(path)
        if row:
            self._exec("UPDATE files SET source_id=?,name=?,ext=?,size=?,mtime=?,sha1=?,kind=?,status='pending',"
                       "error=NULL WHERE id=?", (source_id, name, ext, size, mtime, sha1, kind, row["id"]))
            return row["id"]
        return self._exec("INSERT INTO files(source_id,path,name,ext,size,mtime,sha1,kind,status) "
                          "VALUES(?,?,?,?,?,?,?,?,'pending')", (source_id, path, name, ext, size, mtime, sha1, kind))

    def set_file_status(self, file_id: int, status: str, error: str | None = None, n_chunks: int | None = None):
        if n_chunks is None:
            self._exec("UPDATE files SET status=?, error=?, indexed_at=? WHERE id=?",
                       (status, error, time.time(), file_id))
        else:
            self._exec("UPDATE files SET status=?, error=?, n_chunks=?, indexed_at=? WHERE id=?",
                       (status, error, n_chunks, time.time(), file_id))

    def clear_file_content(self, file_id: int) -> list[str]:
        """Remove chunks, vectors, tables and insights of one file (before re-indexing or deleting)."""
        names = [r["name"] for r in self._all("SELECT name FROM tables_meta WHERE file_id=?", (file_id,))]
        with self._lock:
            self.db.execute("DELETE FROM chunks WHERE file_id=?", (file_id,))
            self.db.execute("DELETE FROM tables_meta WHERE file_id=?", (file_id,))
            self.db.execute("DELETE FROM insights WHERE file_id=?", (file_id,))
            self.db.commit()
        self._bump_vectors()
        return names

    def delete_file(self, file_id: int) -> list[str]:
        names = self.clear_file_content(file_id)
        self._exec("DELETE FROM files WHERE id=?", (file_id,))
        return names

    # ---- chunks ----------------------------------------------------------
    def add_chunks(self, file_id: int, chunks: list[tuple[str, str, str]]) -> int:
        """chunks: list of (header, text, locator)."""
        with self._lock:
            self.db.executemany(
                "INSERT INTO chunks(file_id,ord,header,text,locator) VALUES(?,?,?,?,?)",
                [(file_id, i, h, t, loc) for i, (h, t, loc) in enumerate(chunks)])
            self.db.commit()
        return len(chunks)

    def chunks(self, ids: list[int]) -> list[dict]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = self._all(f"""SELECT c.id, c.header, c.text, c.locator, c.file_id, f.path, f.name, f.kind
                             FROM chunks c JOIN files f ON f.id=c.file_id WHERE c.id IN ({marks})""", tuple(ids))
        order = {cid: i for i, cid in enumerate(ids)}
        return sorted(rows, key=lambda r: order[r["id"]])

    def count_chunks(self) -> int:
        return (self._one("SELECT COUNT(*) AS n FROM chunks") or {"n": 0})["n"]

    def keyword_search(self, query: str, limit: int = 30) -> list[int]:
        terms = query_terms(query)
        if not terms:
            return []
        if self.fts:
            match = " OR ".join(f'"{t}"' for t in terms)
            try:
                rows = self._all("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? "
                                 "ORDER BY bm25(chunks_fts, 2.0, 1.0) LIMIT ?", (match, limit))
                return [r["rowid"] for r in rows]
            except sqlite3.OperationalError:
                pass
        # Fallback: count matching terms with LIKE (slower, fine for small indexes).
        score = " + ".join("(CASE WHEN lower(header||' '||text) LIKE ? THEN 1 ELSE 0 END)" for _ in terms)
        rows = self._all(f"SELECT id, ({score}) AS s FROM chunks WHERE s > 0 ORDER BY s DESC LIMIT ?",
                         tuple(f"%{t}%" for t in terms) + (limit,))
        return [r["id"] for r in rows]

    # ---- vectors ---------------------------------------------------------
    def chunks_without_vectors(self, model: str, limit: int = 64) -> list[dict]:
        return self._all("""SELECT c.id, c.header, c.text FROM chunks c
                            LEFT JOIN vectors v ON v.chunk_id=c.id AND v.model=?
                            WHERE v.chunk_id IS NULL ORDER BY c.id LIMIT ?""", (model, limit))

    def count_without_vectors(self, model: str) -> int:
        row = self._one("""SELECT COUNT(*) AS n FROM chunks c LEFT JOIN vectors v
                           ON v.chunk_id=c.id AND v.model=? WHERE v.chunk_id IS NULL""", (model,))
        return row["n"] if row else 0

    def save_vectors(self, model: str, items: list[tuple[int, list[float]]]) -> None:
        rows = []
        for chunk_id, vec in items:
            arr = np.asarray(vec, dtype=np.float32)
            rows.append((chunk_id, model, int(arr.shape[0]), arr.tobytes()))
        with self._lock:
            self.db.executemany("INSERT OR REPLACE INTO vectors(chunk_id,model,dim,vec) VALUES(?,?,?,?)", rows)
            self.db.commit()
        self._bump_vectors()

    def _bump_vectors(self) -> None:
        self._vec_version += 1

    def vector_matrix(self, model: str) -> tuple[np.ndarray, np.ndarray]:
        """(chunk_ids, L2-normalised matrix) for one embedding model, cached until the index changes."""
        cached = self._vec_cache.get(model)
        if cached and cached[0] == self._vec_version:
            return cached[1], cached[2]
        version = self._vec_version
        rows = self._all("SELECT chunk_id, dim, vec FROM vectors WHERE model=?", (model,))
        if not rows:
            ids, mat = np.zeros(0, dtype=np.int64), np.zeros((0, 1), dtype=np.float32)
        else:
            dim = rows[0]["dim"]
            rows = [r for r in rows if r["dim"] == dim]
            ids = np.array([r["chunk_id"] for r in rows], dtype=np.int64)
            mat = np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            mat = mat / np.maximum(norms, 1e-9)
        self._vec_cache[model] = (version, ids, mat)
        return ids, mat

    # ---- tables metadata ---------------------------------------------------
    def save_table(self, name: str, file_id: int, sheet: str | None, n_rows: int, columns: list[dict],
                   fixes: list[str]) -> None:
        self._exec("INSERT OR REPLACE INTO tables_meta(name,file_id,sheet,n_rows,n_cols,columns_json,fixes_json,"
                   "created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (name, file_id, sheet, n_rows, len(columns), json.dumps(columns), json.dumps(fixes), time.time()))

    def tables(self) -> list[dict]:
        rows = self._all("""SELECT t.*, f.path, f.name AS file_name FROM tables_meta t
                            JOIN files f ON f.id=t.file_id ORDER BY t.name""")
        for r in rows:
            r["columns"] = json.loads(r.pop("columns_json") or "[]")
            r["fixes"] = json.loads(r.pop("fixes_json") or "[]")
        return rows

    def table_names(self) -> list[str]:
        return [r["name"] for r in self._all("SELECT name FROM tables_meta")]

    # ---- insights (Ratna & Vish) ------------------------------------------
    def replace_insights(self, file_id: int, table_name: str, items: list[dict]) -> None:
        now = time.time()
        with self._lock:
            self.db.execute("DELETE FROM insights WHERE table_name=?", (table_name,))
            self.db.executemany(
                "INSERT INTO insights(kind,code,table_name,file_id,severity,title,detail,sql,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                [(i["kind"], i.get("code"), table_name, file_id, i.get("severity", 0.5), i["title"],
                  i.get("detail", ""), i.get("sql", ""), now) for i in items])
            self.db.commit()

    def insights(self, kind: str | None = None, include_dismissed: bool = False) -> list[dict]:
        where, args = [], []
        if kind:
            where.append("i.kind=?")
            args.append(kind)
        if not include_dismissed:
            where.append("i.dismissed=0")
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        return self._all(f"""SELECT i.*, f.name AS file_name FROM insights i LEFT JOIN files f ON f.id=i.file_id
                             {clause} ORDER BY i.severity DESC, i.id""", tuple(args))

    def insight(self, insight_id: int) -> dict | None:
        return self._one("SELECT * FROM insights WHERE id=?", (insight_id,))

    def dismiss_insight(self, insight_id: int) -> None:
        self._exec("UPDATE insights SET dismissed=1 WHERE id=?", (insight_id,))

    # ---- chats & messages --------------------------------------------------
    def new_chat(self, title: str = "New chat") -> int:
        now = time.time()
        return self._exec("INSERT INTO chats(title,created_at,updated_at) VALUES(?,?,?)", (title, now, now))

    def chats(self, limit: int = 200) -> list[dict]:
        return self._all("SELECT * FROM chats ORDER BY updated_at DESC LIMIT ?", (limit,))

    def chat(self, chat_id: int) -> dict | None:
        return self._one("SELECT * FROM chats WHERE id=?", (chat_id,))

    def rename_chat(self, chat_id: int, title: str) -> None:
        self._exec("UPDATE chats SET title=? WHERE id=?", (title[:120], chat_id))

    def touch_chat(self, chat_id: int) -> None:
        self._exec("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat_id))

    def delete_chat(self, chat_id: int) -> None:
        self._exec("DELETE FROM chats WHERE id=?", (chat_id,))

    def delete_all_chats(self) -> None:
        self._exec("DELETE FROM chats")

    def add_message(self, chat_id: int, role: str, content: str, meta: dict | None = None) -> int:
        mid = self._exec("INSERT INTO messages(chat_id,role,content,meta_json,created_at) VALUES(?,?,?,?,?)",
                         (chat_id, role, content, json.dumps(meta or {}), time.time()))
        self.touch_chat(chat_id)
        return mid

    def update_message(self, message_id: int, content: str, meta: dict) -> None:
        self._exec("UPDATE messages SET content=?, meta_json=? WHERE id=?", (content, json.dumps(meta), message_id))

    def messages(self, chat_id: int) -> list[dict]:
        rows = self._all("""SELECT m.*, fb.rating, fb.correction FROM messages m
                            LEFT JOIN feedback fb ON fb.message_id=m.id WHERE m.chat_id=? ORDER BY m.id""",
                         (chat_id,))
        for r in rows:
            r["meta"] = json.loads(r.pop("meta_json") or "{}")
        return rows

    def message(self, message_id: int) -> dict | None:
        row = self._one("SELECT * FROM messages WHERE id=?", (message_id,))
        if row:
            row["meta"] = json.loads(row.pop("meta_json") or "{}")
        return row

    # ---- memory ------------------------------------------------------------
    def add_memory(self, text: str, source: str = "user") -> int | None:
        text = " ".join(text.split()).strip()
        if not text:
            return None
        for row in self.memories():
            if row["text"].lower() == text.lower():
                return row["id"]
        return self._exec("INSERT INTO memory(text,source,created_at) VALUES(?,?,?)", (text[:500], source, time.time()))

    def memories(self) -> list[dict]:
        return self._all("SELECT * FROM memory ORDER BY id")

    def update_memory(self, memory_id: int, text: str) -> None:
        self._exec("UPDATE memory SET text=? WHERE id=?", (" ".join(text.split())[:500], memory_id))

    def delete_memory(self, memory_id: int) -> None:
        self._exec("DELETE FROM memory WHERE id=?", (memory_id,))

    # ---- feedback ----------------------------------------------------------
    def set_feedback(self, message_id: int, rating: int, correction: str | None = None) -> None:
        self._exec("INSERT INTO feedback(message_id,rating,correction,created_at) VALUES(?,?,?,?) "
                   "ON CONFLICT(message_id) DO UPDATE SET rating=excluded.rating, correction=excluded.correction, "
                   "created_at=excluded.created_at", (message_id, int(rating), correction, time.time()))

    def feedback_pairs(self) -> list[dict]:
        """Rated answers with the question that produced them."""
        rows = self._all("""
            SELECT fb.rating, fb.correction, a.id AS answer_id, a.content AS answer, a.meta_json,
                   (SELECT q.content FROM messages q WHERE q.chat_id=a.chat_id AND q.id<a.id AND q.role='user'
                    ORDER BY q.id DESC LIMIT 1) AS question
            FROM feedback fb JOIN messages a ON a.id=fb.message_id ORDER BY fb.created_at""")
        for r in rows:
            r["meta"] = json.loads(r.pop("meta_json") or "{}")
        return [r for r in rows if r["question"]]

    # ---- connected databases (passwords are never stored here) --------------------------
    def add_database(self, name: str, kind: str, params: dict, tables: list[dict], allow_training: bool) -> int:
        clean = {k: v for k, v in params.items() if k.lower() != "password"}
        return self._exec("INSERT INTO databases(name,kind,params_json,tables_json,allow_training,added_at) "
                          "VALUES(?,?,?,?,?,?)", (name, kind, json.dumps(clean), json.dumps(tables),
                                                  int(bool(allow_training)), time.time()))

    def databases(self) -> list[dict]:
        rows = self._all("SELECT * FROM databases ORDER BY id")
        for r in rows:
            r["params"] = json.loads(r.pop("params_json") or "{}")
            r["tables"] = json.loads(r.pop("tables_json") or "[]")
        return rows

    def database(self, db_id: int) -> dict | None:
        return next((d for d in self.databases() if d["id"] == db_id), None)

    def update_database(self, db_id: int, tables: list[dict], allow_training: bool) -> None:
        self._exec("UPDATE databases SET tables_json=?, allow_training=? WHERE id=?",
                   (json.dumps(tables), int(bool(allow_training)), db_id))

    def set_database_error(self, db_id: int, error: str | None) -> None:
        self._exec("UPDATE databases SET last_error=? WHERE id=?", (error, db_id))

    def delete_database(self, db_id: int) -> None:
        self._exec("DELETE FROM databases WHERE id=?", (db_id,))

    # ---- summary -------------------------------------------------------------
    def counts(self) -> dict:
        row = self._one("""SELECT (SELECT COUNT(*) FROM sources) AS sources, (SELECT COUNT(*) FROM files) AS files,
                           (SELECT COUNT(*) FROM files WHERE kind='table') AS table_files,
                           (SELECT COUNT(*) FROM tables_meta) AS tables, (SELECT COUNT(*) FROM chunks) AS chunks,
                           (SELECT COUNT(*) FROM chats) AS chats, (SELECT COUNT(*) FROM memory) AS memories,
                           (SELECT COUNT(*) FROM insights WHERE kind='ratna' AND dismissed=0) AS ratna,
                           (SELECT COUNT(*) FROM insights WHERE kind='vish' AND dismissed=0) AS vish,
                           (SELECT COUNT(*) FROM feedback) AS feedback""")
        return row or {}
