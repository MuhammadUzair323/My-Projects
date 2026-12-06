"""Sandboxed file tools: list, read, write, search within the workspace.

Every path is resolved and checked against the allowed roots
(``workspace_sandbox`` + ``workspace_extra_dirs``) so a tool call can
never escape the sandbox, even via ``..`` or a drive-relative trick.
Writes are capped in size; the confirm-before-destructive-action rule
lives in the orchestrator/HUD layer, not here.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

MAX_READ_BYTES = 512 * 1024
MAX_WRITE_BYTES = 256 * 1024


class SandboxError(Exception):
    """Raised when a path would leave the workspace sandbox."""


def _allowed_roots(config: Config) -> List[Path]:
    roots = [Path(config.workspace_sandbox)]
    for extra in config.workspace_extra_dirs:
        roots.append(Path(extra))
    return [r.resolve() for r in roots]


def resolve_sandboxed(path: str, config: Config,
                      must_exist: bool = True) -> Path:
    """Resolve *path* and prove it is inside an allowed root."""
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = Path(config.workspace_sandbox) / candidate
    target = candidate.resolve()
    for root in _allowed_roots(config):
        try:
            target.relative_to(root)
        except ValueError:
            continue
        if not must_exist:
            target.mkdir(parents=True, exist_ok=True)
        return target
    raise SandboxError(f"path escapes workspace sandbox: {path}")


def list_dir(path: str, config: Optional[Config] = None) -> Dict[str, Any]:
    cfg = config or get_config()
    target = resolve_sandboxed(path, cfg)
    if not target.is_dir():
        return {"error": f"not a directory: {path}"}
    entries: List[Dict[str, Any]] = []
    for child in sorted(target.iterdir()):
        entries.append({"name": child.name,
                        "type": "dir" if child.is_dir() else "file",
                        "size": None if child.is_dir()
                        else child.stat().st_size})
    return {"path": str(target), "entries": entries[:200]}


def read_file(path: str, config: Optional[Config] = None,
              max_bytes: int = MAX_READ_BYTES) -> Dict[str, Any]:
    cfg = config or get_config()
    target = resolve_sandboxed(path, cfg)
    data = target.read_bytes()
    if len(data) > max_bytes:
        return {"path": str(target), "truncated": True,
                "size": len(data),
                "content": data[:max_bytes].decode("utf-8", "replace")}
    return {"path": str(target), "truncated": False,
            "size": len(data),
            "content": data.decode("utf-8", "replace")}


def write_file(path: str, content: str,
               config: Optional[Config] = None) -> Dict[str, Any]:
    cfg = config or get_config()
    target = resolve_sandboxed(path, cfg, must_exist=False)
    data = content.encode("utf-8")
    if len(data) > MAX_WRITE_BYTES:
        return {"error": f"content too large ({len(data)} bytes > "
                          f"{MAX_WRITE_BYTES})", "path": str(target)}
    target.write_bytes(data)
    return {"path": str(target), "written": len(data)}


def search(query: str, path: str = "",
           config: Optional[Config] = None,
           limit: int = 20) -> Dict[str, Any]:
    """Case-insensitive substring search over sandboxed text files."""
    cfg = config or get_config()
    base = resolve_sandboxed(path or ".", cfg)
    hits: List[Dict[str, Any]] = []
    needle = query.lower()
    for file_path in base.rglob("*"):
        if not file_path.is_file():
            continue
        try:
            text = file_path.read_text(encoding="utf-8",
                                       errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if needle in line.lower():
                hits.append({"path": str(file_path), "line": lineno,
                             "text": line.strip()[:200]})
                if len(hits) >= limit:
                    return {"query": query, "hits": hits,
                            "truncated": True}
    return {"query": query, "hits": hits, "truncated": False}


def _safe(fn: Callable[..., Dict[str, Any]], *args: Any,
          **kwargs: Any) -> Dict[str, Any]:
    """Run a file operation and convert sandbox/OS failures into a
    model-readable error dict instead of an exception."""
    try:
        return fn(*args, **kwargs)
    except SandboxError as exc:
        return {"error": str(exc)}
    except OSError as exc:
        return {"error": f"file operation failed: {exc}"}


def register(registry: ToolRegistry, config: Optional[Config] = None) -> None:
    cfg = config or get_config()
    registry.register(ToolSpec(
        name="files.list",
        description="List a directory inside the workspace sandbox.",
        parameters={"path": "str"},
        fn=lambda path: _safe(list_dir, path, cfg),
        local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="files.read",
        description="Read a text file inside the workspace sandbox "
                    "(first 512 KB, truncated flag when cut).",
        parameters={"path": "str"},
        fn=lambda path: _safe(read_file, path, cfg),
        local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="files.write",
        description="Write/overwrite a text file inside the workspace "
                    "sandbox. Destructive; the assistant must confirm "
                    "before calling this.",
        parameters={"path": "str", "content": "str"},
        fn=lambda path, content: _safe(write_file, path, content, cfg),
        local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="files.search",
        description="Case-insensitive text search across sandboxed files; "
                    "returns matching lines with file and line number.",
        parameters={"query": "str", "path": "str"},
        fn=lambda query, path="": _safe(search, query, path, cfg),
        local_only=True, timeout_s=20.0))
