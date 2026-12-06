"""Code & note snippet manager — versioned, taggable, FTS-searchable.

Each snippet carries a lightweight version history so users can edit freely
and roll back. Search degrades gracefully to LIKE when FTS5 is unavailable.
Exports support Markdown (clipboard / HUD copy) and JSON (bulk backup).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

_SNIP_LANGS = frozenset({
    "python", "js", "ts", "c", "cpp", "go", "rust", "java", "ruby", "php",
    "sql", "bash", "powershell", "json", "yaml", "xml", "html", "css",
    "markdown", "text", "sh", "dockerfile", "makefile", "ini", "toml",
})


def normalize_language(lang: str) -> str:
    lang = (lang or "").strip().lower()
    aliases = {
        "py": "python", "python3": "python",
        "javascript": "js", "typescript": "ts",
        "c++": "cpp", "csharp": "c#", "c#": "c#",
        "yml": "yaml", "powershell": "ps1",
    }
    return aliases.get(lang, lang)


def validate_tags(tags: Any) -> List[str]:
    """Coerce a list / comma-string of tags into a clean lowercase list."""
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = [t.strip() for t in tags.split(",")]
    elif isinstance(tags, (list, tuple, set)):
        raw = [str(t).strip() for t in tags]
    else:
        raise TypeError("tags must be a string or list of strings")
    out: List[str] = []
    seen = set()
    for t in raw:
        t = t.lower().strip()
        if not t or t in seen:
            continue
        t = re.sub(r"[^a-z0-9_\-+]", "", t)
        if t:
            seen.add(t)
            out.append(t)
    return out[:16]


class SnippetStore:
    """SQLite CRUD + versioning + FTS search over code / text snippets."""

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS snippets (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        language TEXT DEFAULT 'text',
        content TEXT NOT NULL,
        tags TEXT DEFAULT '',
        pinned INTEGER DEFAULT 0,
        version INTEGER DEFAULT 1,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS snippet_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        snippet_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        content TEXT NOT NULL,
        created_at REAL NOT NULL,
        FOREIGN KEY (snippet_id) REFERENCES snippets(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_snip_versions ON snippet_versions(snippet_id, version);
    """
    _FTS_TABLE = (
        "CREATE VIRTUAL TABLE IF NOT EXISTS snippets_fts USING fts5("
        "title, content, content='snippets', content_rowid='rowid', "
        "tokenize='unicode61 remove_diacritics 2')"
    )

    def __init__(self, db_path: Optional[str] = None,
                 config: Optional[Config] = None):
        cfg = config or get_config()
        path = db_path or getattr(cfg, "snippets_db_path", None) or str(Path(cfg.db_path).parent / "snippets.db")
        self.db_path = Path(path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        self._fts = False
        with self._lock:
            self._conn.executescript(self._SCHEMA)
            self._probe_fts()
            self._conn.commit()

    def _probe_fts(self) -> None:
        try:
            self._conn.execute(self._FTS_TABLE)
            self._conn.execute(
                "CREATE TRIGGER IF NOT EXISTS snippets_ai AFTER INSERT ON snippets "
                "BEGIN INSERT INTO snippets_fts(rowid, title, content) "
                "VALUES (new.rowid, new.title, new.content); END")
            self._conn.execute(
                "CREATE TRIGGER IF NOT EXISTS snippets_ad AFTER DELETE ON snippets "
                "BEGIN INSERT INTO snippets_fts(snippets_fts, rowid, title, content) "
                "VALUES ('delete', old.rowid, old.title, old.content); END")
            self._conn.execute(
                "CREATE TRIGGER IF NOT EXISTS snippets_au AFTER UPDATE ON snippets "
                "BEGIN INSERT INTO snippets_fts(snippets_fts, rowid, title, content) "
                "VALUES ('delete', old.rowid, old.title, old.content); "
                "INSERT INTO snippets_fts(rowid, title, content) "
                "VALUES (new.rowid, new.title, new.content); END")
            self._fts = True
        except sqlite3.OperationalError:
            self._fts = False

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- CRUD ----------------------------------------------------------------
    def create(self, title: str, content: str, language: str = "text",
               tags: Any = None, pinned: bool = False) -> str:
        if not title.strip():
            raise ValueError("snippet title must not be empty")
        if not isinstance(content, str):
            raise TypeError("snippet content must be a string")
        sid = f"snip_{uuid.uuid4().hex[:12]}"
        now = time.time()
        lang = normalize_language(language)
        clean_tags = validate_tags(tags)
        with self._lock:
            self._conn.execute(
                "INSERT INTO snippets(id, title, language, content, tags, pinned, "
                "version, created_at, updated_at) VALUES (?,?,?,?,?,?,1,?,?)",
                (sid, title.strip(), lang, content, ",".join(clean_tags),
                 1 if pinned else 0, now, now))
            self._conn.execute(
                "INSERT INTO snippet_versions(snippet_id, version, content, created_at) "
                "VALUES (?,?,?,?)", (sid, 1, content, now))
            self._conn.commit()
        return sid

    def get(self, snippet_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, language, content, tags, pinned, version, "
                "created_at, updated_at FROM snippets WHERE id=?",
                (snippet_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_snippet(row)

    def list_snippets(self, language: Optional[str] = None,
                      tag: Optional[str] = None,
                      pinned_only: bool = False,
                      query: str = "") -> List[Dict[str, Any]]:
        sql = ("SELECT id, title, language, content, tags, pinned, version, "
               "created_at, updated_at FROM snippets")
        where: List[str] = []
        params: List[Any] = []
        if language:
            where.append("language=?")
            params.append(normalize_language(language))
        if tag:
            where.append("',' || tags || ',' LIKE ?")
            params.append(f"%,{tag.lower()},%")
        if pinned_only:
            where.append("pinned=1")
        if query:
            where.append("(title LIKE ? OR content LIKE ?)")
            params.extend([f"%{query}%", f"%{query}%"])
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY pinned DESC, updated_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_snippet(r) for r in rows]

    def update(self, snippet_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {"title", "language", "tags", "pinned", "content"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get(snippet_id)
        if "language" in updates:
            updates["language"] = normalize_language(updates["language"])
        if "tags" in updates:
            updates["tags"] = ",".join(validate_tags(updates["tags"]))
        if "pinned" in updates:
            updates["pinned"] = 1 if updates["pinned"] else 0

        new_version = None
        with self._lock:
            cur_row = self._conn.execute(
                "SELECT version FROM snippets WHERE id=?", (snippet_id,)).fetchone()
            if cur_row is None:
                return None
            if "content" in updates:
                new_version = int(cur_row[0]) + 1
                updates["version"] = new_version
            updates["updated_at"] = time.time()
            set_clause = ", ".join(f"{k}=?" for k in updates)
            self._conn.execute(
                f"UPDATE snippets SET {set_clause} WHERE id=?",
                list(updates.values()) + [snippet_id])
            if new_version is not None:
                self._conn.execute(
                    "INSERT INTO snippet_versions(snippet_id, version, content, created_at) "
                    "VALUES (?,?,?,?)",
                    (snippet_id, new_version, updates["content"], time.time()))
            self._conn.commit()
        return self.get(snippet_id)

    def delete(self, snippet_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM snippets WHERE id=?", (snippet_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def toggle_pin(self, snippet_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT pinned FROM snippets WHERE id=?", (snippet_id,)).fetchone()
            if row is None:
                return None
            new_val = 0 if row[0] else 1
            self._conn.execute(
                "UPDATE snippets SET pinned=?, updated_at=? WHERE id=?",
                (new_val, time.time(), snippet_id))
            self._conn.commit()
        return self.get(snippet_id)


    # -- versioning -------------------------------------------------------------
    def versions(self, snippet_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT version, content, created_at FROM snippet_versions "
                "WHERE snippet_id=? ORDER BY version DESC", (snippet_id,)).fetchall()
        return [{"version": r[0], "content": r[1], "created_at": r[2]} for r in rows]

    def restore(self, snippet_id: str, version: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT content FROM snippet_versions WHERE snippet_id=? AND version=?",
                (snippet_id, version)).fetchone()
            if row is None:
                return None
            return self.update(snippet_id, content=row[0])

    # -- search ---------------------------------------------------------------
    def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """FTS5 search over title + content; falls back to LIKE."""
        tokens = re.findall(r"[A-Za-z0-9_]+", query or "")
        if not tokens:
            return []
        if self._fts:
            fts_q = " ".join(f'"{t}"' for t in tokens[:8])
            with self._lock:
                rows = self._conn.execute(
                    "SELECT s.id, s.title, s.language, s.content, s.tags, s.pinned, "
                    "s.version, s.created_at, s.updated_at, bm25(snippets_fts) AS rank "
                    "FROM snippets_fts JOIN snippets s ON s.rowid = snippets_fts.rowid "
                    "WHERE snippets_fts MATCH ? ORDER BY rank LIMIT ?",
                    (fts_q, limit)).fetchall()
            return [self._row_to_snippet(r) for r in rows]
        like = f"%{query[:64]}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, language, content, tags, pinned, version, "
                "created_at, updated_at FROM snippets "
                "WHERE title LIKE ? OR content LIKE ? ORDER BY updated_at DESC LIMIT ?",
                (like, like, limit)).fetchall()
        return [self._row_to_snippet(r) for r in rows]

    # -- export ---------------------------------------------------------------
    def export_markdown(self, snippet_id: str) -> str:
        snip = self.get(snippet_id)
        if snip is None:
            raise KeyError(f"unknown snippet: {snippet_id}")
        fence = "```" if snip.get("language") not in ("markdown", "text") else ""
        tag_line = f"*Tags: {', '.join(snip['tags'])}*" if snip.get("tags") else ""
        header = f"## {snip['title']}\n"
        lang_line = f"*Language: {snip['language']}*  " if snip.get("language") else ""
        body = f"{fence}{snip.get('language', '')}\n{snip['content']}\n{fence}" if fence else snip["content"]
        return f"{header}{lang_line}\n{body}\n{tag_line}\n"

    def export_json(self, ids: Optional[List[str]] = None) -> str:
        if ids is None:
            items = self.list_snippets()
        else:
            items = [self.get(i) for i in ids]
            items = [i for i in items if i is not None]
        return json.dumps(
            [{
                "id": s["id"], "title": s["title"], "language": s["language"],
                "content": s["content"], "tags": s["tags"], "pinned": s["pinned"],
                "version": s["version"], "created_at": s["created_at"],
                "updated_at": s["updated_at"],
            } for s in items], indent=2)

    # -- helpers ---------------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM snippets").fetchone()[0]
            pinned = self._conn.execute(
                "SELECT COUNT(*) FROM snippets WHERE pinned=1").fetchone()[0]
            vers = self._conn.execute(
                "SELECT COUNT(*) FROM snippet_versions").fetchone()[0]
        return {"snippets": int(total), "pinned": int(pinned),
                "versions_total": int(vers), "fts5": self._fts}

    @staticmethod
    def _row_to_snippet(row) -> Dict[str, Any]:
        return {
            "id": row[0], "title": row[1], "language": row[2],
            "content": row[3],
            "tags": [t for t in (row[4] or "").split(",") if t],
            "pinned": bool(row[5]), "version": row[6],
            "created_at": row[7], "updated_at": row[8],
        }


__all__ = ["SnippetStore", "normalize_language", "validate_tags"]
