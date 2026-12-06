"""Structured turn transcripts for audit & replay.

``TurnTranscript`` records the complete lifecycle of one orchestrated
turn in a tamper-evident, serializable format. It captures the
provider selection, privacy classification, PII redaction counts,
tool calls with timings, latency, and token usage. The transcript
can render itself as Markdown for the HUD, JSON for the audit log,
and a stable fingerprint for integrity verification.

No external dependencies — pure stdlib.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core.audit import AuditEvent, AuditLedger
from ..core.classifier import Classification, Level
from ..core.privacy import PIIRedactor

log = logging.getLogger("cairo.llm.transcript")
_SECRET_FIELD = re.compile(
    r"(api[_-]?key|access[_-]?token|password|secret|authorization|cookie)",
    re.IGNORECASE,
)
_SECRET_VALUE = re.compile(
    r"\b(?:gsk_[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,}|Bearer\s+\S+)\b",
    re.IGNORECASE,
)
_PRIVATE_CONTENT = "[REDACTED PRIVATE CONTENT]"


@dataclass
class TurnTranscript:
    turn_id: str
    ts_start: float
    ts_end: float = 0.0
    user_input: str = ""
    classification: Optional[Classification] = None
    provider: str = "local"
    model: str = ""
    scrubbed: bool = False
    scrub_rules: List[int] = field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    assistant_reply: str = ""
    latency_ms: float = 0.0
    usage: Dict[str, int] = field(default_factory=dict)
    error: Optional[str] = None

    def mark_end(self, reply: str, provider: str, model: str,
                 latency_ms: float, usage: Optional[Dict[str, int]] = None,
                 error: Optional[str] = None) -> None:
        self.ts_end = time.time()
        self.assistant_reply = reply
        self.provider = provider
        self.model = model
        self.latency_ms = latency_ms
        self.usage = usage or {}
        self.error = error

    def add_tool_call(self, call_id: str, name: str, args: Dict[str, Any],
                      result: Any, duration_ms: float, status: str) -> None:
        self.tool_calls.append({
            "id": call_id,
            "name": name,
            "arguments": args,
            "result": result,
            "duration_ms": round(duration_ms, 2),
            "status": status,
        })

    def record_scrub(self, redactor: PIIRedactor, original: str) -> None:
        cleaned, touched = redactor.redact(original)
        if touched:
            self.scrubbed = True
            self.scrub_rules = touched
            self.user_input = cleaned

    def _raw_dict(self) -> Dict[str, Any]:
        level = self.classification.level.name if self.classification else "PUBLIC"
        return {
            "turn_id": self.turn_id,
            "ts_start": self.ts_start,
            "ts_end": self.ts_end,
            "duration_ms": round(self.latency_ms, 2),
            "user_input": self.user_input,
            "assistant_reply": self.assistant_reply,
            "level": level,
            "provider": self.provider,
            "model": self.model,
            "scrubbed": self.scrubbed,
            "scrub_rules": self.scrub_rules,
            "tool_calls": self.tool_calls,
            "usage": self.usage,
            "error": self.error,
        }

    def to_dict(self) -> Dict[str, Any]:
        """Return a redacted export; raw conversation content is never serialized."""
        payload = self._raw_dict()
        private = payload["level"] == Level.PRIVATE.name
        redactor = PIIRedactor()
        for field_name in ("user_input", "assistant_reply", "error"):
            value = payload[field_name]
            if value:
                payload[field_name] = (
                    _PRIVATE_CONTENT if private
                    else _redact_value(value, redactor)
                )
        safe_calls = []
        for call in payload["tool_calls"]:
            safe_call = dict(call)
            for field_name in ("arguments", "result"):
                if field_name in safe_call:
                    safe_call[field_name] = (
                        _PRIVATE_CONTENT if private
                        else _redact_value(safe_call[field_name], redactor)
                    )
            safe_calls.append(safe_call)
        payload["tool_calls"] = safe_calls
        return payload

    def to_safe_dict(self) -> Dict[str, Any]:
        """Explicit alias for callers that prefer a self-documenting export."""
        return self.to_dict()

    def to_audit_event(self) -> AuditEvent:
        return AuditEvent(
            method=f"turn.{self.turn_id}",
            params=self.to_dict(),
            ok=self.error is None,
            status="error" if self.error else "success",
        )

    def fingerprint(self) -> str:
        canon = json.dumps(self.to_dict(), sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()

    def to_markdown(self) -> str:
        payload = self.to_dict()
        lines = [
            f"# Turn `{self.turn_id}`",
            f"**Provider:** {payload['provider']} ({payload['model']})  ",
            f"**Level:** {payload['level']}  ",
            f"**Latency:** {payload['duration_ms']:.1f} ms  ",
            f"**Usage:** {payload['usage']}  ",
            "",
            "## User Input",
            "```",
            payload["user_input"],
            "```",
            "",
            "## Assistant Reply",
            "```",
            payload["assistant_reply"] or "(empty)",
            "```",
        ]
        if payload["tool_calls"]:
            lines.append("## Tool Calls")
            for tc in payload["tool_calls"]:
                lines.append(f"- `{tc['name']}` ({tc['status']}, {tc['duration_ms']} ms)")
                lines.append(f"  args: `{tc['arguments']}`")
                lines.append(f"  result: `{str(tc['result'])[:200]}`")
            lines.append("")
        if self.scrubbed:
            lines.append(f"> PII redacted (rules: {payload['scrub_rules']})")
        if payload["error"]:
            lines.append(f"> Error: {payload['error']}")
        return "\n".join(lines)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)


def _redact_value(value: Any, redactor: PIIRedactor,
                  key: str = "") -> Any:
    if _SECRET_FIELD.search(key):
        return "[REDACTED SECRET]"
    if isinstance(value, dict):
        return {str(child_key): _redact_value(
            child, redactor, str(child_key))
            for child_key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(child, redactor) for child in value]
    if isinstance(value, str):
        cleaned, _ = redactor.redact(value)
        return _SECRET_VALUE.sub("[REDACTED SECRET]", cleaned)
    return value


class TranscriptLogger:
    """Collects TurnTranscript objects and writes them to the AuditLedger."""

    def __init__(self, ledger: Optional[AuditLedger] = None,
                 also_log: bool = True):
        self._ledger = ledger
        self._also_log = also_log
        self._transcripts: List[TurnTranscript] = []
        self._lock = __import__("threading").RLock()

    def start_turn(self, turn_id: str, user_input: str,
                   classification: Optional[Classification] = None) -> TurnTranscript:
        tx = TurnTranscript(turn_id=turn_id, ts_start=time.time(),
                            user_input=user_input, classification=classification)
        with self._lock:
            self._transcripts.append(tx)
        return tx

    def finish_turn(self, tx: TurnTranscript, reply: str, provider: str,
                    model: str, latency_ms: float,
                    usage: Optional[Dict[str, int]] = None,
                    error: Optional[str] = None) -> None:
        tx.mark_end(reply, provider, model, latency_ms, usage, error)
        if self._ledger:
            try:
                self._ledger.append(tx.to_audit_event())
            except Exception:
                log.exception("transcript audit write failed")
        if self._also_log:
            log.info("turn %s completed (%s, %.1f ms)",
                     tx.turn_id, tx.provider, tx.latency_ms)

    def recent(self, limit: int = 20) -> List[TurnTranscript]:
        with self._lock:
            return list(self._transcripts[-limit:])

    def by_id(self, turn_id: str) -> Optional[TurnTranscript]:
        with self._lock:
            for tx in reversed(self._transcripts):
                if tx.turn_id == turn_id:
                    return tx
        return None


__all__ = ["TurnTranscript", "TranscriptLogger"]