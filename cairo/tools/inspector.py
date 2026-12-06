"""Sandboxed file inspection tools — preview, diff, grep, tree, hash.

All operations are confined to the configured workspace sandbox roots
(``workspace_sandbox`` + ``workspace_extra_dirs`` from config). Path
traversal attempts are rejected with a clear error. Every tool returns
structured data suitable for the HUD and for LLM tool calls.
"""
from __future__ import annotations

import difflib
import hashlib
import logging
import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

log = logging.getLogger("cairo.tools.inspector")

_MAX_READ_BYTES = 1_048_576
_MAX_LINES = 200


def _resolve_safe_path(path: str, config: Optional[Config] = None) -> Path:
    cfg = config or get_config()
    roots = [Path(cfg.workspace_sandbox).resolve()]
    for extra in cfg.workspace_extra_dirs:
        roots.append(Path(extra).resolve())
    requested = Path(path)
    if not requested.is_absolute():
        for root in roots:
            candidate = (root / requested).resolve()
            try:
                candidate.relative_to(root)
                return candidate
            except ValueError:
                continue
        raise ValueError(f"path {path!r} not found in any workspace root")
    else:
        requested = requested.resolve()
        for root in roots:
            try:
                requested.relative_to(root)
                return requested
            except ValueError:
                continue
        raise ValueError(f"absolute path {path!r} escapes workspace sandbox")


def _file_kind(path: Path) -> str:
    try:
        with path.open("rb") as f:
            f.read(512).decode("utf-8")
        return "text"
    except Exception:
        return "binary"


def tool_file_preview(path: str, lines: int = 50,
                      config: Optional[Config] = None) -> Dict[str, Any]:
    if lines > _MAX_LINES:
        lines = _MAX_LINES
    fp = _resolve_safe_path(path, config)
    if not fp.is_file():
        return {"ok": False, "error": "not a file"}
    kind = _file_kind(fp)
    if kind == "binary":
        st = fp.stat()
        return {"ok": True, "path": str(fp), "kind": "binary",
                "size": st.st_size, "preview": "[binary file]"}
    try:
        content = fp.read_text(encoding="utf-8", errors="replace")
        preview_lines = content.splitlines()[:lines]
        return {"ok": True, "path": str(fp), "kind": "text",
                "lines": len(preview_lines), "preview": "\n".join(preview_lines)}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}


def tool_file_tail(path: str, lines: int = 50,
                   config: Optional[Config] = None) -> Dict[str, Any]:
    if lines > _MAX_LINES:
        lines = _MAX_LINES
    fp = _resolve_safe_path(path, config)
    if not fp.is_file():
        return {"ok": False, "error": "not a file"}
    kind = _file_kind(fp)
    if kind == "binary":
        return {"ok": True, "path": str(fp), "kind": "binary", "tail": "[binary file]"}
    try:
        content = fp.read_text(encoding="utf-8", errors="replace")
        tail_lines = content.splitlines()[-lines:]
        return {"ok": True, "path": str(fp), "kind": "text",
                "lines": len(tail_lines), "tail": "\n".join(tail_lines)}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}


def tool_file_diff(path_a: str, path_b: str,
                   context: int = 3,
                   config: Optional[Config] = None) -> Dict[str, Any]:
    fp_a = _resolve_safe_path(path_a, config)
    fp_b = _resolve_safe_path(path_b, config)
    if not fp_a.is_file() or not fp_b.is_file():
        return {"ok": False, "error": "both paths must be files"}
    try:
        text_a = fp_a.read_text(encoding="utf-8", errors="replace").splitlines()
        text_b = fp_b.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    diff = list(difflib.unified_diff(text_a, text_b,
                                     fromfile=str(fp_a), tofile=str(fp_b),
                                     lineterm="", n=context))
    return {"ok": True, "from": str(fp_a), "to": str(fp_b),
            "hunks": len(diff), "diff": "\n".join(diff)}


def tool_file_grep(path: str, pattern: str, case_insensitive: bool = True,
                   max_matches: int = 50, config: Optional[Config] = None) -> Dict[str, Any]:
    fp = _resolve_safe_path(path, config)
    if not fp.is_file():
        return {"ok": False, "error": "not a file"}
    kind = _file_kind(fp)
    if kind == "binary":
        return {"ok": True, "path": str(fp), "matches": [], "note": "binary file skipped"}
    flags = re.IGNORECASE if case_insensitive else 0
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        return {"ok": False, "error": f"invalid regex: {exc}"}
    matches: List[Dict[str, Any]] = []
    try:
        with fp.open("r", encoding="utf-8", errors="ignore") as f:
            for i, line in enumerate(f, 1):
                if rx.search(line):
                    matches.append({"line_no": i, "line": line.rstrip("\n")})
                    if len(matches) >= max_matches:
                        break
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "path": str(fp), "matches": matches, "count": len(matches)}


def tool_file_tree(root: str = "", depth: int = 3,
                   include_hidden: bool = False,
                   config: Optional[Config] = None) -> Dict[str, Any]:
    fp = _resolve_safe_path(root or ".", config)
    if not fp.is_dir():
        return {"ok": False, "error": "not a directory"}

    def walk(dir_path: Path, current_depth: int) -> Dict[str, Any]:
        if current_depth > depth:
            return {"_truncated": True}
        node: Dict[str, Any] = {}
        try:
            for entry in sorted(dir_path.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
                if not include_hidden and entry.name.startswith("."):
                    continue
                if entry.is_dir():
                    node[entry.name] = walk(entry, current_depth + 1)
                else:
                    st = entry.stat()
                    node[entry.name] = {"size": st.st_size, "mtime": st.st_mtime}
        except OSError:
            node["_error"] = "permission denied"
        return node

    return {"ok": True, "root": str(fp), "tree": walk(fp, 1)}


def tool_file_hash(path: str, algorithm: str = "sha256",
                   config: Optional[Config] = None) -> Dict[str, Any]:
    fp = _resolve_safe_path(path, config)
    if not fp.is_file():
        return {"ok": False, "error": "not a file"}
    try:
        h = hashlib.new(algorithm)
        with fp.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return {"ok": True, "path": str(fp), "algorithm": algorithm, "hash": h.hexdigest()}
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def tool_file_stats(path: str, config: Optional[Config] = None) -> Dict[str, Any]:
    fp = _resolve_safe_path(path, config)
    try:
        st = fp.stat()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "path": str(fp),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "ctime": st.st_ctime,
            "mode": oct(stat.S_IMODE(st.st_mode)),
            "is_file": fp.is_file(),
            "is_dir": fp.is_dir(),
            "is_symlink": fp.is_symlink(),
            "kind": _file_kind(fp) if fp.is_file() else "directory"}


def register(reg: ToolRegistry) -> None:
    reg.register(ToolSpec(
        name="file_preview",
        description="Preview first N lines of a text file (or metadata for binary).",
        parameters={"path": "string", "lines": "integer"},
        fn=tool_file_preview,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="file_tail",
        description="Return last N lines of a text file.",
        parameters={"path": "string", "lines": "integer"},
        fn=tool_file_tail,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="file_diff",
        description="Unified diff between two files.",
        parameters={"path_a": "string", "path_b": "string", "context": "integer"},
        fn=tool_file_diff,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="file_grep",
        description="Regex search within a single file.",
        parameters={"path": "string", "pattern": "string",
                    "case_insensitive": "boolean", "max_matches": "integer"},
        fn=tool_file_grep,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="file_tree",
        description="Directory tree up to depth N as nested JSON.",
        parameters={"root": "string", "depth": "integer", "include_hidden": "boolean"},
        fn=tool_file_tree,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="file_hash",
        description="SHA-256 (or sha1/md5) hash of a file.",
        parameters={"path": "string", "algorithm": "string"},
        fn=tool_file_hash,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="file_stats",
        description="File metadata (size, mtime, mode, kind).",
        parameters={"path": "string"},
        fn=tool_file_stats,
        local_only=True,
    ))


__all__ = ["register", "tool_file_preview", "tool_file_tail", "tool_file_diff",
           "tool_file_grep", "tool_file_tree", "tool_file_hash", "tool_file_stats"]