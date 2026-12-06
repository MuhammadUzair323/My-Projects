"""Report & digest generation for conversations, telemetry, audit and
routine data.

``ReportGenerator`` normalises each data kind into flat row dicts with a
stable column set, then renders them as Markdown, HTML, JSON, CSV or
plain text. A ``digest`` method produces compact per-kind statistics so
the HUD can show one-screen summaries before opening the full report.

Everything is stdlib-only; HTML output inlines a tiny stylesheet so a
single .html file is self-contained.
"""
from __future__ import annotations

import csv
import html
import io
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

_TRUNC = 160


def _ts(epoch: Any) -> str:
    """Render an epoch (or ISO string) as a compact UTC timestamp."""
    if isinstance(epoch, (int, float)):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(float(epoch)))
    return str(epoch)[:19]


def _snip(text: Any, limit: int = _TRUNC) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[:limit - 1] + "\u2026"


# ---------------------------------------------------------------------------
# Column specs per kind — (header, key-getter)
# ---------------------------------------------------------------------------

SPEC_CONVERSATION: Sequence[Any] = (
    ("Time", lambda r: _ts(r.get("created_at", r.get("ts", "")))),
    ("Role", lambda r: r.get("role", "?")),
    ("Content", lambda r: _snip(r.get("content", ""))),
)

SPEC_TELEMETRY: Sequence[Any] = (
    ("Time", lambda r: _ts(r.get("ts", r.get("timestamp", "")))),
    ("Event", lambda r: r.get("name", r.get("event", "?"))),
    ("Status", lambda r: r.get("status", "ok")),
    ("ms", lambda r: r.get("duration_ms", "")),
    ("Payload", lambda r: _snip(json.dumps(r.get("payload", {}),
                                              default=str))),
)

SPEC_AUDIT: Sequence[Any] = (
    ("Time", lambda r: _ts(r.get("ts", r.get("timestamp", "")))),
    ("Actor", lambda r: r.get("actor", "?")),
    ("Action", lambda r: r.get("action", "?")),
    ("Resource", lambda r: _snip(r.get("resource", ""), 40)),
    ("Severity", lambda r: r.get("severity", "info")),
    ("Status", lambda r: r.get("status", "success")),
)

SPEC_ROUTINE: Sequence[Any] = (
    ("Routine", lambda r: r.get("title", "?")),
    ("Category", lambda r: r.get("category", "")),
    ("Frequency", lambda r: r.get("frequency", "")),
    ("Completions 7d", lambda r: r.get("completions", 0)),
    ("Avg rating", lambda r: r.get("avg_rating", "")),
    ("Streak", lambda r: r.get("current_streak", "")),
)

_KIND_SPECS: Dict[str, Sequence[Any]] = {
    "conversation": SPEC_CONVERSATION,
    "telemetry": SPEC_TELEMETRY,
    "audit": SPEC_AUDIT,
    "routine": SPEC_ROUTINE,
}


class ReportGenerator:
    """Render normalised row data into report documents."""

    FORMATS = ("markdown", "html", "json", "csv", "text")
    KINDS = tuple(_KIND_SPECS)

    def __init__(self, data_dir: Optional[str] = None,
                 config: Optional[Config] = None):
        cfg = config or get_config()
        self.data_dir = Path(data_dir or getattr(cfg, "data_dir",
                                                 cfg.db_path))

    # -- normalisation --------------------------------------------------------
    @staticmethod
    def normalize(kind: str, rows: Any) -> List[Dict[str, Any]]:
        """Accept raw lists or store objects and return flat dict rows."""
        if not kind in _KIND_SPECS:
            raise ValueError(f"unknown report kind: {kind}")
        if isinstance(rows, dict):
            # routine export_report() shape
            if kind == "routine":
                out: List[Dict[str, Any]] = []
                by_id = {r["id"]: r for r in rows.get("routines", [])}
                for w in rows.get("weekly", []):
                    merged = dict(by_id.get(w["routine_id"], {}))
                    merged.update(w)
                    out.append(merged)
                return out
            return [rows]
        raw = list(rows or [])
        if kind == "conversation":
            out = []
            for r in raw:
                if hasattr(r, "role"):
                    out.append({"role": r.role,
                                "content": r.content,
                                "created_at": getattr(r, "created_at",
                                                     r.id)})
                else:
                    out.append({"role": r.get("role", "?"),
                                "content": r.get("content", ""),
                                "created_at": r.get("created_at",
                                                   r.get("ts", ""))})
            return out
        if kind == "audit":
            out = []
            for r in raw:
                if hasattr(r, "to_dict"):
                    out.append(r.to_dict())
                else:
                    out.append(dict(r))
            return out
        if kind == "telemetry":
            out = []
            for r in raw:
                if hasattr(r, "name") and hasattr(r, "ts"):
                    out.append({"ts": r.ts, "name": r.name,
                                "status": getattr(r, "status", "ok"),
                                "duration_ms": getattr(r, "duration_ms", None),
                                "payload": getattr(r, "payload", {})})
                else:
                    out.append(dict(r))
            return out
        return [dict(r) for r in raw]


    # -- renderers ---------------------------------------------------------------
    @staticmethod
    def _cells(rows: List[Dict[str, Any]], spec: Sequence[Any]) -> List[List[str]]:
        out: List[List[str]] = []
        for row in rows:
            out.append([str(getter(row)) for _, getter in spec])
        return out

    @staticmethod
    def _to_markdown(rows: List[Dict[str, Any]], spec: Sequence[Any],
                     title: str) -> str:
        headers = [h for h, _ in spec]
        cells = ReportGenerator._cells(rows, spec)
        lines = [f"# {title}", ""]
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("|" + "|".join("---" for _ in headers) + "|")
        for c in cells:
            lines.append("| " + " | ".join(
                v.replace("|", "\\|") for v in c) + " |")
        return "\n".join(lines)

    @staticmethod
    def _to_html(rows: List[Dict[str, Any]], spec: Sequence[Any],
                 title: str) -> str:
        headers = [h for h, _ in spec]
        cells = ReportGenerator._cells(rows, spec)
        esc = html.escape
        ths = "".join(f"<th>{esc(h)}</th>" for h in headers)
        trs = []
        for c in cells:
            tds = "".join(f"<td>{esc(v)}</td>" for v in c)
            trs.append(f"<tr>{tds}</tr>")
        return (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<title>{esc(title)}</title><style>"
            "body{font-family:system-ui,sans-serif;margin:2rem;color:#1f2933}"
            "table{border-collapse:collapse;width:100%;font-size:14px}"
            "th,td{border:1px solid #d4d9e0;padding:6px 10px;text-align:left}"
            "th{background:#32383f;color:#fff}"
            "tr:nth-child(even){background:#f5f6f7}"
            "td:nth-child(1),td:nth-child(2){white-space:nowrap}"
            "</style></head><body><h1>"
            f"{esc(title)}</h1><table><thead><tr>{ths}</tr></thead>"
            f"<tbody>{''.join(trs)}</tbody></table></body></html>")

    @staticmethod
    def _to_csv(rows: List[Dict[str, Any]], spec: Sequence[Any],
                title: str = "") -> str:
        headers = [h for h, _ in spec]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        for c in ReportGenerator._cells(rows, spec):
            writer.writerow(c)
        return buf.getvalue()

    @staticmethod
    def _to_text(rows: List[Dict[str, Any]], spec: Sequence[Any],
                 title: str) -> str:
        headers = [h for h, _ in spec]
        cells = ReportGenerator._cells(rows, spec)
        widths = [len(h) for h in headers]
        for c in cells:
            for i, v in enumerate(c):
                widths[i] = max(widths[i], min(len(v), 40))
        header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
        sep = "-" * len(header_line)
        body = ["\n".join("  ".join(v.ljust(widths[i]) for i, v in
                                    enumerate(c)).rstrip()
                          for c in cells)]
        return f"{title}\n{header_line}\n{sep}\n{body[0]}\n"

    @staticmethod
    def _to_json(rows: List[Dict[str, Any]], spec: Sequence[Any],
                 title: str) -> str:
        return json.dumps({"report": title, "rows": rows},
                          indent=2, default=str)


    # -- public API -----------------------------------------------------------
    def generate(self, kind: str, data: Any, fmt: str = "markdown",
                 title: Optional[str] = None) -> str:
        """Normalise *data* and render it in *fmt*.

        ``data`` may be a list of dicts, a list of objects, or (for the
        routine kind) a full ``RoutineStore.export_report()`` dict.
        """
        fmt = (fmt or "markdown").lower()
        if fmt not in self.FORMATS:
            raise ValueError(f"unsupported format: {fmt}")
        rows = self.normalize(kind, data)
        spec = _KIND_SPECS[kind]
        title = title or f"{kind} report"
        renderer = {
            "markdown": self._to_markdown,
            "html": self._to_html,
            "csv": self._to_csv,
            "text": self._to_text,
            "json": self._to_json,
        }[fmt]
        return renderer(rows, spec, title)

    def save(self, kind: str, data: Any, fmt: str = "markdown",
             title: Optional[str] = None,
             filename: Optional[str] = None) -> str:
        """Generate and write to ``<data_dir>/exports``; returns path."""
        content = self.generate(kind, data, fmt, title)
        ext = {"markdown": "md", "html": "html", "json": "json",
               "csv": "csv", "text": "txt"}[fmt.lower()]
        out_dir = self.data_dir / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        if filename is None:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            filename = f"{kind}-{stamp}.{ext}"
        target = out_dir / filename
        target.write_text(content, encoding="utf-8")
        return str(target)

    # -- digests ---------------------------------------------------------------
    def digest(self, kind: str, data: Any) -> Dict[str, Any]:
        """Compact per-kind statistics for HUD summary cards."""
        rows = self.normalize(kind, data)
        if kind == "conversation":
            roles: Dict[str, int] = {}
            chars = 0
            for r in rows:
                roles[r.get("role", "?")] = roles.get(r.get("role", "?"), 0) + 1
                chars += len(str(r.get("content", "")))
            return {"kind": kind, "messages": len(rows),
                    "by_role": roles, "chars": chars}
        if kind == "telemetry":
            per_name: Dict[str, int] = {}
            failed = 0
            durations: List[float] = []
            for r in rows:
                per_name[r.get("name", "?")] = \
                    per_name.get(r.get("name", "?"), 0) + 1
                if str(r.get("status", "ok")).lower() in ("error", "failed"):
                    failed += 1
                d = r.get("duration_ms")
                if isinstance(d, (int, float)):
                    durations.append(float(d))
            return {
                "kind": kind, "events": len(rows),
                "failed": failed,
                "fail_rate": round(failed / len(rows), 3) if rows else 0.0,
                "avg_ms": round(sum(durations) / len(durations), 1)
                          if durations else None,
                "top_events": sorted(per_name.items(),
                                     key=lambda kv: -kv[1])[:5],
            }
        if kind == "audit":
            by_sev: Dict[str, int] = {}
            by_action: Dict[str, int] = {}
            for r in rows:
                sev = str(r.get("severity", "info")).lower()
                by_sev[sev] = by_sev.get(sev, 0) + 1
                act = r.get("action", "?")
                by_action[act] = by_action.get(act, 0) + 1
            return {"kind": kind, "events": len(rows),
                    "by_severity": by_sev,
                    "top_actions": sorted(by_action.items(),
                                          key=lambda kv: -kv[1])[:5]}
        if kind == "routine":
            total = len(rows)
            active = sum(1 for r in rows if r.get("active", True))
            due = sum(1 for r in rows if r.get("due"))
            rates = [r["rate_30d"] for r in rows
                     if isinstance(r.get("rate_30d"), (int, float))]
            return {"kind": kind, "routines": total, "active": active,
                    "due_today": due,
                    "avg_rate_30d": round(sum(rates) / len(rates), 3)
                                   if rates else 0.0}
        raise ValueError(f"unknown report kind: {kind}")


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

def register(registry: ToolRegistry, config: Optional[Config] = None) -> None:
    gen = ReportGenerator(config=config)

    def _make_report(kind: str, data: Any, fmt: str = "markdown",
                     save: bool = False, title: str = "") -> Dict[str, Any]:
        result: Dict[str, Any] = {"kind": kind, "format": fmt,
                                  "digest": gen.digest(kind, data)}
        if save:
            result["path"] = gen.save(kind, data, fmt, title or None)
        else:
            result["content"] = gen.generate(kind, data, fmt, title or None)
        return result

    registry.register(ToolSpec(
        name="report.generate",
        description="Generate a formatted report (markdown/html/json/csv/"
                    "text) from conversation, telemetry, audit or routine "
                    "data; optionally save to the exports directory.",
        parameters={"kind": "str", "data": "list", "format": "str",
                    "save": "bool", "title": "str"},
        fn=_make_report, local_only=True, timeout_s=30.0))


__all__ = ["ReportGenerator"]
