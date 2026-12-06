"""Security & execution audit log engine.

Provides:
  * ``AuditSeverity`` — INFO, WARNING, SECURITY, CRITICAL.
  * ``AuditEvent``   — immutable structured record with a hash-chained integrity stamp.
  * ``AuditLogger``  — thread-safe append-only log with JSON/CSV export, severity
                       filtering, time-window queries, and chain-verification
                       for tamper detection.
"""
from __future__ import annotations

import csv
import enum
import hashlib
import io
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


class AuditSeverity(enum.Enum):
    INFO = "info"
    WARNING = "warning"
    SECURITY = "security"
    CRITICAL = "critical"

    @classmethod
    def parse(cls, value: Any) -> "AuditSeverity":
        if isinstance(value, AuditSeverity):
            return value
        try:
            return cls(str(value).upper())
        except ValueError:
            return cls.INFO


@dataclass(frozen=True)
class AuditEvent:
    """A single immutable audit record."""

    ts: float = field(default_factory=time.time)
    severity: AuditSeverity = AuditSeverity.INFO
    subsystem: str = "general"
    actor: str = "system"
    action: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
    prev_hash: str = "0" * 64
    event_hash: str = ""
    method: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    ok: bool = True
    status: str = "success"

    def __post_init__(self) -> None:
        if self.method and not self.action:
            object.__setattr__(self, "action", self.method)
        if self.params and not self.details:
            object.__setattr__(self, "details", self.params)

    def compute_hash(self) -> str:
        payload = json.dumps(
            {
                "ts": self.ts,
                "severity": self.severity.value,
                "subsystem": self.subsystem,
                "actor": self.actor,
                "action": self.action or self.method,
                "details": self.details or self.params,
                "prev_hash": self.prev_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @property
    def valid_hash(self) -> bool:
        return bool(self.event_hash) and self.event_hash == self.compute_hash()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ts": self.ts,
            "severity": self.severity.value,
            "subsystem": self.subsystem,
            "actor": self.actor,
            "action": self.action or self.method,
            "details": self.details or self.params,
            "prev_hash": self.prev_hash,
            "event_hash": self.event_hash,
            "method": self.method,
            "params": self.params,
            "ok": self.ok,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AuditEvent":
        return cls(
            ts=float(d.get("ts", 0.0)),
            severity=AuditSeverity.parse(d.get("severity", "info")),
            subsystem=str(d.get("subsystem", "")),
            actor=str(d.get("actor", "")),
            action=str(d.get("action", d.get("method", ""))),
            details=d.get("details") or d.get("params") or {},
            prev_hash=str(d.get("prev_hash", "0" * 64)),
            event_hash=str(d.get("event_hash", "")),
            method=str(d.get("method", "")),
            params=d.get("params") or {},
            ok=bool(d.get("ok", True)),
            status=str(d.get("status", "success")),
        )

class AuditLogger:

    """Thread-safe, hash-chained, append-only audit log.

    Supports severity filters, time-window queries, JSON/CSV export, and
    integrity verification via ``verify_chain``.
    """

    def __init__(self, max_events: int = 10000):
        self._lock = threading.Lock()
        self._events: List[AuditEvent] = []
        self._last_hash = "0" * 64
        self._max_events = max_events

    def record(
        self,
        severity: AuditSeverity,
        subsystem: str,
        actor: str,
        action: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> AuditEvent:
        """Append a new event to the chain, returning the sealed record."""
        with self._lock:
            event = AuditEvent(
                ts=time.time(),
                severity=severity,
                subsystem=subsystem,
                actor=actor,
                action=action,
                details=details or {},
                prev_hash=self._last_hash,
            )
            event = AuditEvent(
                ts=event.ts,
                severity=event.severity,
                subsystem=event.subsystem,
                actor=event.actor,
                action=event.action,
                details=event.details,
                prev_hash=event.prev_hash,
                event_hash=event.compute_hash(),
            )
            self._events.append(event)
            self._last_hash = event.event_hash
            if len(self._events) > self._max_events:
                overflow = len(self._events) - self._max_events
                self._events = self._events[overflow:]
                self._last_hash = self._events[0].event_hash
            return event

    def last(self) -> Optional[AuditEvent]:
        with self._lock:
            return self._events[-1] if self._events else None

    def query(
        self,
        severity: Optional[AuditSeverity] = None,
        subsystem: Optional[str] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        limit: int = 100,
    ) -> List[AuditEvent]:
        """Return events matching filters, newest first, capped at *limit*."""
        with self._lock:
            matched: List[AuditEvent] = []
            for ev in reversed(self._events):
                if severity is not None and ev.severity != severity:
                    continue
                if subsystem is not None and ev.subsystem != subsystem:
                    continue
                if since is not None and ev.ts < since:
                    continue
                if until is not None and ev.ts > until:
                    continue
                matched.append(ev)
                if len(matched) >= limit:
                    break
            return matched

    def verify_chain(self) -> Dict[str, Any]:
        """Verify the hash chain is intact. Returns a diagnostic report."""
        with self._lock:
            prev = "0" * 64
            for idx, ev in enumerate(self._events):
                if not ev.valid_hash:
                    return {
                        "intact": False,
                        "total": len(self._events),
                        "broken_at_index": idx,
                        "reason": f"event {idx} hash does not match recomputed value",
                    }
                if ev.prev_hash != prev:
                    return {
                        "intact": False,
                        "total": len(self._events),
                        "broken_at_index": idx,
                        "reason": f"event {idx} prev_hash does not link to event {idx - 1}",
                    }
                prev = ev.event_hash
            return {"intact": True, "total": len(self._events), "last_hash": prev}


    def export_json(self, limit: Optional[int] = None) -> str:
        with self._lock:
            events = self._events[-limit:] if limit else list(self._events)
            return json.dumps([e.to_dict() for e in events], indent=2)

    def export_csv(self, limit: Optional[int] = None) -> str:
        with self._lock:
            events = self._events[-limit:] if limit else list(self._events)
        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=["ts", "severity", "subsystem", "actor", "action", "event_hash"],
            extrasaction="ignore",
        )
        writer.writeheader()
        for ev in events:
            writer.writerow(
                {
                    "ts": datetime.fromtimestamp(ev.ts).isoformat(),
                    "severity": ev.severity.value,
                    "subsystem": ev.subsystem,
                    "actor": ev.actor,
                    "action": ev.action,
                    "event_hash": ev.event_hash,
                }
            )
        return buf.getvalue()

    def write_to_file(self, path: str, fmt: str = "json", limit: Optional[int] = None) -> Path:
        content = self.export_json(limit=limit) if fmt == "json" else self.export_csv(limit=limit)
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._last_hash = "0" * 64


class AuditLedger(AuditLogger):
    """File/memory-backed audit ledger compatible with AuditLogger."""
    def __init__(self, db_path: Optional[str] = None, max_events: int = 10000):
        super().__init__(max_events=max_events)
        self.db_path = db_path

    def append(self, event: AuditEvent) -> AuditEvent:
        return self.record(
            severity=event.severity,
            subsystem=event.subsystem,
            actor=event.actor,
            action=event.action or event.method,
            details=event.details or event.params,
        )

    def close(self) -> None:
        pass


__all__ = ["AuditSeverity", "AuditEvent", "AuditLogger", "AuditLedger"]
