"""Text processing tools — regex, log analysis, CSV, JSON path.

All tools are local-only, stateless, and sandbox-free (they operate on
string payloads passed by the caller). Useful for data wrangling in
the HUD or as one-shot LLM tool calls.
"""
from __future__ import annotations

import csv
import json
import logging
import re
from io import StringIO
from typing import Any, Dict, List, Optional

from ..core.orchestrator import ToolRegistry, ToolSpec

log = logging.getLogger("cairo.tools.text")


def tool_regex_explore(pattern: str, text: str, flags: int = 0,
                       max_matches: int = 100) -> Dict[str, Any]:
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        return {"ok": False, "error": f"invalid regex: {exc}"}
    matches = []
    for m in rx.finditer(text):
        matches.append({
            "match": m.group(0),
            "groups": m.groups(),
            "groupdict": m.groupdict(),
            "span": m.span(),
        })
        if len(matches) >= max_matches:
            break
    return {"ok": True, "pattern": pattern, "count": len(matches), "matches": matches}


def tool_regex_replace(pattern: str, repl: str, text: str,
                       flags: int = 0, count: int = 0) -> Dict[str, Any]:
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        return {"ok": False, "error": f"invalid regex: {exc}"}
    new_text, n = rx.subn(repl, text, count=count)
    return {"ok": True, "result": new_text, "replacements": n}


def tool_log_analyze(text: str, level_pattern: str = r"(ERROR|WARN|INFO|DEBUG)") -> Dict[str, Any]:
    lines = text.splitlines()
    rx_level = re.compile(level_pattern)
    counts: Dict[str, int] = {}
    errors: List[str] = []
    for line in lines:
        m = rx_level.search(line)
        if m:
            lvl = m.group(1).upper()
            counts[lvl] = counts.get(lvl, 0) + 1
            if lvl in ("ERROR", "WARN"):
                errors.append(line[:200])
    return {"ok": True, "total_lines": len(lines), "levels": counts,
            "recent_errors": errors[-20:], "tail": "\n".join(lines[-30:])}


def tool_csv_transform(csv_text: str, operations: List[Dict[str, Any]]) -> Dict[str, Any]:
    try:
        reader = csv.DictReader(StringIO(csv_text))
        rows = list(reader)
    except Exception as exc:
        return {"ok": False, "error": f"csv parse failed: {exc}"}

    for op in operations:
        typ = op.get("type")
        if typ == "filter":
            col = op["column"]
            val = op["value"]
            if op.get("op") == "eq":
                rows = [r for r in rows if r.get(col) == val]
            elif op.get("op") == "ne":
                rows = [r for r in rows if r.get(col) != val]
            elif op.get("op") == "contains":
                rows = [r for r in rows if val in r.get(col, "")]
        elif typ == "project":
            cols = op["columns"]
            rows = [{c: r.get(c, "") for c in cols} for r in rows]
        elif typ == "sort":
            col = op["column"]
            rev = op.get("reverse", False)
            rows.sort(key=lambda r: r.get(col, ""), reverse=rev)
        elif typ == "aggregate":
            group = op["group"]
            sum_col = op["sum"]
            agg: Dict[str, float] = {}
            for r in rows:
                k = r.get(group, "")
                try:
                    v = float(r.get(sum_col, 0))
                except ValueError:
                    v = 0.0
                agg[k] = agg.get(k, 0.0) + v
            rows = [{"group": k, "sum": v} for k, v in agg.items()]

    out = StringIO()
    if rows:
        writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return {"ok": True, "rows": len(rows), "csv": out.getvalue()}


def tool_json_path(json_text: str, path: str) -> Dict[str, Any]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid json: {exc}"}
    cur: Any = data
    for part in path.lstrip("$.").split("."):
        if "[" in part and part.endswith("]"):
            key, idx = part.split("[", 1)
            idx = int(idx.rstrip("]"))
            cur = cur.get(key, {}) if isinstance(cur, dict) else cur
            cur = cur[idx] if isinstance(cur, list) and 0 <= idx < len(cur) else None
        else:
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur is None:
            break
    return {"ok": True, "value": cur}


def tool_json_diff(json_a: str, json_b: str) -> Dict[str, Any]:
    try:
        a = json.loads(json_a)
        b = json.loads(json_b)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid json: {exc}"}
    if not isinstance(a, dict) or not isinstance(b, dict):
        return {"ok": False, "error": "both inputs must be JSON objects"}
    keys = set(a) | set(b)
    added = [k for k in keys if k in b and k not in a]
    removed = [k for k in keys if k in a and k not in b]
    changed = [k for k in keys if k in a and k in b and a[k] != b[k]]
    return {"ok": True, "added": added, "removed": removed, "changed": changed}


def register(reg: ToolRegistry) -> None:
    reg.register(ToolSpec(
        name="regex_explore",
        description="Find all regex matches with groups and spans.",
        parameters={"pattern": "string", "text": "string", "flags": "integer", "max_matches": "integer"},
        fn=tool_regex_explore,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="regex_replace",
        description="Replace regex matches in text.",
        parameters={"pattern": "string", "repl": "string", "text": "string", "flags": "integer", "count": "integer"},
        fn=tool_regex_replace,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="log_analyze",
        description="Count log levels, extract errors, return tail.",
        parameters={"text": "string", "level_pattern": "string"},
        fn=tool_log_analyze,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="csv_transform",
        description="CSV pipeline: filter, project, sort, aggregate.",
        parameters={"csv_text": "string", "operations": "array"},
        fn=tool_csv_transform,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="json_path",
        description="Extract value from JSON using a simple path.",
        parameters={"json_text": "string", "path": "string"},
        fn=tool_json_path,
        local_only=True,
    ))
    reg.register(ToolSpec(
        name="json_diff",
        description="Shallow structural diff between two JSON objects.",
        parameters={"json_a": "string", "json_b": "string"},
        fn=tool_json_diff,
        local_only=True,
    ))


__all__ = ["register", "tool_regex_explore", "tool_regex_replace", "tool_log_analyze",
           "tool_csv_transform", "tool_json_path", "tool_json_diff"]