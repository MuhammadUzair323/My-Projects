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
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core.audit import AuditEvent, AuditLedger
from ..core.classifier import Classification, Level
from ..core.privacy import PIIRedactor

log = logging.getLogger("cairo.llm.transcript")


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

    def to_dict(self) -> Dict[str, Any]:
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
        lines = [
            f"# Turn `{self.turn_id}`",
            f"**Provider:** {self.provider} ({self.model})  ",
            f"**Level:** {self.classification.level.name if self.classification else 'PUBLIC'}  ",
            f"**Latency:** {self.latency_ms:.1f} ms  ",
            f"**Usage:** {self.usage}  ",
            "",
            "## User Input",
            "```",
            self.user_input,
            "```",
            "",
            "## Assistant Reply",
            "```",
            self.assistant_reply or "(empty)",
            "```",
        ]
        if self.tool_calls:
            lines.append("## Tool Calls")
            for tc in self.tool_calls:
                lines.append(f"- `{tc['name']}` ({tc['status']}, {tc['duration_ms']} ms)")
                lines.append(f"  args: `{tc['arguments']}`")
                lines.append(f"  result: `{str(tc['result'])[:200]}`")
            lines.append("")
        if self.scrubbed:
            lines.append(f"> ⚠️ PII redacted (rules: {self.scrub_rules})")
        if self.error:
            lines.append(f"> ❌ Error: {self.error}")
        return "\n".join(lines)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)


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