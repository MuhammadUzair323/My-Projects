"""Recurring habits, routines & scheduled check-ins — SQLite-backed.

Design follows the conventions in ``cairo.memory.store``:
  * one WAL SQLite file (or ``:memory:`` for tests / ephemeral use),
  * FTS5 with graceful LIKE fallback,
  * a single ``RLock`` around all access,
  * streak / completion-rate math computed in SQL where practical.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

# ---------------------------------------------------------------------------
# Frequency semantics
# ---------------------------------------------------------------------------

WEEKDAY_LETTERS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def parse_weekday_mask(mask: Optional[str]) -> Optional[List[int]]:
    """Parse 'mon,wed,fri' style masks into Python weekday ints (0=Monday)."""
    if not mask:
        return None
    days = [d.strip().lower()[:3] for d in mask.split(",") if d.strip()]
    out: List[int] = []
    for d in days:
        if d in WEEKDAY_LETTERS:
            out.append(WEEKDAY_LETTERS[d])
    return out or None


def is_due_today(routine: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    now = now or datetime.now()
    if not routine.get("active", True):
        return False
    freq = (routine.get("frequency") or "daily").lower()
    if freq in ("daily", "everyday"):
        return True
    if freq in ("weekdays",):
        return now.weekday() < 5
    if freq in ("weekend",):
        return now.weekday() >= 5
    if freq in ("weekly",):
        mask = parse_weekday_mask(routine.get("weekday_mask"))
        if mask is None:
            return now.weekday() == 0
        return now.weekday() in mask
    return False


class RoutineStore:
    """CRUD + streaks + due-lists for habits and recurring routines."""

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS routines (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        category TEXT DEFAULT 'routine',
        frequency TEXT DEFAULT 'daily',
        weekday_mask TEXT DEFAULT '',
        time_of_day TEXT DEFAULT '',
        target INTEGER DEFAULT 1,
        active INTEGER DEFAULT 1,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS completions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        routine_id TEXT NOT NULL,
        completed_at REAL NOT NULL,
        note TEXT DEFAULT '',
        rating INTEGER DEFAULT 0,
        FOREIGN KEY (routine_id) REFERENCES routines(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_completions_routine
        ON completions(routine_id, completed_at);
    """

    def __init__(self, db_path: Optional[str] = None,
                 config: Optional[Config] = None):
        cfg = config or get_config()
        path = db_path or getattr(cfg, "routines_db_path", None) or str(Path(cfg.db_path).parent / "routines.db")
        self.db_path = Path(path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(self._SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- CRUD ----------------------------------------------------------------
    def create_routine(
        self,
        title: str,
        category: str = "routine",
        frequency: str = "daily",
        weekday_mask: Optional[str] = None,
        time_of_day: str = "",
        target: int = 1,
    ) -> Dict[str, Any]:
        if category in ("daily", "weekly", "monthly", "weekdays", "weekend", "everyday"):
            category, frequency = frequency, category
        if not title.strip():
            raise ValueError("routine title must not be empty")
        rid = f"rt_{uuid.uuid4().hex[:12]}"
        now = time.time()
        mask = weekday_mask or ("mon,tue,wed,thu,fri,sat,sun" if frequency == "weekly" else "")
        with self._lock:
            self._conn.execute(
                "INSERT INTO routines(id, title, category, frequency, weekday_mask, "
                "time_of_day, target, active, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (rid, title.strip(), category, frequency, mask, time_of_day, target, 1, now, now),
            )
            self._conn.commit()
        return self.get_routine(rid) or {}

    def get_routine(self, routine_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, category, frequency, weekday_mask, time_of_day, "
                "target, active, created_at, updated_at FROM routines WHERE id=?",
                (routine_id,)).fetchone()
        if row is None:
            return None
        routine = self._row_to_routine(row)
        routine["current_streak"] = self.streaks(routine_id)["current_streak"]
        return routine

    def complete_routine(self, routine_id: str, note: str = "", rating: int = 0) -> Dict[str, Any]:
        return self.log_completion(routine_id, note=note, rating=rating)

    def list_routines(self, active_only: bool = False, category: Optional[str] = None,
                     query: str = "") -> List[Dict[str, Any]]:
        sql = ("SELECT id, title, category, frequency, weekday_mask, time_of_day, "
               "target, active, created_at, updated_at FROM routines")
        where: List[str] = []
        params: List[Any] = []
        if active_only:
            where.append("active=1")
        if category:
            where.append("category=?")
            params.append(category)
        if query:
            where.append("title LIKE ?")
            params.append(f"%{query}%")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY title COLLATE NOCASE"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_routine(r) for r in rows]

    def update_routine(self, routine_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {"title", "category", "frequency", "weekday_mask", "time_of_day",
                    "target", "active"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_routine(routine_id)
        if "active" in updates:
            updates["active"] = 1 if updates["active"] else 0
        updates["updated_at"] = time.time()
        set_clause = ", ".join(f"{k}=?" for k in updates)
        params = list(updates.values()) + [routine_id]
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE routines SET {set_clause} WHERE id=?", params)
            self._conn.commit()
            if cur.rowcount == 0:
                return None
        return self.get_routine(routine_id)

    def delete_routine(self, routine_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM routines WHERE id=?", (routine_id,))
            self._conn.commit()
            return cur.rowcount > 0


    # -- completions -----------------------------------------------------------
    def log_completion(self, routine_id: str, note: str = "", rating: int = 0,
                       completed_at: Optional[float] = None) -> Dict[str, Any]:
        if rating < 0 or rating > 5:
            raise ValueError("rating must be between 0 and 5")
        ts = completed_at or time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM routines WHERE id=?", (routine_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown routine: {routine_id}")
            cur = self._conn.execute(
                "INSERT INTO completions(routine_id, completed_at, note, rating) "
                "VALUES (?,?,?,?)", (routine_id, ts, note, rating))
            self._conn.commit()
            return {
                "id": int(cur.lastrowid),
                "routine_id": routine_id,
                "completed_at": ts,
                "note": note,
                "rating": rating,
            }

    def list_completions(self, routine_id: Optional[str] = None,
                         limit: int = 50) -> List[Dict[str, Any]]:
        sql = "SELECT id, routine_id, completed_at, note, rating FROM completions"
        params: List[Any] = []
        where: List[str] = []
        if routine_id:
            where.append("routine_id=?")
            params.append(routine_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY completed_at DESC, id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [{
            "id": r[0], "routine_id": r[1], "completed_at": r[2],
            "note": r[3], "rating": r[4],
        } for r in rows]

    def delete_completion(self, completion_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM completions WHERE id=?", (completion_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # -- analytics --------------------------------------------------------------
    def _completed_days(self, routine_id: str, since: float) -> List[float]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT completed_at FROM completions WHERE routine_id=? AND completed_at>=? "
                "ORDER BY completed_at ASC", (routine_id, since)).fetchall()
        return [r[0] for r in rows]

    def streaks(self, routine_id: str) -> Dict[str, Any]:
        with self._lock:
            # Query frequency directly to avoid recursion with get_routine
            row = self._conn.execute(
                "SELECT frequency FROM routines WHERE id=?", (routine_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown routine: {routine_id}")
            freq = row[0]

            rows = self._conn.execute(
                "SELECT completed_at FROM completions WHERE routine_id=?",
                (routine_id,)).fetchall()
        days = set()
        for ts in (r[0] for r in rows):
            days.add(datetime.fromtimestamp(ts).date())
        if not days:
            return {"current_streak": 0, "longest_streak": 0,
                    "total_completions": 0, "rate_30d": 0.0}

        today = datetime.now().date()
        current = 0
        cursor = today if today in days else today - timedelta(days=1)
        while cursor in days:
            current += 1
            cursor -= timedelta(days=1)

        longest = 1
        run = 1
        prev: Optional[datetime] = None
        for d in sorted(days):
            if prev is not None and (d - prev).days == 1:
                run += 1
                longest = max(longest, run)
            else:
                run = 1
            prev = d

        window_start = datetime.combine(today - timedelta(days=30), datetime.min.time()).timestamp()
        completed_30d = len(self._completed_days(routine_id, window_start))
        expected_days = 30
        if freq in ("weekdays",):
            expected_days = 22
        elif freq in ("weekend",):
            expected_days = 8
        rate = round(min(1.0, completed_30d / expected_days), 3) if expected_days else 0.0

        return {
            "current_streak": current,
            "longest_streak": longest,
            "total_completions": len(rows),
            "rate_30d": rate,
        }


    def due_today(self) -> List[Dict[str, Any]]:
        routines = [r for r in self.list_routines(active_only=True) if is_due_today(r)]
        today_start = datetime.combine(datetime.now().date(), datetime.min.time()).timestamp()
        with self._lock:
            for r in routines:
                row = self._conn.execute(
                    "SELECT COUNT(*) FROM completions WHERE routine_id=? AND completed_at>=?",
                    (r["id"], today_start)).fetchone()
                r["completed_today"] = int(row[0])
                r["due"] = r["completed_today"] < r["target"]
        return [r for r in routines if r["due"]]

    def weekly_summary(self, days: int = 7) -> List[Dict[str, Any]]:
        since = (datetime.now() - timedelta(days=days)).timestamp()
        out: List[Dict[str, Any]] = []
        with self._lock:
            for r in self.list_routines():
                row = self._conn.execute(
                    "SELECT COUNT(*), AVG(rating) FROM completions "
                    "WHERE routine_id=? AND completed_at>=?", (r["id"], since)).fetchone()
                out.append({
                    "routine_id": r["id"],
                    "title": r["title"],
                    "category": r["category"],
                    "completions": int(row[0]),
                    "avg_rating": round(float(row[1] or 0.0), 2),
                })
        return out

    def export_report(self) -> Dict[str, Any]:
        return {
            "generated_at": time.time(),
            "routines": [self.get_routine(r["id"]) for r in self.list_routines()],
            "due_today": self.due_today(),
            "weekly": self.weekly_summary(),
            "stats": self.stats(),
        }

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM routines").fetchone()[0]
            active = self._conn.execute(
                "SELECT COUNT(*) FROM routines WHERE active=1").fetchone()[0]
            comps = self._conn.execute("SELECT COUNT(*) FROM completions").fetchone()[0]
        return {
            "routines": int(total),
            "active": int(active),
            "completions_total": int(comps),
            "due_today": len(self.due_today()),
        }

    @staticmethod
    def _row_to_routine(row) -> Dict[str, Any]:
        return {
            "id": row[0], "title": row[1], "category": row[2],
            "frequency": row[3], "weekday_mask": row[4],
            "time_of_day": row[5], "target": row[6], "active": bool(row[7]),
            "created_at": row[8], "updated_at": row[9],
        }


__all__ = ["RoutineStore", "is_due_today", "parse_weekday_mask"]
