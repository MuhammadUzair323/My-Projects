"""
Cairo local memory — SQLite database orchestration.
Aligned with CAIRO Blueprint V4 — thread-safe, modular, and schema-ready.
"""
import sqlite3
import re
from datetime import datetime
from typing import Dict, List, Optional


class CairoMemory:
    def __init__(self, db_path: str = "cairo_config.db"):
        self.db_path = db_path
        self.conn: Optional[sqlite3.Connection] = None
        self.conversation_history: List[Dict[str, str]] = []
        self.init_database()

    def init_database(self) -> None:
        # check_same_thread=False is critical for concurrent background voice pipelines
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        cursor = self.conn.cursor()

        # Phase 1: Conversation Logs
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                role TEXT,
                content TEXT
            )
        """)

        # Phase 1: Core Preferences & Settings
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS preferences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT UNIQUE,
                value TEXT,
                timestamp TEXT
            )
        """)

        # Phase 4 (Pre-built): Taun Log (feeding schedules, health, notes)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS taun_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                category TEXT,  -- feeding, health, behavior, vet
                detail TEXT
            )
        """)

        # Phase 4 (Pre-built): Life Log (achievements, hard days, key decisions)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS life_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                tag TEXT,        -- achievement, decision, struggle
                entry TEXT,
                emotional_weight TEXT
            )
        """)

        # Phase 4 (Pre-built): Reminders (Namaza, exams, critical tasks)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                title TEXT,
                priority TEXT,   -- critical, important, daily, minor
                due_time TEXT,
                completed INTEGER DEFAULT 0
            )
        """)

        self.conn.commit()

    # --- Conversational Memory ---
    def save_message(self, role: str, content: str) -> None:
        if not self.conn:
            return
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO conversations (timestamp, role, content) VALUES (?, ?, ?)",
            (datetime.now().isoformat(), role, content),
        )
        self.conn.commit()
        self.conversation_history.append({"role": role, "content": content})

    def get_recent_history(self, limit: int = 10) -> List[Dict[str, str]]:
        if self.conversation_history:
            return self.conversation_history[-limit:]
        if not self.conn:
            return []
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT role, content FROM conversations ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        rows = cursor.fetchall()
        return [{"role": r, "content": c} for r, c in reversed(rows)]

    # --- Preferences & Facts Memory ---
    def set_preference(self, key: str, value: str) -> None:
        if not self.conn:
            return
        cursor = self.conn.cursor()
        cursor.execute(
            """
            INSERT INTO preferences (key, value, timestamp) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, timestamp=excluded.timestamp
            """,
            (key, value, datetime.now().isoformat()),
        )
        self.conn.commit()

    def get_preference(self, key: str) -> Optional[str]:
        if not self.conn:
            return None
        cursor = self.conn.cursor()
        cursor.execute("SELECT value FROM preferences WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row[0] if row else None

    def get_all_preferences(self) -> Dict[str, str]:
        if not self.conn:
            return {}
        cursor = self.conn.cursor()
        cursor.execute("SELECT key, value FROM preferences")
        return {k: v for k, v in cursor.fetchall()}

    def build_preferences_context(self) -> str:
        prefs = self.get_all_preferences()
        if not prefs:
            return ""
        # Filter out heavy system memories and show clean preferences
        lines = [f"- {k.replace('memory_', '')}: {v}" for k, v in prefs.items() if not k.startswith("sys_")]
        return "\n".join(lines)

    # --- Direct Storing Command ("Cairo remember...") ---
    def remember_from_input(self, user_input: str) -> Optional[str]:
        """Strip command syntax and store facts dynamically inside local DB."""
        lower = user_input.lower()
        if "remember" in lower:
            # Match variants: "Cairo, remember this...", "remember that...", etc.
            content = user_input
            prefixes = [
                r"^cairo\s*,\s*remember\s*that\s+",
                r"^cairo\s+remember\s*that\s+",
                r"^cairo\s*,\s*remember\s*this\s+",
                r"^cairo\s+remember\s*this\s+",
                r"^remember\s*that\s+",
                r"^remember\s*this\s+",
                r"^cairo\s*,\s*remember\s+",
                r"^cairo\s+remember\s+",
                r"^remember\s+"
            ]
            for pat in prefixes:
                content_new = re.sub(pat, "", content, flags=re.IGNORECASE).strip()
                if content_new != content:
                    content = content_new
                    break
            
            if content and content != user_input:
                key = f"memory_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                self.set_preference(key, content)
                return "Stored, boss."
        return None

    def close(self) -> None:
        if self.conn:
            self.conn.close()