"""SQLite-backed task persistence for the local HUD."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

_TASK_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('todo','doing','done','blocked')),
    priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 3),
    notes TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    due_at REAL,
    tags TEXT NOT NULL DEFAULT '[]',
    completed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_priority
    ON tasks(status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_due
    ON tasks(due_at, status);
"""

_TASK_COLUMNS = (
    "id", "title", "status", "priority", "notes", "created_at",
    "updated_at", "due_at", "tags", "completed_at",
)


class TaskStore:
    """Thread-safe task repository sharing Cairo's configured SQLite DB."""

    def __init__(self, db_path: Optional[str] = None,
                 config: Optional[Config] = None):
        cfg = config or get_config()
        self.db_path = str(db_path or cfg.db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            self.db_path, check_same_thread=False, timeout=5.0)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(_TASK_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _decode(row: Any) -> Dict[str, Any]:
        values = dict(zip(_TASK_COLUMNS, row))
        try:
            tags = json.loads(values["tags"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid tags stored for task {values['id']}") from exc
        if not isinstance(tags, list):
            raise ValueError(f"invalid tags stored for task {values['id']}")
        values["tags"] = tags
        return values

    def create(self, item: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._conn.execute(
                "INSERT INTO tasks (id,title,status,priority,notes,created_at,"
                "updated_at,due_at,tags,completed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (item["id"], item["title"], item["status"], item["priority"],
                 item["notes"], item["created_at"], item["updated_at"],
                 item.get("due_at"), json.dumps(item.get("tags", [])),
                 item.get("completed_at")),
            )
            self._conn.commit()
        return dict(item)

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id,title,status,priority,notes,created_at,updated_at,"
                "due_at,tags,completed_at FROM tasks WHERE id=?",
                (task_id,),
            ).fetchone()
        return self._decode(row) if row else None

    def list(self, status: Optional[str] = None, limit: int = 100,
             priority: Optional[int] = None, query: str = "") -> List[Dict[str, Any]]:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        clauses = []
        params: List[Any] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        if priority is not None:
            clauses.append("priority=?")
            params.append(priority)
        clean_query = (query or "").strip()[:200]
        if clean_query:
            escaped = clean_query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append("(title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')")
            params.extend((f"%{escaped}%", f"%{escaped}%"))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,title,status,priority,notes,created_at,updated_at,"
                "due_at,tags,completed_at FROM tasks "
                f"{where} ORDER BY priority DESC, "
                "CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at, created_at "
                "LIMIT ?",
                params,
            ).fetchall()
        return [self._decode(row) for row in rows]

    def save(self, item: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE tasks SET title=?,status=?,priority=?,notes=?,updated_at=?,"
                "due_at=?,tags=?,completed_at=? WHERE id=?",
                (item["title"], item["status"], item["priority"], item["notes"],
                 item["updated_at"], item.get("due_at"),
                 json.dumps(item.get("tags", [])), item.get("completed_at"),
                 item["id"]),
            )
            self._conn.commit()
        if cursor.rowcount == 0:
            raise KeyError(f"unknown task: {item['id']}")
        return dict(item)

    def delete(self, task_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    def stats(self) -> Dict[str, Any]:
        from datetime import datetime, time, timedelta

        now = datetime.now().timestamp()
        today_start = datetime.combine(datetime.now().date(), time.min).timestamp()
        tomorrow_start = (datetime.combine(datetime.now().date(), time.min)
                          + timedelta(days=1)).timestamp()
        with self._lock:
            total = self._conn.execute(
                "SELECT COUNT(*) FROM tasks").fetchone()[0]
            rows = self._conn.execute(
                "SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall()
            overdue = self._conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE due_at IS NOT NULL "
                "AND due_at < ? AND status NOT IN ('done','blocked')",
                (now,),
            ).fetchone()[0]
            due_today = self._conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE due_at >= ? AND due_at < ? "
                "AND status NOT IN ('done','blocked')",
                (today_start, tomorrow_start),
            ).fetchone()[0]
            completed = self._conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status='done'").fetchone()[0]
        return {
            "total": total,
            "by_status": {status: count for status, count in rows},
            "overdue": overdue,
            "due_today": due_today,
            "completion_rate": round(completed / total, 3) if total else 0.0,
        }


__all__ = ["TaskStore"]
