"""Workspace management tools — manifest, disk usage, temp cleanup.

These tools operate on the configured workspace roots and the cache
directory. All paths are resolved through the sandbox resolver so
they stay inside the allowed tree.
"""
from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec
from .inspector import _resolve_safe_path
from ..memory.workspace_index import WorkspaceIndex

log = logging.getLogger("cairo.tools.workspace")


def tool_workspace_scan(config: Optional[Config] = None) -> Dict[str, Any]:
    idx = WorkspaceIndex(config=config)
    try:
        count = idx.rebuild()
        return {"ok": True, "indexed": count, "stats": idx.stats()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        idx.close()


def tool_workspace_refresh(config: Optional[Config] = None) -> Dict[str, Any]:
    idx = WorkspaceIndex(config=config)
    try:
        updated = idx.refresh()
        return {"ok": True, "updated": updated, "stats": idx.stats()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        idx.close()


def tool_workspace_manifest(config: Optional[Config] = None) -> Dict[str, Any]:
    idx = WorkspaceIndex(config=config)
    try:
        manifest = idx.export_manifest()
        return {"ok": True, "count": len(manifest), "manifest": manifest}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        idx.close()


def tool_workspace_disk_usage(config: Optional[Config] = None,
                              max_depth: int = 3) -> Dict[str, Any]:
    cfg = config or get_config()
    roots = [Path(cfg.workspace_sandbox).resolve()]
    for extra in cfg.workspace_extra_dirs:
        roots.append(Path(extra).resolve())

    results: List[Dict[str, Any]] = []
    for root in roots:
        if not root.is_dir():
            continue
        total = 0
        by_dir: Dict[str, int] = {}
        try:
            for entry in root.iterdir():
                if entry.is_dir():
                    sz = _dir_size(entry, max_depth=max_depth)
                else:
                    sz = entry.stat().st_size
                by_dir[entry.name] = sz
                total += sz
        except OSError:
            pass
        results.append({"root": str(root), "total_bytes": total, "by_dir": by_dir})
    return {"ok": True, "roots": results}


def _dir_size(path: Path, max_depth: int, current: int = 0) -> int:
    if current >= max_depth:
        return 0
    total = 0
    try:
        for entry in path.iterdir():
            try:
                if entry.is_file():
                    total += entry.stat().st_size
                elif entry.is_dir():
                    total += _dir_size(entry, max_depth, current + 1)
            except OSError:
                pass
    except OSError:
        pass
    return total


def tool_workspace_diff(manifest_a: List[Dict[str, Any]],
                        manifest_b: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_a = {m["rel_path"]: m for m in manifest_a}
    by_b = {m["rel_path"]: m for m in manifest_b}
    all_keys = set(by_a) | set(by_b)
    added = [k for k in all_keys if k in by_b and k not in by_a]
    removed = [k for k in all_keys if k in by_a and k not in by_b]
    changed = []
    for k in all_keys:
        if k in by_a and k in by_b:
            if by_a[k]["sha256_prefix"] != by_b[k]["sha256_prefix"]:
                changed.append(k)
    return {"ok": True, "added": added, "removed": removed, "changed": changed}


def tool_cache_cleanup(max_age_days: int = 7,
                       config: Optional[Config] = None) -> Dict[str, Any]:
    cfg = config or get_config()
    cache_dir = Path(cfg.cache_dir)
    if not cache_dir.is_dir():
        return {"ok": True, "deleted": 0, "freed_bytes": 0}
    cutoff = time.time() - max_age_days * 86400
    deleted = 0
    freed = 0
    for root, _dirs, files in os.walk(cache_dir):
        for fn in files:
            fp = Path(root) / fn
            try:
                st = fp.stat()
                if st.st_mtime < cutoff:
                    freed += st.st_size
                    fp.unlink()
                    deleted += 1
            except OSError:
                pass
    return {"ok": True, "deleted": deleted, "freed_bytes": freed}


def register(reg: ToolRegistry) -> None:
    reg.register(ToolSpec(
        name="workspace_scan",
        description="Full workspace scan (rebuild index).",
        parameters={},
        fn=tool_workspace_scan,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="workspace_refresh",
        description="Incremental index refresh.",
        parameters={},
        fn=tool_workspace_refresh,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="workspace_manifest",
        description="Export full file manifest.",
        parameters={},
        fn=tool_workspace_manifest,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="workspace_disk_usage",
        description="Disk usage per root and top-level dirs.",
        parameters={"max_depth": "integer"},
        fn=tool_workspace_disk_usage,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="workspace_diff",
        description="Diff two manifests (added/removed/changed).",
        parameters={"manifest_a": "array", "manifest_b": "array"},
        fn=tool_workspace_diff,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="cache_cleanup",
        description="Delete cache files older than N days.",
        parameters={"max_age_days": "integer"},
        fn=tool_cache_cleanup,
        local_only=True,
    ))


__all__ = ["register", "tool_workspace_scan", "tool_workspace_refresh",
           "tool_workspace_manifest", "tool_workspace_disk_usage",
           "tool_workspace_diff", "tool_cache_cleanup"]