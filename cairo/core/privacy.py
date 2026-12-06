"""Privacy respect system: Eyes-Off, Ghost Mode, Lockdown, PII
redaction, and the fail-closed cloud routing policy.

The routing policy here is the security backbone of the whole
platform: any turn classified as PRIVATE or SENSITIVE is forbidden
from reaching a cloud provider, even when Ollama is unavailable.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from .classifier import Level


class CairoPrivacy:
    """Interactive privacy state machine (legacy-compatible)."""

    def __init__(self):
        self.eyes_off = False
        self.ghost_mode = False
        self.lockdown = False

    def handle_command(self, user_input: str) -> Optional[str]:
        """Handle local privacy overrides. Returns a response string if
        the turn was consumed by the privacy layer, else None."""
        text = user_input.lower().strip()

        # 1. Ghost mode: absolute silent wall until a recovery phrase.
        if self.ghost_mode:
            wake_triggers = [
                "hey cairo", "cairo wake up", "wake up cairo",
                "cairo come back", "come back", "exit ghost", "deactivate ghost",
            ]
            if any(p in text for p in wake_triggers):
                self.ghost_mode = False
                return "Back, boss. Systems online."
            return ""

        # 2. Level 2: Eyes Off (vision suspension).
        eyes_off_triggers = [
            "eyes off", "cairo eyes off", "blind mode", "disable vision", "stop watching",
        ]
        if any(p in text for p in eyes_off_triggers):
            if not self.eyes_off:
                self.eyes_off = True
                return "Eyes off, boss. Screen capture and local vision suspended — audio only."
            return "Vision is already suspended, boss."

        eyes_on_triggers = [
            "eyes on", "cairo eyes on", "enable vision", "start watching", "look at screen",
        ]
        if any(p in text for p in eyes_on_triggers):
            if self.eyes_off:
                self.eyes_off = False
                return "Eyes on, boss. Environmental and screen awareness restored."
            return "Vision is already active, boss."

        # 3. Level 3: Ghost mode entry.
        ghost_triggers = ["ghost mode", "cairo ghost mode", "go dark", "disappear", "silent running"]
        if any(p in text for p in ghost_triggers):
            self.ghost_mode = True
            return "Entering Ghost Mode, boss. Going silent."

        # 4. Lockdown triggers (breach / unauthorized access).
        lockdown_triggers = ["lockdown", "breach", "unauthorized"]
        if any(p in text for p in lockdown_triggers):
            return self.enter_lockdown()

        # 5. State queries (quiet diagnostics).
        if "cairo status" in text or "privacy status" in text:
            return self.status_report()

        return None

    def enter_lockdown(self) -> str:
        self.lockdown = True
        return "Unauthorized user detected. Transitioning to Lockdown Protocol."

    def exit_lockdown(self) -> None:
        self.lockdown = False

    def status_report(self) -> str:
        status_lines = [
            "Status diagnostic:",
            f"- Vision: {'SUSPENDED (Eyes Off)' if self.eyes_off else 'ACTIVE'}",
            f"- Ghost Mode: {'ACTIVE' if self.ghost_mode else 'OFF'}",
            f"- Security Boundaries: {'LOCKDOWN ACTIVE' if self.lockdown else 'SECURE'}",
        ]
        return "\n".join(status_lines)

    def state_dict(self) -> Dict[str, bool]:
        return {
            "eyes_off": self.eyes_off,
            "ghost_mode": self.ghost_mode,
            "lockdown": self.lockdown,
        }


# ---------------------------------------------------------------------------
# PII redaction — the last line of defense before anything nears the cloud
# ---------------------------------------------------------------------------

_REDACT_RULES: List[Tuple[str, str]] = [
    # Identity
    (r"\buzair\b", "[ENTITY]", re.IGNORECASE),
    (r"\bboss\b", "[ENTITY]", re.IGNORECASE),
    # Pronouns (anonymize the first-person context)
    (r"\bmy\b", "a", re.IGNORECASE),
    (r"\bmine\b", "theirs", re.IGNORECASE),
    (r"\bmyself\b", "themselves", re.IGNORECASE),
    (r"(?<!\w)me\b", "them", re.IGNORECASE),
    (r"\bi\b", "they", re.IGNORECASE),
    # Pet / household entities
    (r"\btaun\b", "[pet]", re.IGNORECASE),
    # Credentials & financials
    (r"(password is|password:?)\s+\S+", "[REDACTED CREDENTIAL]", re.IGNORECASE),
    (r"(pin is|pin:?)\s+\d+", "[REDACTED PIN]", re.IGNORECASE),
    (r"(cnic|id card|id#?)[\s:]*\d{5}-?\d{7}-?\d", "[REDACTED ID]", re.IGNORECASE),
    (r"(card|visa|mastercard)[\s:]*(?:\d[ -]?){13,19}\b", "[REDACTED CARD]", re.IGNORECASE),
    (r"(balance|spent|budget)(\s+is\s+)?[\d,\.]+", "[REDACTED FINANCIAL]", re.IGNORECASE),
    # Email
    (r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b", "[REDACTED EMAIL]", re.IGNORECASE),
    # Coordinates
    (r"\b\d{1,3}\.\d{3,},\s?-?\d{1,4}\.\d{3,}\b", "[REDACTED COORDS]", 0),
    # Phone
    (r"(?<!\d)(\+?92|0)?[- ]?\d{3}[- ]?\d{7}(?!\d)", "[REDACTED PHONE]", re.IGNORECASE),
]


class PIIRedactor:
    """Strips personal identifiers from outbound text.

    The redactor is applied to *every* string that would cross the
    machine boundary (cloud prompts, cloud history, external URLs in
    logs). It reports which categories were touched so the router can
    log an audit entry without ever logging the raw value.
    """

    def __init__(self, extra_names: Optional[List[str]] = None):
        self.rules: List[Tuple[str, str]] = list(_REDACT_RULES)
        for name in extra_names or []:
            pattern = r"\b" + re.escape(name.lower()) + r"\b"
            self.rules.insert(2, (pattern, "[ENTITY]", re.IGNORECASE))
        self._compiled = [
            (i, re.compile(pattern, flags), repl)
            for i, (pattern, repl, flags) in enumerate(self.rules)
        ]

    def redact(self, text: str) -> Tuple[str, List[int]]:
        """Return (redacted_text, rule_indices_applied)."""
        if not text:
            return text, []
        touched: List[int] = []
        for idx, pattern, repl in self._compiled:
            new_text, count = pattern.subn(repl, text)
            if count:
                text = new_text
                touched.append(idx)
        return text, touched

    def has_redacted(self, text: str) -> bool:
        _, touched = self.redact(text)
        return bool(touched)


# ---------------------------------------------------------------------------
# Fail-closed cloud routing policy
# ---------------------------------------------------------------------------


class RoutingDecision:
    """Outcome of the policy check for one turn."""

    def __init__(self, provider: str, reason: str, queue_offline: bool = False):
        self.provider = provider      # "local" | "offline" | "cloud"
        self.reason = reason
        self.queue_offline = queue_offline

    def as_dict(self) -> Dict[str, object]:
        return {
            "provider": self.provider,
            "reason": self.reason,
            "queue_offline": self.queue_offline,
        }


class RoutingPolicy:
    """Decides which provider may handle a classified turn.

    Invariants enforced here (and asserted by the test suite):

    * PRIVATE turns never reach the cloud, under any circumstance —
      even when Ollama is down or the Groq key is present.
    * SENSITIVE turns never reach the cloud unless redaction is
      available and the config explicitly permits it; when Ollama is
      down they are answered from the offline queue, not escalated.
    * PUBLIC turns prefer the local model when
      ``prefer_local_for_public`` is set, and only fall through to
      the cloud when a key is configured.
    """

    def __init__(self, redactor: Optional[PIIRedactor] = None):
        self.redactor = redactor or PIIRedactor()

    def decide(
        self,
        classification,
        ollama_available: bool,
        cloud_key_present: bool,
        prefer_local: bool = True,
    ) -> RoutingDecision:
        from .classifier import Level

        level = classification.level
        if level == Level.PRIVATE:
            if ollama_available:
                return RoutingDecision("local", "private turn stays local")
            return RoutingDecision(
                "offline",
                "local pipeline unavailable; private data is never sent to the cloud",
                queue_offline=True,
            )

        if level == Level.SENSITIVE:
            # Redact and stay local; cloud for SENSITIVE is a hard no.
            if ollama_available:
                return RoutingDecision("local", "sensitive turn redacted and kept local")
            return RoutingDecision(
                "offline",
                "local pipeline unavailable; sensitive data is never escalated",
                queue_offline=True,
            )

        # PUBLIC
        if prefer_local and ollama_available:
            return RoutingDecision("local", "public turn prefers the local model")
        if cloud_key_present:
            return RoutingDecision("cloud", "public turn routed to cloud provider")
        if ollama_available:
            return RoutingDecision("local", "no cloud key configured; using local model")
        return RoutingDecision(
            "offline",
            "no local model and no cloud key; request queued for offline replay",
            queue_offline=True,
        )

    def scrub_outbound(self, text: str, extra_names: Optional[List[str]] = None) -> str:
        """Redact just before a provider boundary; optional extra names
        are layered on top of the default rules for this one call."""
        redactor = self.redactor
        if extra_names:
            redactor = PIIRedactor(extra_names)
        cleaned, _ = redactor.redact(text)
        return cleaned

    def offline_message(self, turn: str, queue_id: Optional[str] = None) -> str:
        detail = f" (queued as #{queue_id})" if queue_id else ""
        return (
            "Boss, both pipelines are offline right now. Your request"
            f"{detail} is queued locally for review. Cairo will not retry "
            "it automatically; open Settings to inspect and resolve it."
        )


__all__ = ["CairoPrivacy", "PIIRedactor", "RoutingPolicy", "RoutingDecision", "Level"]
