"""Workspace file index — incremental mtime/size/hash index with search.

``WorkspaceIndex`` maintains a lightweight SQLite table of every file
under the configured sandbox roots (``workspace_sandbox`` + extra
dirs from config). On ``rebuild()`` it walks the tree and records
path, relative path, size, mtime, and a cheap SHA-256 of the first
1 MB (so binary files are identifiable without reading all of it).
``refresh()`` does an incremental update by comparing mtime/size
against the stored row and only re-hashes changed files.

The index powers the HUD "files" panel, the file-inspection tools,
and the memory recall pipeline (which can surface workspace matches
alongside snippets/knowledge/RAG).

No external deps: pure stdlib (sqlite3, hashlib, os.walk).
"""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..core.config import Config, get_config

log = logging.getLogger("cairo.memory.workspace")

DEFAULT_EXTS = {
    ".txt", ".md", ".py", ".js", ".ts", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".csv", ".log", ".html", ".css", ".scss",
    ".sh", ".bat", ".ps1", ".sql", ".rst", ".tex", ".java", ".go",
    ".rs", ".cpp", ".c", ".h", ".hpp", ".cs", ".php", ".rb", ".pl",
    ".swift", ".kt", ".scala", ".clj", ".ex", ".exs", ".lua",
}

_HASH_PREFIX_BYTES = 1_048_576  # 1 MB


@dataclass
class IndexEntry:
    path: str
    rel_path: str
    size: int
    mtime: float
    sha256_prefix: str
    ext: str
    kind: str

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def to_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "rel_path": self.rel_path, "size": self.size,
                "mtime": self.mtime, "sha256_prefix": self.sha256_prefix,
                "ext": self.ext, "kind": self.kind}


class WorkspaceIndex:
    def __init__(self, config: Optional[Config] = None,
                 db_path: Optional[str] = None):
        cfg = config or get_config()
        self._config = cfg
        self._db_path = Path(db_path or Path(cfg.cache_dir) / "workspace_index.db")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.RLock()
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS files (
                    path TEXT PRIMARY KEY, rel_path TEXT NOT NULL,
                    size INTEGER NOT NULL, mtime REAL NOT NULL,
                    sha256_prefix TEXT NOT NULL, ext TEXT NOT NULL,
                    kind TEXT NOT NULL, indexed_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_files_rel ON files(rel_path);
                CREATE INDEX IF NOT EXISTS idx_files_ext ON files(ext);
                CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
            """)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _hash_prefix(path: Path) -> str:
        try:
            h = hashlib.sha256()
            with path.open("rb") as f:
                chunk = f.read(_HASH_PREFIX_BYTES)
                h.update(chunk)
            return h.hexdigest()
        except OSError:
            return ""

    @staticmethod
    def _classify_kind(path: Path, ext: str) -> str:
        if ext.lower() in DEFAULT_EXTS:
            return "text"
        try:
            with path.open("rb") as f:
                f.read(512).decode("utf-8")
            return "text"
        except Exception:
            return "binary"

    def _roots(self) -> List[Path]:
        roots = [Path(self._config.workspace_sandbox)]
        for extra in self._config.workspace_extra_dirs:
            roots.append(Path(extra))
        seen = set()
        out = []
        for r in roots:
            rp = r.resolve()
            if rp in seen or not rp.is_dir():
                continue
            seen.add(rp)
            out.append(rp)
        return out

    def rebuild(self, extensions: Optional[Sequence[str]] = None) -> int:
        exts = {e.lower() for e in extensions} if extensions else DEFAULT_EXTS
        roots = self._roots()
        if not roots:
            return 0
        count = 0
        with self._lock:
            self._conn.execute("DELETE FROM files")
            for root in roots:
                for dirpath, _dirnames, filenames in os.walk(root):
                    for fn in filenames:
                        fp = Path(dirpath) / fn
                        ext = fp.suffix.lower()
                        if ext not in exts:
                            continue
                        try:
                            st = fp.stat()
                        except OSError:
                            continue
                        rel = fp.relative_to(root)
                        sha = self._hash_prefix(fp)
                        kind = self._classify_kind(fp, ext)
                        self._conn.execute(
                            "INSERT INTO files VALUES (?,?,?,?,?,?,?,?)",
                            (str(fp), str(rel), st.st_size, st.st_mtime,
                             sha, ext, kind, time.time()))
                        count += 1
            self._conn.commit()
        log.info("workspace index rebuilt: %d files from %d roots", count, len(roots))
        return count

    # -- refresh (incremental) -------------------------------------------------
    def refresh(self, extensions: Optional[Sequence[str]] = None) -> int:
        """Update changed files only. Returns number of files updated."""
        exts = {e.lower() for e in extensions} if extensions else DEFAULT_EXTS
        roots = self._roots()
        if not roots:
            return 0

        updated = 0
        with self._lock:
            for root in roots:
                for dirpath, _dirnames, filenames in os.walk(root):
                    for fn in filenames:
                        fp = Path(dirpath) / fn
                        ext = fp.suffix.lower()
                        if ext not in exts:
                            continue
                        try:
                            st = fp.stat()
                        except OSError:
                            continue
                        cur = self._conn.execute(
                            "SELECT mtime, size FROM files WHERE path=?",
                            (str(fp),)).fetchone()
                        if cur is None or cur[0] != st.st_mtime or cur[1] != st.st_size:
                            rel = fp.relative_to(root)
                            sha = self._hash_prefix(fp)
                            kind = self._classify_kind(fp, ext)
                            self._conn.execute(
                                """INSERT OR REPLACE INTO files
                                   (path, rel_path, size, mtime, sha256_prefix, ext, kind, indexed_at)
                                   VALUES (?,?,?,?,?,?,?,?)""",
                                (str(fp), str(rel), st.st_size, st.st_mtime,
                                 sha, ext, kind, time.time()))
                            updated += 1
            self._conn.commit()
        if updated:
            log.debug("workspace index refreshed: %d files updated", updated)
        return updated

    # -- queries ---------------------------------------------------------------
    def get(self, path: str) -> Optional[IndexEntry]:
        with self._lock:
            row = self._conn.execute(
                "SELECT path, rel_path, size, mtime, sha256_prefix, ext, kind "
                "FROM files WHERE path=?", (path,)).fetchone()
        if row is None:
            return None
        return IndexEntry(*row)

    def search(self, query: str, limit: int = 50) -> List[IndexEntry]:
        """Substring search on relative path + extension filter (ext:py)."""
        q = query.strip().lower()
        if not q:
            return []
        ext_filter = ""
        if q.startswith("ext:"):
            ext_filter = q[4:].lower()
            q = ""
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    "SELECT path, rel_path, size, mtime, sha256_prefix, ext, kind "
                    "FROM files WHERE lower(rel_path) LIKE ? "
                    "ORDER BY mtime DESC LIMIT ?", (like, limit)).fetchall()
            elif ext_filter:
                rows = self._conn.execute(
                    "SELECT path, rel_path, size, mtime, sha256_prefix, ext, kind "
                    "FROM files WHERE ext=? ORDER BY mtime DESC LIMIT ?",
                    (ext_filter, limit)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT path, rel_path, size, mtime, sha256_prefix, ext, kind "
                    "FROM files ORDER BY mtime DESC LIMIT ?", (limit,)).fetchall()
        return [IndexEntry(*r) for r in rows]

    def grep(self, pattern: str, limit: int = 100,
             extensions: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        """Full-text grep over text files (naive line-by-line, no index).
        Returns list of {path, line_no, line}."""
        import re
        exts = {e.lower() for e in extensions} if extensions else DEFAULT_EXTS
        rx = re.compile(pattern, re.IGNORECASE)
        matches: List[Dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT path, rel_path, kind FROM files WHERE ext IN ({})"
                .format(",".join("?" * len(exts))), tuple(exts)).fetchall()
        for path, rel, kind in rows:
            if kind != "text":
                continue
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    for i, line in enumerate(f, 1):
                        if rx.search(line):
                            matches.append({"path": path, "rel_path": rel,
                                            "line_no": i, "line": line.rstrip("\n")})
                            if len(matches) >= limit:
                                return matches
            except OSError:
                continue
        return matches

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            by_kind = dict(self._conn.execute(
                "SELECT kind, COUNT(*) FROM files GROUP BY kind").fetchall())
            by_ext = dict(self._conn.execute(
                "SELECT ext, COUNT(*) FROM files GROUP BY ext ORDER BY COUNT(*) DESC LIMIT 20").fetchall())
            total_size = self._conn.execute(
                "SELECT SUM(size) FROM files").fetchone()[0] or 0
            return {
                "total_files": total,
                "by_kind": by_kind,
                "top_extensions": by_ext,
                "total_bytes": total_size,
                "db_path": str(self._db_path),
            }

    def changed_since(self, since_ts: float, limit: int = 200) -> List[IndexEntry]:
        """Files with mtime > since_ts (for incremental sync consumers)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT path, rel_path, size, mtime, sha256_prefix, ext, kind "
                "FROM files WHERE mtime > ? ORDER BY mtime DESC LIMIT ?",
                (since_ts, limit)).fetchall()
        return [IndexEntry(*r) for r in rows]

    def export_manifest(self) -> List[Dict[str, Any]]:
        """Full manifest for diff/snapshot: list of {path, rel, size, mtime, hash}."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT path, rel_path, size, mtime, sha256_prefix FROM files "
                "ORDER BY rel_path").fetchall()
        return [{"path": r[0], "rel_path": r[1], "size": r[2],
                 "mtime": r[3], "sha256_prefix": r[4]} for r in rows]


__all__ = ["IndexEntry", "WorkspaceIndex"]