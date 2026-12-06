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
CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at DESC);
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
        title = str(title).strip()
        if len(title) > 200:
            raise ValueError("conversation title exceeds 200 characters")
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
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_id must not be empty")
        if role not in {"system", "user", "assistant", "tool"}:
            raise ValueError("role must be system, user, assistant, or tool")
        if not isinstance(content, str) or len(content) > 1_000_000:
            raise ValueError("message content must be a string of at most 1 MB")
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

    def get_conversation(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, started_at, updated_at FROM conversations "
                "WHERE id=?", (conversation_id,)).fetchone()
        if row is None:
            return None
        return {"id": row[0], "title": row[1],
                "started_at": row[2], "updated_at": row[3]}

    def set_conversation_title(self, conversation_id: str, title: str) -> bool:
        clean_title = str(title).strip()
        if not clean_title:
            raise ValueError("conversation title must not be empty")
        if len(clean_title) > 200:
            raise ValueError("conversation title exceeds 200 characters")
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
                (clean_title, time.time(), conversation_id))
            self._conn.commit()
        return cursor.rowcount > 0

    def list_conversations(self, query: str = "", limit: int = 50,
                           offset: int = 0) -> List[Dict[str, Any]]:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        clean_query = (query or "").strip()[:200]
        where = ""
        params: List[Any] = []
        if clean_query:
            escaped = clean_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            where = (
                "WHERE c.title LIKE ? ESCAPE '\\' OR EXISTS ("
                "SELECT 1 FROM messages search_m "
                "WHERE search_m.conversation_id=c.id "
                "AND search_m.content LIKE ? ESCAPE '\\')"
            )
            params.extend((pattern, pattern))
        params.extend((limit, offset))
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.id, c.title, c.started_at, c.updated_at, COUNT(m.id) "
                "FROM conversations c LEFT JOIN messages m "
                "ON m.conversation_id=c.id "
                f"{where} GROUP BY c.id "
                "ORDER BY c.updated_at DESC, c.id DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
        return [
            {"id": row[0], "title": row[1], "started_at": row[2],
             "updated_at": row[3], "message_count": row[4]}
            for row in rows
        ]

    def conversation_history(self, conversation_id: str, limit: int = 100,
                             before: Optional[int] = None) -> Dict[str, Any]:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        if before is not None and (
                not isinstance(before, int) or isinstance(before, bool) or before < 1):
            raise ValueError("before must be a positive message id")
        conversation = self.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"unknown conversation: {conversation_id}")
        sql = (
            "SELECT id, role, content, provider, level, ts FROM messages "
            "WHERE conversation_id=?"
        )
        params: List[Any] = [conversation_id]
        if before is not None:
            sql += " AND id < ?"
            params.append(before)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit + 1)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        has_more = len(rows) > limit
        selected = rows[:limit]
        selected.reverse()
        messages = [
            {"id": row[0], "role": row[1], "content": row[2],
             "provider": row[3], "level": row[4], "ts": row[5]}
            for row in selected
        ]
        return {
            "conversation": conversation,
            "messages": messages,
            "next_before": messages[0]["id"] if has_more and messages else None,
        }

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            self._conn.execute("BEGIN")
            exists = self._conn.execute(
                "SELECT 1 FROM conversations WHERE id=?",
                (conversation_id,)).fetchone()
            if exists is None:
                self._conn.commit()
                return False
            self._conn.execute(
                "DELETE FROM messages WHERE conversation_id=?",
                (conversation_id,))
            cursor = self._conn.execute(
                "DELETE FROM conversations WHERE id=?", (conversation_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    def export_conversation(self, conversation_id: str) -> Dict[str, Any]:
        history = self.conversation_history(conversation_id, limit=500)
        messages = list(history["messages"])
        next_before = history["next_before"]
        while next_before is not None:
            page = self.conversation_history(
                conversation_id, limit=500, before=next_before)
            messages = page["messages"] + messages
            next_before = page["next_before"]
        return {"conversation": history["conversation"], "messages": messages}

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
        if not isinstance(user_input, str) or not user_input.strip():
            raise ValueError("offline input must not be empty")
        if len(user_input) > 1_000_000:
            raise ValueError("offline input exceeds the 1 MB limit")
        if not isinstance(reason, str):
            raise ValueError("offline reason must be a string")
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

    def offline_mark_resolved(self, qid: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE offline_queue SET status='done', resolved_at=? "
                "WHERE id=? AND status='pending'", (time.time(), qid))
            self._conn.commit()
        return cursor.rowcount > 0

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
