"""RAG-over-FTS5: index local documents, retrieve relevant chunks.

No vector database — relevance comes from SQLite FTS5 BM25 ranking.
Documents are split into overlapping chunks so answers can cite the
exact passage that matched.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.memory.rag")

CHUNK_CHARS = 480
CHUNK_OVERLAP = 80
TEXT_EXTENSIONS = {".txt", ".md", ".py", ".js", ".json", ".csv", ".log"}


class RAGIndex:
    """Full-text index over a directory tree of documents."""

    def __init__(self, db_path: Optional[str] = None,
                 config: Optional[Config] = None):
        import sqlite3
        cfg = config or get_config()
        self._sqlite = sqlite3
        self.db_path = Path(db_path or cfg.rag_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._fts = False
        try:
            self._conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS rag_fts USING fts5("
                "doc_id, path, title, chunk, ts, "
                "tokenize='unicode61 remove_diacritics 2')")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS rag_docs("
                "doc_id TEXT PRIMARY KEY, path TEXT, indexed_at REAL)")
            self._fts = True
        except sqlite3.OperationalError:
            log.warning("FTS5 unavailable; RAG falls back to LIKE search")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS rag_flat(doc_id TEXT, path TEXT, "
                "title TEXT, chunk TEXT, ts REAL)")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # -- indexing -------------------------------------------------------------
    @staticmethod
    def chunk_text(text: str) -> List[str]:
        """Split text into overlapping chunks preferring paragraph/line
        boundaries so passages stay coherent."""
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        if len(text) <= CHUNK_CHARS:
            return [text] if text else []
        chunks: List[str] = []
        cursor = 0
        while cursor < len(text):
            end = min(cursor + CHUNK_CHARS, len(text))
            if end < len(text):
                cut = text.rfind("\n", cursor + CHUNK_CHARS - 120, end)
                if cut > cursor:
                    end = cut
            chunk = text[cursor:end].strip()
            if chunk:
                chunks.append(chunk)
            if end >= len(text):
                break
            cursor = max(end - CHUNK_OVERLAP, cursor + 1)
        return chunks

    def index_file(self, path: str) -> int:
        p = Path(path)
        if not p.is_file():
            return 0
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return 0
        doc_id = uuid.uuid4().hex
        chunks = self.chunk_text(text)
        now = time.time()
        for chunk in chunks:
            if self._fts:
                self._conn.execute(
                    "INSERT INTO rag_fts(doc_id, path, title, chunk, ts) "
                    "VALUES (?,?,?,?,?)",
                    (doc_id, str(p), p.name, chunk, now))
            else:
                self._conn.execute(
                    "INSERT INTO rag_flat VALUES (?,?,?,?,?)",
                    (doc_id, str(p), p.name, chunk, now))
        self._conn.execute(
            "INSERT OR REPLACE INTO rag_docs(doc_id, path, indexed_at) "
            "VALUES (?,?,?)", (doc_id, str(p), now))
        self._conn.commit()
        return len(chunks)


    def index_directory(self, root: str,
                       extensions: Optional[List[str]] = None) -> int:
        exts = set(extensions) if extensions else TEXT_EXTENSIONS
        base = Path(root)
        total = 0
        if not base.is_dir():
            return 0
        for file_path in sorted(base.rglob("*")):
            if file_path.suffix.lower() in exts and file_path.is_file():
                total += self.index_file(str(file_path))
        return total

    # -- retrieval ---------------------------------------------------------------
    def search(self, query: str, k: int = 5) -> List[Dict[str, Any]]:
        """Top-k chunks ranked by BM25 (or LIKE fallback)."""
        tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
        if not tokens:
            return []
        fts_query = " ".join(f'"{t}"' for t in tokens[:8])
        if self._fts:
            rows = self._conn.execute(
                "SELECT doc_id, path, title, chunk, ts, "
                "rank FROM rag_fts WHERE rag_fts MATCH ? "
                "ORDER BY rank LIMIT ?",
                (fts_query, k)).fetchall()
        else:
            like = f"%{query[:64]}%"
            rows = self._conn.execute(
                "SELECT doc_id, path, title, chunk, ts, 0.0 FROM rag_flat "
                "WHERE chunk LIKE ? LIMIT ?", (like, k)).fetchall()
        return [{
            "doc_id": r[0], "path": r[1], "title": r[2],
            "chunk": r[3], "ts": r[4], "score": abs(r[5] or 0.0),
        } for r in rows]

    def context_block(self, query: str, k: int = 4,
                      max_chars: int = 2400) -> str:
        """Format the top-k hits into a prompt-ready context block."""
        hits = self.search(query, k)
        if not hits:
            return ""
        parts: List[str] = []
        budget = max_chars
        for hit in hits:
            snippet = hit["chunk"][:220].strip()
            if not snippet:
                continue
            parts.append(f"- [{hit['title']}] {snippet}")
            budget -= len(parts[-1])
            if budget <= 0:
                break
        return "\n".join(parts)

    def status(self) -> Dict[str, Any]:
        (docs,) = self._conn.execute(
            "SELECT COUNT(*) FROM rag_docs").fetchone()
        return {"documents": int(docs), "fts5": self._fts,
                "db": str(self.db_path)}
