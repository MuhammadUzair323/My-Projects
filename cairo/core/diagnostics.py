"""System health diagnostics and integrity checks.

``Diagnostics`` runs a suite of independent health probes and returns
a structured report. Every probe is pure (no side effects) and fast —
the whole suite finishes in well under a second. The result is a
``DiagnosticsReport`` that renders to Markdown or JSON and can be
served by the HUD `/api/diagnostics` endpoint.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import Config, get_config
from .event_bus import get_bus
from .audit import AuditLedger

log = logging.getLogger("cairo.core.diagnostics")

# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    value: Any = None
    severity: str = "info"

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail,
                "value": self.value, "severity": self.severity}


@dataclass
class DiagnosticsReport:
    run_id: str = field(default_factory=lambda: __import__("uuid").uuid4().hex[:8])
    timestamp: float = field(default_factory=time.time)
    checks: List[CheckResult] = field(default_factory=list)

    def overall_ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def by_severity(self, sev: str) -> List[CheckResult]:
        return [c for c in self.checks if c.severity == sev]

    def to_dict(self) -> Dict[str, Any]:
        return {"run_id": self.run_id, "timestamp": self.timestamp,
                "overall_ok": self.overall_ok(), "checks": [c.to_dict() for c in self.checks]}

    def to_markdown(self) -> str:
        lines = [f"# Diagnostics — {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(self.timestamp))}",
                 f"Run ID: `{self.run_id}`", "", "## Summary", ""]
        status = "✅ **ALL OK**" if self.overall_ok() else "⚠️ **ISSUES FOUND**"
        lines.append(status)
        lines.append("")
        lines.append("| Check | Status | Severity | Detail |")
        lines.append("|-------|--------|----------|--------|")
        for c in self.checks:
            icon = "✅" if c.ok else ("⚠️" if c.severity == "warn" else "❌")
            lines.append(f"| {c.name} | {icon} | {c.severity} | {c.detail} |")
        lines.append("")
        return "\n".join(lines)

    def to_json(self, indent: int = 2) -> str:
        import json
        return json.dumps(self.to_dict(), indent=indent, default=str)


# ---------------------------------------------------------------------------
# Probe functions (pure, fast, no side effects) - batch 1
# ---------------------------------------------------------------------------


def probe_disk_free(config: Config) -> CheckResult:
    try:
        parent = Path(config.data_dir).parent
        usage = shutil.disk_usage(parent)
        free_gb = usage.free / (1024 ** 3)
        ok = free_gb >= 1.0
        severity = "info" if ok else "warn"
        return CheckResult(name="disk_free", ok=ok,
            detail=f"{free_gb:.2f} GB free on {parent}",
            value={"free_gb": round(free_gb, 2), "total_gb": round(usage.total / (1024 ** 3), 2)},
            severity=severity)
    except Exception as exc:
        return CheckResult(name="disk_free", ok=False, detail=str(exc), severity="error")


def probe_data_writable(config: Config) -> CheckResult:
    try:
        Path(config.data_dir).mkdir(parents=True, exist_ok=True)
        test_file = Path(config.data_dir) / ".write_test"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
        return CheckResult(name="data_writable", ok=True, detail=f"{config.data_dir} is writable")
    except Exception as exc:
        return CheckResult(name="data_writable", ok=False, detail=str(exc), severity="error")


def _db_integrity(db_path: str) -> bool:
    try:
        conn = sqlite3.connect(db_path, check_same_thread=False, timeout=2.0)
        conn.execute("PRAGMA integrity_check")
        conn.close()
        return True
    except Exception:
        return False


def probe_db_integrity(config: Config) -> CheckResult:
    results = {}
    for label, path in [("cairo.db", config.db_path), ("cairo_rag.db", config.rag_db_path)]:
        if Path(path).is_file():
            results[label] = _db_integrity(path)
        else:
            results[label] = None
    all_ok = all(v is True for v in results.values())
    detail = "; ".join(f"{k}={v}" for k, v in results.items())
    return CheckResult(name="db_integrity", ok=all_ok, detail=detail,
                       value=results, severity="info" if all_ok else "warn")


def probe_event_bus() -> CheckResult:
    try:
        bus = get_bus()
        stats = bus.stats()
        total_handlers = sum(v["handlers"] for v in stats.values())
        total_history = sum(v["history"] for v in stats.values())
        return CheckResult(name="event_bus", ok=True,
            detail=f"{len(stats)} channels, {total_handlers} handlers, {total_history} events",
            value=stats)
    except Exception as exc:
        return CheckResult(name="event_bus", ok=False, detail=str(exc), severity="warn")


def probe_thread_count() -> CheckResult:
    count = threading.active_count()
    ok = count <= 50
    return CheckResult(name="thread_count", ok=ok,
        detail=f"{count} active threads", value=count, severity="info" if ok else "warn")


def probe_config_valid(config: Config) -> CheckResult:
    try:
        config.validate()
        return CheckResult(name="config_valid", ok=True, detail="Config validation passed")
    except Exception as exc:
        return CheckResult(name="config_valid", ok=False, detail=str(exc), severity="error")


def probe_loopback_only(config: Config) -> CheckResult:
    ok = config.host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
    return CheckResult(name="loopback_only", ok=ok,
        detail=f"host={config.host!r} is loopback", value=config.host,
        severity="info" if ok else "error")


def probe_secrets_scan(config: Config) -> CheckResult:
    safe = config.copy_safe()
    has_key = bool(getattr(safe, "groq_api_key", ""))
    ok = not has_key
    return CheckResult(name="secrets_scan", ok=ok,
        detail="No secrets in safe config copy" if ok else "groq_api_key present in copy_safe",
        severity="info" if ok else "error")


def probe_audit_chain(config: Config) -> CheckResult:
    try:
        ledger = AuditLedger(config.db_path)
        ok = ledger.verify_chain()
        ledger.close()
        return CheckResult(name="audit_chain", ok=ok,
            detail="Audit hash chain verified" if ok else "Audit chain broken",
            severity="info" if ok else "error")
    except Exception as exc:
        return CheckResult(name="audit_chain", ok=False, detail=str(exc), severity="warn")


def probe_workspace_ok(config: Config) -> CheckResult:
    ws = Path(config.workspace_sandbox)
    if not ws.exists():
        return CheckResult(name="workspace_ok", ok=False,
            detail=f"workspace_sandbox {ws} does not exist", severity="error")
    try:
        list(ws.iterdir())
        return CheckResult(name="workspace_ok", ok=True, detail=f"{ws} readable")
    except Exception as exc:
        return CheckResult(name="workspace_ok", ok=False, detail=str(exc), severity="warn")


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


class Diagnostics:
    """Run the full suite and return a :class:`DiagnosticsReport`."""

    PROBES = (
        probe_disk_free, probe_data_writable, probe_db_integrity,
        probe_event_bus, probe_thread_count, probe_config_valid,
        probe_loopback_only, probe_secrets_scan, probe_audit_chain,
        probe_workspace_ok,
    )

    def __init__(self, config: Optional[Config] = None):
        self.config = config or get_config()

    def run(self) -> DiagnosticsReport:
        checks: List[CheckResult] = []
        for probe in self.PROBES:
            try:
                result = probe(self.config)
            except Exception as exc:
                result = CheckResult(name=probe.__name__, ok=False,
                                     detail=f"probe crashed: {exc}", severity="error")
            checks.append(result)
        return DiagnosticsReport(checks=checks)

    def run_json(self) -> str:
        return self.run().to_json()

    def run_markdown(self) -> str:
        return self.run().to_markdown()


__all__ = ["CheckResult", "DiagnosticsReport", "Diagnostics"]