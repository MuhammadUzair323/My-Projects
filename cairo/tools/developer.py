"""Developer utility tools: JSON/YAML formatting, log parsing, regex
testing, unified diffs and quick code metrics.

All functions operate on plain strings so the LLM can pipe file
contents straight through them. Everything is stdlib-only (YAML output
is a self-contained mini-dumper; YAML *input* is accepted when it is
also valid JSON, which covers the vast majority of config files).
"""
from __future__ import annotations

import ast
import difflib
import json
import re
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

# ---------------------------------------------------------------------------
# JSON / YAML
# ---------------------------------------------------------------------------

_MAX_FORMAT_CHARS = 200_000


def format_json(text: str, indent: int = 2) -> Dict[str, Any]:
    """Pretty-print JSON; reports parse errors with the offending position."""
    if not text or not text.strip():
        return {"error": "empty input"}
    if indent < 0 or indent > 8:
        return {"error": "indent must be between 0 and 8"}
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"error": f"invalid JSON: {exc.msg} (line {exc.lineno} col {exc.colno})"}
    out = json.dumps(obj, indent=indent, ensure_ascii=False, sort_keys=False)
    truncated = len(out) > _MAX_FORMAT_CHARS
    return {
        "output": out[:_MAX_FORMAT_CHARS] if truncated else out,
        "truncated": truncated,
        "pretty": True,
        "top_level_type": type(obj).__name__,
    }


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value)
    if s == "":
        return '""'
    special = set(':#{}[],&*!|>\'"%@`')
    if s.lower() in ("null", "true", "false", "yes", "no", "~") or \
            any(ch in special for ch in s) or s != s.strip() or \
            re.match(r"^[0-9.,+-]", s):
        return json.dumps(s, ensure_ascii=False)
    return s


def to_yaml(obj: Any, _indent: int = 0) -> str:
    """Minimal YAML 1.1-subset dumper (dicts, lists, scalars)."""
    pad = "  " * _indent
    if isinstance(obj, dict):
        if not obj:
            return f"{pad}{{}}"
        lines: List[str] = []
        for k, v in obj.items():
            key = _yaml_scalar(k) if not isinstance(k, str) or \
                re.search(r"[:#{}[\],&*?|>'\"%@]", k) else k
            if isinstance(v, dict) and v:
                lines.append(f"{pad}{key}:\n{to_yaml(v, _indent + 1)}")
            elif isinstance(v, list) and v:
                lines.append(f"{pad}{key}:\n{to_yaml(v, _indent + 1)}")
            elif isinstance(v, dict):
                lines.append(f"{pad}{key}: {{}}")
            elif isinstance(v, list):
                lines.append(f"{pad}{key}: []")
            else:
                lines.append(f"{pad}{key}: {_yaml_scalar(v)}")
        return "\n".join(lines)
    if isinstance(obj, list):
        if not obj:
            return f"{pad}[]"
        lines = []
        for item in obj:
            if isinstance(item, (dict, list)) and item:
                rendered = to_yaml(item, _indent + 1)
                first, _, rest = rendered.partition("\n")
                lines.append(f"{pad}- {first.strip()}\n{rest}" if rest
                             else f"{pad}- {first.strip()}")
            else:
                lines.append(f"{pad}- {_yaml_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{_yaml_scalar(obj)}"


def format_yaml(text: str) -> Dict[str, Any]:
    """Normalise config text to YAML.

    Accepts JSON (a YAML subset) directly. For non-JSON YAML it attempts
    a round-trip through a *flat* parser (nested dicts via indentation,
    scalar lists); anything richer returns a helpful error telling the
    user to hand the file to the model as text instead.
    """
    stripped = (text or "").strip()
    if not stripped:
        return {"error": "empty input"}
    try:
        obj = json.loads(stripped)
        return {"yaml": to_yaml(obj), "source": "json"}
    except (json.JSONDecodeError, ValueError):
        pass
    flat_obj, err = _parse_flat_yaml(stripped)
    if err:
        return {"error": err,
                "hint": "input is not JSON or flat YAML; return it verbatim"}
    return {"yaml": to_yaml(flat_obj), "source": "flat-yaml"}


def _parse_flat_yaml(text: str) -> Any:
    """Parse an indented flat YAML subset: nested dicts, scalar lists.

    Returns ``(obj, None)`` on success or ``(None, error)``.
    """
    lines = [ln for ln in text.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return None, "no YAML content found"

    def indent_of(s: str) -> int:
        return len(s) - len(s.lstrip(" "))

    def parse_block(idx: int, indent: int) -> Any:
        is_list = lines[idx].lstrip().startswith("- ")
        items: List[Any] = []
        result: Dict[str, Any] = {}
        i = idx
        while i < len(lines):
            ln = lines[i]
            cur = indent_of(ln)
            if cur < indent:
                break
            if cur > indent:
                return None, f"unexpected indent at line {i + 1}"
            body = ln.strip()
            if is_list:
                if not body.startswith("- "):
                    return None, f"expected list item at line {i + 1}"
                items.append(body[2:].strip())
                i += 1
            else:
                m = re.match(r"^([^:]+):\s*(.*)$", body)
                if not m:
                    return None, f"unparseable line {i + 1}: {body!r}"
                key, val = m.group(1).strip().strip('"\''), m.group(2).strip()
                if val == "" and i + 1 < len(lines) and \
                        indent_of(lines[i + 1]) > cur:
                    sub, err = parse_block(i + 1, indent_of(lines[i + 1]))
                    if err:
                        return None, err
                    result[key] = sub
                    while i + 1 < len(lines) and indent_of(lines[i + 1]) > cur:
                        i += 1
                    i += 1
                elif val.startswith("[") and val.endswith("]"):
                    inner = val[1:-1].strip()
                    result[key] = [x.strip().strip('"\'') for x in inner.split(",")] \
                        if inner else []
                else:
                    result[key] = _coerce_scalar(val)
                    i += 1
        return (items if is_list else result, i)

    obj, _ = parse_block(0, indent_of(lines[0]))
    return obj, None


def _coerce_scalar(val: str) -> Any:
    val = val.strip()
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        return val[1:-1]
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1]
    low = val.lower()
    if low in ("null", "~"):
        return None
    if low == "true":
        return True
    if low == "false":
        return False
    for cast in (int, float):
        try:
            return cast(val)
        except ValueError:
            continue
    return val



# ---------------------------------------------------------------------------
# Log parsing / regex / diff / metrics
# ---------------------------------------------------------------------------

_LOG_LEVELS = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL")


def parse_log(text: str, levels: Optional[List[str]] = None) -> Dict[str, Any]:
    """Summarise a log: counts per level, first/last error, time span."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return {"error": "empty log"}
    wanted = [lv.upper() for lv in (levels or _LOG_LEVELS)]
    counts: Dict[str, int] = {}
    samples: Dict[str, List[str]] = {}
    times: List[str] = []
    for ln in lines:
        for lv in wanted:
            if re.search(rf"\b{re.escape(lv)}\b", ln, re.IGNORECASE):
                counts[lv] = counts.get(lv, 0) + 1
                samples.setdefault(lv, [])
                if len(samples[lv]) < 5:
                    samples[lv].append(ln.strip()[:300])
                break
        m = re.search(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?|\d{2}:\d{2}:\d{2})", ln)
        if m:
            if len(times) < 2:
                times.append(m.group(1))
            else:
                times[1] = m.group(1)
    error_lines = samples.get("ERROR", []) + samples.get("FATAL", [])
    return {
        "total_lines": len(lines),
        "counts": counts,
        "first_error": error_lines[0] if error_lines else None,
        "last_error": error_lines[-1] if error_lines else None,
        "time_range": {"start": times[0] if times else None,
                       "end": times[-1] if times else None},
    }


def test_regex(pattern: str, text: str, flags: int = 0,
               limit: int = 20) -> Dict[str, Any]:
    """Compile a pattern and run it against text; report matches + groups."""
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        return {"error": f"invalid regex: {exc}"}
    found = []
    for m in rx.finditer(text or ""):
        found.append({
            "match": m.group(0)[:200],
            "start": m.start(),
            "end": m.end(),
            "groups": m.groups(),
            "named_groups": m.groupdict() if m.re.groups else {},
        })
        if len(found) >= limit:
            break
    return {"pattern": pattern, "matches": found,
            "truncated": len(list(rx.finditer(text or ""))) > len(found)}


def unified_diff(old: str, new: str,
                 a_label: str = "a", b_label: str = "b",
                 context: int = 3) -> Dict[str, Any]:
    """Produce a unified diff between two text blobs."""
    old_lines = (old or "").splitlines(keepends=True)
    new_lines = (new or "").splitlines(keepends=True)
    if not old_lines and not new_lines:
        return {"error": "both inputs empty"}
    diff = difflib.unified_diff(old_lines, new_lines,
                                fromfile=a_label or "a",
                                tofile=b_label or "b",
                                n=max(0, context))
    out = "".join(diff)
    added = sum(1 for ln in out.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in out.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    hunks = sum(1 for ln in out.splitlines() if ln.startswith("@@"))
    return {
        "diff": out,
        "changed": out != "",
        "hunks": hunks,
        "lines_added": added,
        "lines_removed": removed,
    }



def code_metrics(code: str, language: str = "python") -> Dict[str, Any]:
    """Quick LOC / complexity / style metrics for a single source file.

    Python analysis uses the ``ast`` module for accurate function &
    class counts; other languages get regex heuristics.
    """
    if not code or not code.strip():
        return {"error": "empty source"}
    lines = code.splitlines()
    total = len(lines)
    blanks = sum(1 for ln in lines if not ln.strip())
    comments = 0
    for ln in lines:
        s = ln.strip()
        if s.startswith(("#", "//", "*", "/*", "<!--")):
            comments += 1
    code_lines = total - blanks - comments
    max_len = max((len(ln) for ln in lines), default=0)
    overlong = sum(1 for ln in lines if len(ln) > 120)
    todos = sum(1 for ln in lines if re.search(r"\b(TODO|FIXME|HACK|XXX)\b", ln))

    lang = (language or "python").lower()
    functions = classes = 0
    if lang in ("python", "py"):
        try:
            tree = ast.parse(code)
            functions = sum(1 for n in ast.walk(tree)
                            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
            classes = sum(1 for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
        except SyntaxError:
            functions = classes = -1
        branches = sum(1 for n in ast.walk(ast.parse(code, mode="exec"))
                       if isinstance(n, (ast.If, ast.For, ast.While,
                                          ast.With, ast.ExceptHandler,
                                          ast.BoolOp)))
    else:
        func_re = r"\b(?:function|def|func|fn|procedure|sub)\b"
        functions = len(re.findall(func_re, code))
        branches = len(re.findall(r"\b(?:if|else|for|while|case|switch|catch|try)\b", code))

    return {
        "language": lang,
        "loc_total": total,
        "loc_code": code_lines,
        "loc_blank": blanks,
        "loc_comment": comments,
        "max_line_length": max_len,
        "lines_over_120": overlong,
        "functions": functions,
        "classes": classes,
        "branch_points": branches,
        "todo_markers": todos,
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry, config: Optional[Config] = None) -> None:
    registry.register(ToolSpec(
        name="dev.format_json",
        description="Pretty-print a JSON string; reports parse errors with "
                    "line/column when invalid.",
        parameters={"text": "str", "indent": "int"},
        fn=lambda text, indent=2: format_json(text, indent),
        local_only=True, timeout_s=5.0))
    registry.register(ToolSpec(
        name="dev.format_yaml",
        description="Normalise JSON or flat-YAML config text to clean YAML.",
        parameters={"text": "str"},
        fn=format_yaml, local_only=True, timeout_s=5.0))
    registry.register(ToolSpec(
        name="dev.parse_log",
        description="Summarise a log: per-level counts, first/last error, "
                    "time span.",
        parameters={"text": "str", "levels": "list"},
        fn=lambda text, levels=None: parse_log(text, levels),
        local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="dev.test_regex",
        description="Compile a regex and show matches, groups and named "
                    "groups against sample text.",
        parameters={"pattern": "str", "text": "str", "flags": "int"},
        fn=lambda pattern, text, flags=0: test_regex(pattern, text, flags),
        local_only=True, timeout_s=5.0))
    registry.register(ToolSpec(
        name="dev.unified_diff",
        description="Unified diff between two text blobs with hunk/line "
                    "change counts.",
        parameters={"old": "str", "new": "str", "a_label": "str",
                    "b_label": "str"},
        fn=lambda old, new, a_label="a", b_label="b": \
            unified_diff(old, new, a_label, b_label),
        local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="dev.code_metrics",
        description="LOC, comment/blank counts, function/class counts, "
                    "branch points and TODO markers for a source file.",
        parameters={"code": "str", "language": "str"},
        fn=lambda code, language="python": code_metrics(code, language),
        local_only=True, timeout_s=10.0))


__all__ = [
    "format_json", "format_yaml", "to_yaml", "parse_log", "test_regex",
    "unified_diff", "code_metrics", "register",
]
