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
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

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
_MAX_INDEX_TEXT_BYTES = 2_097_152
_MAX_SEARCH_TERMS = 16
_IGNORED_DIRS = frozenset({
    ".git", ".pytest_cache", ".venv", "__pycache__", "build", "dist",
    "node_modules", "venv",
})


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
                    kind TEXT NOT NULL, indexed_at REAL NOT NULL,
                    ctime_ns INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_files_rel ON files(rel_path);
                CREATE INDEX IF NOT EXISTS idx_files_ext ON files(ext);
                CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
            """)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(files)")}
            if "ctime_ns" not in columns:
                self._conn.execute(
                    "ALTER TABLE files ADD COLUMN ctime_ns INTEGER NOT NULL DEFAULT 0")
            self._conn.execute(
                """CREATE VIRTUAL TABLE IF NOT EXISTS file_content USING fts5(
                    path UNINDEXED, rel_path UNINDEXED, content,
                    tokenize='unicode61')""")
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
                sample = f.read(512)
            sample.decode("utf-8")
            return "text"
        except (OSError, UnicodeDecodeError):
            return "binary"

    @staticmethod
    def _index_text(path: Path, kind: str, size: int) -> str:
        if kind != "text" or size > _MAX_INDEX_TEXT_BYTES:
            return ""
        try:
            with path.open("rb") as stream:
                return stream.read(_MAX_INDEX_TEXT_BYTES + 1).decode(
                    "utf-8", errors="replace")[:_MAX_INDEX_TEXT_BYTES]
        except OSError:
            return ""

    @staticmethod
    def _normalize_extensions(extensions: Optional[Sequence[str]]) -> set[str]:
        if not extensions:
            return DEFAULT_EXTS
        return {("." + ext.lower().lstrip(".")) for ext in extensions if ext.strip()}

    @staticmethod
    def _bounded_limit(limit: int) -> int:
        return max(1, min(500, int(limit)))

    def _roots(self) -> List[Path]:
        roots = [Path(self._config.workspace_sandbox)]
        for extra in self._config.workspace_extra_dirs:
            roots.append(Path(extra))
        seen = set()
        out = []
        for r in roots:
            try:
                rp = r.resolve()
            except (OSError, RuntimeError) as exc:
                log.warning("workspace root cannot be resolved (%s): %s", r, exc)
                continue
            if rp in seen or not rp.is_dir():
                continue
            seen.add(rp)
            out.append(rp)
        return out

    @staticmethod
    def _walk_files(
        root: Path,
        extensions: set[str],
        inaccessible: Optional[List[Path]] = None,
    ) -> Iterator[tuple[Path, str, str, os.stat_result]]:
        def remember(path: Path) -> None:
            if inaccessible is None:
                return
            try:
                inaccessible.append(path.resolve(strict=False))
            except (OSError, RuntimeError):
                inaccessible.append(path.absolute())

        def onerror(error: OSError) -> None:
            log.warning("workspace traversal failed at %s: %s",
                        error.filename or "<unknown>", error)
            if error.filename:
                remember(Path(error.filename))

        for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
            dirnames[:] = [name for name in dirnames
                           if name.lower() not in _IGNORED_DIRS]
            for name in filenames:
                fp = Path(dirpath) / name
                ext = fp.suffix.lower()
                if ext not in extensions:
                    continue
                try:
                    resolved = fp.resolve(strict=True)
                    relative = resolved.relative_to(root)
                    stat = resolved.stat()
                except (OSError, RuntimeError):
                    remember(fp)
                    continue
                except ValueError:
                    continue
                yield resolved, str(relative), ext, stat

    def rebuild(self, extensions: Optional[Sequence[str]] = None) -> int:
        exts = self._normalize_extensions(extensions)
        roots = self._roots()
        if not roots:
            return 0
        count = 0
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM files")
                self._conn.execute("DELETE FROM file_content")
                seen: set[str] = set()
                for root in roots:
                    for resolved, rel, ext, st in self._walk_files(root, exts):
                        path = str(resolved)
                        if path in seen:
                            continue
                        seen.add(path)
                        sha = self._hash_prefix(resolved)
                        kind = self._classify_kind(resolved, ext)
                        ctime_ns = getattr(st, "st_ctime_ns", int(st.st_ctime * 1e9))
                        self._conn.execute(
                            """INSERT INTO files
                               (path, rel_path, size, mtime, sha256_prefix,
                                ext, kind, indexed_at, ctime_ns)
                               VALUES (?,?,?,?,?,?,?,?,?)""",
                            (path, rel, st.st_size, st.st_mtime, sha, ext,
                             kind, time.time(), ctime_ns))
                        content = self._index_text(resolved, kind, st.st_size)
                        if content:
                            self._conn.execute(
                                "INSERT INTO file_content(path, rel_path, content) "
                                "VALUES (?,?,?)", (path, rel, content))
                        count += 1
        log.info("workspace index rebuilt: %d files from %d roots", count, len(roots))
        return count

    # -- refresh (incremental) -------------------------------------------------
    def refresh(self, extensions: Optional[Sequence[str]] = None) -> int:
        """Update changed files only. Returns number of files updated."""
        exts = self._normalize_extensions(extensions)
        roots = self._roots()
        if not roots:
            return 0

        updated = 0
        seen: set[str] = set()
        inaccessible: List[Path] = []
        with self._lock:
            for root in roots:
                for resolved, rel, ext, st in self._walk_files(
                        root, exts, inaccessible):
                    path = str(resolved)
                    if path in seen:
                        continue
                    seen.add(path)
                    cur = self._conn.execute(
                        "SELECT mtime, size, ctime_ns FROM files WHERE path=?",
                        (path,)).fetchone()
                    if cur is None:
                        aliases = self._conn.execute(
                            "SELECT path FROM files WHERE rel_path=? AND ext=?",
                            (rel, ext)).fetchall()
                        for (alias,) in aliases:
                            try:
                                same_file = Path(alias).resolve(strict=False) == resolved
                            except (OSError, RuntimeError):
                                same_file = False
                            if same_file:
                                with self._conn:
                                    self._conn.execute(
                                        "DELETE FROM files WHERE path=?", (alias,))
                                    self._conn.execute(
                                        "DELETE FROM file_content WHERE path=?", (alias,))
                    ctime_ns = getattr(st, "st_ctime_ns", int(st.st_ctime * 1e9))
                    if (cur is None or cur[0] != st.st_mtime
                            or cur[1] != st.st_size or cur[2] != ctime_ns):
                        sha = self._hash_prefix(resolved)
                        kind = self._classify_kind(resolved, ext)
                        content = self._index_text(resolved, kind, st.st_size)
                        with self._conn:
                            self._conn.execute(
                                """INSERT OR REPLACE INTO files
                                   (path, rel_path, size, mtime, sha256_prefix,
                                    ext, kind, indexed_at, ctime_ns)
                                   VALUES (?,?,?,?,?,?,?,?,?)""",
                                (path, rel, st.st_size, st.st_mtime, sha, ext,
                                 kind, time.time(), ctime_ns))
                            self._conn.execute(
                                "DELETE FROM file_content WHERE path=?", (path,))
                            if content:
                                self._conn.execute(
                                    "INSERT INTO file_content(path, rel_path, content) "
                                    "VALUES (?,?,?)", (path, rel, content))
                        updated += 1
            stale: List[str] = []
            for root in roots:
                prefix = str(root) + os.sep
                rows = self._conn.execute(
                    "SELECT path, ext FROM files WHERE substr(path,1,?)=?",
                    (len(prefix), prefix)).fetchall()
                stale.extend(path for path, ext in rows
                             if ext in exts and path not in seen
                             and not any(
                                 Path(path) == blocked or blocked in Path(path).parents
                                 for blocked in inaccessible))
            if stale:
                with self._conn:
                    self._conn.executemany("DELETE FROM files WHERE path=?",
                                           ((path,) for path in stale))
                    self._conn.executemany("DELETE FROM file_content WHERE path=?",
                                           ((path,) for path in stale))
        if updated:
            log.debug("workspace index refreshed: %d files updated", updated)
        return updated

    # -- queries ---------------------------------------------------------------
    def get(self, path: str) -> Optional[IndexEntry]:
        try:
            path = str(Path(path).resolve(strict=False))
        except (OSError, RuntimeError):
            pass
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
            ext_filter = "." + q[4:].lower().lstrip(".")
            q = ""
        limit = self._bounded_limit(limit)
        with self._lock:
            if q:
                escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                like = f"%{escaped}%"
                rows = self._conn.execute(
                    "SELECT path, rel_path, size, mtime, sha256_prefix, ext, kind "
                    "FROM files WHERE lower(rel_path) LIKE ? ESCAPE '\\' "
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

    def search_content(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Search indexed text with FTS5; files larger than 2 MiB are skipped."""
        terms = list(dict.fromkeys(
            re.findall(r"[\w]+", query[:4096], flags=re.UNICODE)))
        if not terms:
            return []
        terms = terms[:_MAX_SEARCH_TERMS]
        match = " OR ".join(f'"{term}"' for term in terms)
        limit = self._bounded_limit(limit)
        with self._lock:
            rows = self._conn.execute(
                """SELECT path, rel_path,
                          snippet(file_content, 2, '[', ']', ' … ', 24),
                          bm25(file_content)
                   FROM file_content
                   WHERE file_content MATCH ?
                   ORDER BY bm25(file_content), rel_path
                   LIMIT ?""", (match, limit)).fetchall()
        return [{"path": row[0], "rel_path": row[1], "snippet": row[2],
                 "score": round(-float(row[3]), 6)} for row in rows]

    def grep(self, pattern: str, limit: int = 100,
             extensions: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        """Full-text grep over text files (naive line-by-line, no index).
        Returns list of {path, line_no, line}."""
        exts = self._normalize_extensions(extensions)
        limit = self._bounded_limit(limit)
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