"""Multi-source report builder — Markdown / JSON / CSV digests.

``DigestBuilder`` pulls live data from the injected collaborators
(task board, routine store, snippet store, knowledge graph, session
manager, audit ledger, telemetry) and normalises each into a report
section with a fixed shape:

    {heading, kind, records, columns, meta}

Then renders the whole report as a single Markdown document, a JSON
payload, or a bundle of CSVs (one per kind). Saved reports live under
``<cache_dir>/digests`` with a safe timestamped filename.

Design rules:
  * every collaborator is optional — missing data yields an empty
    section, never an exception,
  * rendering is pure (dict -> string), so reports are unit-testable
    without any server,
  * ``compare`` produces a compact prev-vs-now delta for the HUD.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .config import Config, get_config
from .summarizer import digest_markdown, notes_digest

log = logging.getLogger("cairo.core.digest")

_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


def safe_slug(text: str, max_len: int = 48) -> str:
    """Filesystem-safe slug for report filenames."""
    slug = _SAFE_NAME.sub("-", text or "digest").strip("-")
    return (slug or "digest")[:max_len]


def truncate(text: Any, limit: int = 120) -> str:
    """One-line, whitespace-collapsed, length-capped rendering."""
    s = " ".join(str(text if text is not None else "").split())
    return s if len(s) <= limit else s[: limit - 1] + "\u2026"


@dataclass
class ReportSection:
    """One normalised block of the report."""

    heading: str
    kind: str
    records: List[Dict[str, Any]] = field(default_factory=list)
    columns: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    def count(self) -> int:
        return len(self.records)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "heading": self.heading,
            "kind": self.kind,
            "count": self.count(),
            "columns": list(self.columns),
            "records": list(self.records),
            "meta": dict(self.meta),
        }

    def to_markdown(self) -> str:
        lines = [f"## {self.heading}", ""]
        if self.meta:
            for key in sorted(self.meta):
                lines.append(f"- **{key}**: {self.meta[key]}")
            lines.append("")
        if not self.records:
            lines.append("_(no records)_")
            lines.append("")
            return "\n".join(lines)
        cols = self.columns or list(self.records[0])
        lines.append("| " + " | ".join(str(c) for c in cols) + " |")
        lines.append("|" + "|".join("---" for _ in cols) + "|")
        for row in self.records:
            lines.append("| " + " | ".join(
                truncate(row.get(c), 40) for c in cols) + " |")
        lines.append("")
        return "\n".join(lines)

    def to_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        cols = self.columns or (list(self.records[0]) if self.records else [])
        if not cols:
            return ""
        writer.writerow(cols)
        for row in self.records:
            writer.writerow([row.get(c, "") for c in cols])
        return buf.getvalue()


@dataclass
class DigestReport:
    """The assembled report: sections + renderers + provenance."""

    report_id: str = field(default_factory=lambda: f"rep_{uuid.uuid4().hex[:10]}")
    title: str = "Cairo digest"
    created_at: float = field(default_factory=time.time)
    sections: List[ReportSection] = field(default_factory=list)

    def section(self, kind: str) -> Optional[ReportSection]:
        for s in self.sections:
            if s.kind == kind:
                return s
        return None

    def counts(self) -> Dict[str, int]:
        return {s.kind: s.count() for s in self.sections}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "report_id": self.report_id,
            "title": self.title,
            "created_at": self.created_at,
            "counts": self.counts(),
            "sections": [s.to_dict() for s in self.sections],
        }

    def to_markdown(self) -> str:
        overview = digest_markdown(
            self.title,
            [{"heading": "Overview",
              "body": "\n".join(f"- {k}: {v}"
                                for k, v in self.counts().items())}],
        )
        body_parts = [overview]
        for s in self.sections:
            body_parts.append(s.to_markdown())
        return "\n".join(p.rstrip() for p in body_parts if p.strip()) + "\n"

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)

    def to_csv_bundle(self) -> Dict[str, str]:
        """kind -> CSV text (one CSV per non-empty section)."""
        bundle: Dict[str, str] = {}
        for s in self.sections:
            text = s.to_csv()
            if text:
                bundle[safe_slug(s.kind)] = text
        return bundle

    def save(self, directory: Optional[str] = None,
             fmt: str = "md") -> str:
        """Write the report; returns the absolute path written."""
        cfg = get_config()
        base = Path(directory or Path(cfg.cache_dir) / "digests")
        base.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(self.created_at))
        name = f"{safe_slug(self.title)}-{stamp}-{self.report_id}.{fmt}"
        path = base / name
        if fmt in ("md", "markdown"):
            text = self.to_markdown()
        elif fmt == "json":
            text = self.to_json()
        else:
            text = "\n".join(
                f"# {k}\n{v}" for k, v in self.to_csv_bundle().items())
        path.write_text(text, encoding="utf-8")
        log.info("digest %s written to %s", self.report_id, path)
        return str(path)


class DigestBuilder:
    """Assemble a :class:`DigestReport` from injected collaborators.

    All inputs are optional and defensive: if a collaborator is missing
    or raises, its section is recorded as empty with an error marker.
    That keeps the HUD report screen usable even in degraded mode.
    """

    def __init__(self, *, tasks: Any = None, routines: Any = None,
                 snippets: Any = None, knowledge: Any = None,
                 sessions: Any = None, audit: Any = None,
                 telemetry: Any = None, rag: Any = None):
        self.tasks = tasks
        self.routines = routines
        self.snippets = snippets
        self.knowledge = knowledge
        self.sessions = sessions
        self.audit = audit
        self.telemetry = telemetry
        self.rag = rag

    # -- individual section builders -------------------------------------------
    def _tasks_section(self) -> ReportSection:
        section = ReportSection(heading="Tasks", kind="tasks",
                                columns=["id", "title", "status", "priority", "due"])
        if self.tasks is None:
            return section
        try:
            board = getattr(self.tasks, "list", lambda status=None: [])()
            for task in board:
                section.records.append({
                    "id": str(task.get("id", "")),
                    "title": truncate(task.get("title", ""), 60),
                    "status": str(task.get("status", "open")),
                    "priority": str(task.get("priority", "normal")),
                    "due": task.get("due", ""),
                })
        except Exception:
            log.exception("digest: tasks section failed")
            section.meta["error"] = "tasks source failed"
        section.meta["total"] = section.count()
        return section

    def _routines_section(self) -> ReportSection:
        from .summarizer import routine_digest

        section = ReportSection(heading="Routines", kind="routines",
                                columns=["title", "frequency", "streak", "healthy"])
        if self.routines is None:
            return section
        try:
            for routine in self.routines.list_routines(active_only=False):
                info = routine_digest(routine)
                section.records.append({
                    "title": truncate(info["title"], 48),
                    "frequency": info["frequency"],
                    "streak": info["current_streak"],
                    "healthy": "yes" if info["healthy"] else "no",
                })
        except Exception:
            log.exception("digest: routines section failed")
            section.meta["error"] = "routines source failed"
        section.meta["total"] = section.count()
        return section

    def _notes_section(self) -> ReportSection:
        section = ReportSection(heading="Notes & knowledge",
                                kind="notes", columns=["kind", "text"])
        rows: List[Dict[str, Any]] = []
        if self.snippets is not None:
            try:
                for snip in self.snippets.list_snippets(limit=60):
                    rows.append({"kind": "snippet",
                                 "content": snip.get("content", "")})
            except Exception:
                log.exception("digest: snippets section failed")
        if self.knowledge is not None:
            try:
                for node in self.knowledge.list_nodes()[:40]:
                    rows.append({"kind": "knowledge",
                                 "content": node.get("label", "")})
            except Exception:
                log.exception("digest: knowledge section failed")
        for row in rows:
            section.records.append({
                "kind": row["kind"],
                "text": truncate(row.get("content", ""), 80),
            })
        section.meta.update(notes_digest(
            [{"kind": r["kind"], "content": r["text"]} for r in section.records]))
        return section

    def _sessions_section(self) -> ReportSection:
        section = ReportSection(heading="Sessions", kind="sessions",
                                columns=["id", "turns", "user", "assistant", "tools"])
        if self.sessions is None:
            return section
        try:
            for meta in self.sessions.list_sessions()[-20:]:
                session = self.sessions.get(meta["session_id"])
                if session is None:
                    continue
                digest = session.digest()
                section.records.append({
                    "id": digest.session_id,
                    "turns": digest.messages,
                    "user": digest.user_turns,
                    "assistant": digest.assistant_turns,
                    "tools": digest.tool_calls,
                })
        except Exception:
            log.exception("digest: sessions section failed")
        section.meta["total"] = section.count()
        return section

    def _audit_section(self) -> ReportSection:
        section = ReportSection(heading="Audit log", kind="audit",
                                columns=["seq", "method", "ok", "status", "ts"])
        if self.audit is None:
            return section
        try:
            for event in self.audit.get(last=60):
                section.records.append({
                    "seq": event.seq,
                    "method": event.method,
                    "ok": "yes" if event.ok else "no",
                    "status": event.status,
                    "ts": time.strftime("%H:%M:%S", time.gmtime(event.ts)),
                })
            chain = self.audit.verify_chain()
            section.meta["last_hash_ok"] = (
                chain.get("intact", False) if isinstance(chain, dict) else bool(chain)
            )
        except Exception:
            log.exception("digest: audit section failed")
        section.meta["total"] = section.count()
        return section

    def _telemetry_section(self) -> ReportSection:
        section = ReportSection(heading="Telemetry", kind="telemetry",
                                columns=["name", "count", "p95_ms"])
        if self.telemetry is None:
            return section
        try:
            for name, agg in sorted(self.telemetry.snapshot()["by_name"].items()):
                section.records.append({
                    "name": name,
                    "count": agg["count"],
                    "p95_ms": round(agg.get("p95_ms", 0.0), 2),
                })
        except Exception:
            log.exception("digest: telemetry section failed")
        section.meta["total"] = section.count()
        return section

    # -- full assembly -----------------------------------------------------------
    def build(self, title: str = "Cairo digest") -> DigestReport:
        builders = (
            self._tasks_section, self._routines_section, self._notes_section,
            self._sessions_section, self._audit_section, self._telemetry_section,
        )
        sections: List[ReportSection] = []
        for builder in builders:
            try:
                sections.append(builder())
            except Exception:
                log.exception("digest builder crashed")
        return DigestReport(title=title, sections=sections)

    def compare(self, report: DigestReport,
                previous: Optional[DigestReport] = None) -> Dict[str, Any]:
        """Compact prev-vs-now delta on section counts."""
        now = report.counts()
        if previous is None:
            return {"baseline": False, "counts": now}
        before = previous.counts()
        deltas = {}
        for kind in sorted(set(before) | set(now)):
            deltas[kind] = now.get(kind, 0) - before.get(kind, 0)
        return {"baseline": True, "counts": now, "delta": deltas}


__all__ = ["safe_slug", "truncate", "ReportSection", "DigestReport",
           "DigestBuilder"]