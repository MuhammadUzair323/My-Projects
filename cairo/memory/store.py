"""SQLite-backed persistent memory: conversations, facts, offline queue.

Design:
  * single file ``<data_dir>/cairo.db``, WAL mode, one connection with
    ``check_same_thread=False`` guarded by a reentrant lock,
  * FTS5 external-content table keeps long-term memories searchable;
    degrades to LIKE search when the FTS5 module is missing,
  * the offline queue is the fail-closed landing pad: turns that could
    not run locally or in the cloud land here and are drained on
    recovery.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.memory")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT DEFAULT '',
    started_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    provider TEXT DEFAULT '',
    level TEXT DEFAULT 'PUBLIC',
    ts REAL NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id)
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, ts);
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    strength REAL DEFAULT 1.0,
    created_at REAL NOT NULL,
    last_recalled REAL DEFAULT 0,
    times_recalled INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS offline_queue (
    id TEXT PRIMARY KEY,
    input TEXT NOT NULL,
    reason TEXT DEFAULT '',
    created_at REAL NOT NULL,
    status TEXT DEFAULT 'pending',
    resolved_at REAL DEFAULT 0
);
"""

_FTS_TABLE = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5("
    "content, content='memories', content_rowid='rowid', tokenize='unicode61')"
)


class MemoryStore:
    """High-level persistence API. All methods are thread-safe."""

    def __init__(self, db_path: Optional[str] = None,
                 config: Optional[Config] = None):
        cfg = config or get_config()
        self.db_path = Path(db_path or cfg.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        self._fts = False
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._probe_fts()
            self._conn.commit()

    def _probe_fts(self) -> None:
        try:
            self._conn.execute(_FTS_TABLE)
            # external-content table needs sync triggers.
            self._conn.execute(
                "CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories "
                "BEGIN INSERT INTO memories_fts(rowid, content) "
                "VALUES (new.rowid, new.content); END")
            self._conn.execute(
                "CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories "
                "BEGIN INSERT INTO memories_fts(memories_fts, rowid, content) "
                "VALUES ('delete', old.rowid, old.content); END")
            self._fts = True
        except sqlite3.OperationalError:
            log.warning("FTS5 unavailable; memory recall falls back to LIKE")
            self._fts = False

    # -- lifecycle ------------------------------------------------------------
    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- conversations ----------------------------------------------------------
    def start_conversation(self, title: str = "") -> str:
        conv_id = uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversations(id, title, started_at, updated_at) "
                "VALUES (?,?,?,?)", (conv_id, title, now, now))
            self._conn.commit()
        return conv_id

    def add_message(self, conversation_id: str, role: str, content: str,
                    provider: str = "", level: str = "PUBLIC") -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages(conversation_id, role, content, provider, "
                "level, ts) VALUES (?,?,?,?,?,?)",
                (conversation_id, role, content, provider, level, now))
            self._conn.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
            self._conn.commit()
            return int(cur.lastrowid)

    def recent_messages(self, conversation_id: str,
                        limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content, provider, level, ts FROM messages "
                "WHERE conversation_id=? ORDER BY ts DESC, id DESC LIMIT ?",
                (conversation_id, limit)).fetchall()
        return [{"role": r[0], "content": r[1], "provider": r[2],
                 "level": r[3], "ts": r[4]} for r in reversed(rows)]

    def context_messages(self, conversation_id: str,
                         limit: int = 10) -> List[Dict[str, str]]:
        """LLM-shaped history (role/content only), oldest first."""
        return [
            {"role": m["role"], "content": m["content"]}
            for m in self.recent_messages(conversation_id, limit)
        ]

    # -- long-term memories -------------------------------------------------
    def remember(self, content: str, kind: str = "fact",
                 strength: float = 1.0) -> str:
        mem_id = uuid.uuid4().hex
        with self._lock:
            self._conn.execute(
                "INSERT INTO memories(id, kind, content, strength, created_at) "
                "VALUES (?,?,?,?,?)",
                (mem_id, kind, content, strength, time.time()))
            self._conn.commit()
        return mem_id

    def recall(self, query: str, limit: int = 5,
               min_strength: float = 0.0) -> List[Dict[str, Any]]:
        """Rank memories by FTS5 relevance (or LIKE fallback) and refresh
        recall counters so frequently-used facts stay strong."""
        with self._lock:
            if self._fts:
                safe_q = _sanitize_fts_query(query)
                if not safe_q:
                    return []
                rows = self._conn.execute(
                    "SELECT m.id, m.kind, m.content, m.strength, "
                    "bm25(memories_fts) AS rank "
                    "FROM memories_fts JOIN memories m ON m.rowid = memories_fts.rowid "
                    "WHERE memories_fts MATCH ? AND m.strength >= ? "
                    "ORDER BY rank LIMIT ?",
                    (safe_q, min_strength, limit)).fetchall()
            else:
                like = f"%{query[:64]}%"
                rows = self._conn.execute(
                    "SELECT id, kind, content, strength, 0.0 FROM memories "
                    "WHERE content LIKE ? AND strength >= ? "
                    "ORDER BY strength DESC LIMIT ?",
                    (like, min_strength, limit)).fetchall()
            now = time.time()
            for row in rows:
                self._conn.execute(
                    "UPDATE memories SET times_recalled = times_recalled + 1, "
                    "last_recalled = ? WHERE id = ?", (now, row[0]))
            self._conn.commit()
        return [{"id": r[0], "kind": r[1], "content": r[2],
                 "strength": r[3]} for r in rows]

    # -- offline queue -----------------------------------------------------------
    def queue_offline(self, user_input: str, reason: str = "") -> str:
        qid = f"q_{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._conn.execute(
                "INSERT INTO offline_queue(id, input, reason, created_at) "
                "VALUES (?,?,?,?)", (qid, user_input, reason, time.time()))
            self._conn.commit()
        return qid

    def offline_pending(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, input, reason, created_at FROM offline_queue "
                "WHERE status='pending' ORDER BY created_at").fetchall()
        return [{"id": r[0], "input": r[1], "reason": r[2], "ts": r[3]}
                for r in rows]

    def offline_mark_resolved(self, qid: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE offline_queue SET status='done', resolved_at=? "
                "WHERE id=?", (time.time(), qid))
            self._conn.commit()

    def offline_count(self) -> int:
        with self._lock:
            (n,) = self._conn.execute(
                "SELECT COUNT(*) FROM offline_queue WHERE status='pending'").fetchone()
        return int(n)

    # -- introspection ---------------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            def _c(table: str) -> int:
                (n,) = self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                return int(n)
            return {
                "conversations": _c("conversations"),
                "messages": _c("messages"),
                "memories": _c("memories"),
                "offline_pending": self.offline_count(),
                "fts5": self._fts,
            }


def _sanitize_fts_query(query: str) -> str:
    """Only forward a query that is safe for FTS5 MATCH: strip out
    characters that could inject FTS syntax."""
    import re
    tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
    if not tokens:
        return ""
    return " ".join(f'"{t}"' for t in tokens[:8])


def load_payload(row: Any) -> Dict[str, Any]:
    """Decode a JSON payload column (used by tools that stash results)."""
    if isinstance(row, dict):
        return row
    try:
        return json.loads(row)
    except (TypeError, json.JSONDecodeError):
        return {"raw": str(row)}
