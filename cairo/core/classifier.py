"""Request classifier with explicit privacy levels.

The classifier is the single source of truth for *where* a query may be
processed. Levels:

PRIVATE   — high-priority personal topics (credentials, family, prayer,
            journal, identity). Processed locally, always. If the local
            model is down the system returns an offline message; it
            NEVER escalates to a cloud provider.
SENSITIVE — carries detectable PII (email, card, CNIC, coordinates,
            phone). Cloud is only allowed after PII redaction and only
            when no private-topic signal is present.
PUBLIC    — general knowledge / research / drafting. Cloud allowed
            when configured.

The module is pure (no I/O) so it can be unit-tested exhaustively.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum
from typing import List, Tuple


class Level(IntEnum):
    """Routing tiers. Higher value = more personal, more protected."""

    PUBLIC = 0
    SENSITIVE = 1
    PRIVATE = 2


# High-priority triggers that MUST always remain 100% local.
HIGH_PRIORITY_PRIVATE: List[str] = [
    r"\btaun\b", r"\bcat\b", r"\bpet\b",
    r"\bpassword\b", r"\blogin\b", r"\bcredentials\b", r"\bcard\b",
    r"\bcnic\b", r"\bwifi\b", r"\bvault\b",
    r"\bfeel(ing|s)?\b", r"\bstress(ed|ing)?\b", r"\banxious\b",
    r"\banxiety\b", r"\bdepressed\b", r"\btherapy\b", r"\bdoctor\b",
    r"\bnamaz\b", r"\bprayer\b", r"\biftar\b", r"\bsuhoor\b",
    r"\bjournal\b", r"\bdiary\b", r"\bsecret\b",
    r"\bremember\b", r"\bforget\b",
    r"\bspent\b", r"\bbudget\b",
    r"\bmy name\b", r"\bwho am i\b", r"\bwho built you\b",
    r"\bdo you know me\b",
]

# Personal words that route locally ONLY if no strong public indicators
# are present.
CONTEXTUAL_PRIVATE: List[str] = [
    r"\bmy\b", r"\bme\b", r"\bi\b", r"\bmine\b", r"\bmyself\b",
    r"\bclass(es)?\b", r"\bexam(s)?\b", r"\buniversity\b", r"\buni\b",
    r"\bgym\b", r"\bsleep\b", r"\bgoal\b", r"\bhabit\b",
]

# Indicators of general information, research, writing, or coding.
STRONG_PUBLIC_INDICATORS: List[str] = [
    r"\bwhat is\b", r"\bwhat's\b", r"\bwho is\b", r"\bwhen did\b",
    r"\bhow does\b", r"\bexplain\b", r"\bresearch\b", r"\bnews\b",
    r"\bhappening in\b", r"\bcurrent events\b", r"\bweather in\b",
    r"\bdefine\b", r"\bsummarize\b", r"\bdraft\b", r"\bwrite a\b",
    r"\bcode\b", r"\bscript\b", r"\bcompare\b", r"\bhistory of\b",
    r"\bhow to\b", r"\bbest way to\b", r"\blatest\b",
]

# PII detectors — presence upgrades a PUBLIC query to SENSITIVE.
PII_PATTERNS: List[Tuple[str, str]] = [
    ("email", r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"),
    ("phone", r"(?<!\d)(\+?92|0)?[- ]?\d{3}[- ]?\d{7}(?![- ]?\d)"),
    ("cnic", r"\b\d{5}-?\d{7}-?\d\b"),
    ("coordinates", r"\b\d{1,3}\.\d{3,},\s?-?\d{1,4}\.\d{3,}\b"),
    ("ip_address", r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),
    ("password_value", r"(password|pin|secret|key)\s*(is|:)?\s*\S+"),
]

@dataclass
class Classification:
    """Outcome of classifying one user turn."""

    level: Level
    matched_private: List[str] = field(default_factory=list)
    matched_public: List[str] = field(default_factory=list)
    pii_types: List[str] = field(default_factory=list)
    text: str = ""

    @property
    def cloud_allowed(self) -> bool:
        """Fail-closed: only PUBLIC may reach a cloud provider, and even
        SENSITIVE may only after redaction with zero private signal."""
        return self.level == Level.PUBLIC

    @property
    def legacy_route(self) -> str:
        """Backward-compatible 'local' / 'public' label for the HUD."""
        return "local" if self.level > Level.PUBLIC else "public"

    def __str__(self) -> str:
        return self.legacy_route


def _scan(patterns: List[str], text: str) -> List[str]:
    hits = []
    for pattern in patterns:
        try:
            if re.search(pattern, text):
                hits.append(pattern)
        except re.error:
            continue
    return hits


def detect_pii(text: str) -> List[str]:
    """Return the list of PII categories present in *text*."""
    found = []
    lowered = text.lower()
    for name, pattern in PII_PATTERNS:
        if re.search(pattern, lowered):
            found.append(name)
    return found


def classify_request(user_input: str) -> Classification:
    """Intelligently route queries with explicit privacy levels.

    Precedence: absolute private overrides > PII presence > strong
    public indicators > contextual pronouns > default PUBLIC.
    """
    text = user_input.lower().strip()

    private_hits = _scan(HIGH_PRIORITY_PRIVATE, text)
    if private_hits:
        return Classification(level=Level.PRIVATE, matched_private=private_hits, text=user_input)

    pii = detect_pii(user_input)
    public_hits = _scan(STRONG_PUBLIC_INDICATORS, text)
    contextual_hits = _scan(CONTEXTUAL_PRIVATE, text)

    if pii:
        if contextual_hits and not public_hits:
            return Classification(
                level=Level.PRIVATE,
                matched_private=contextual_hits,
                pii_types=pii,
                text=user_input,
            )
        return Classification(
            level=Level.SENSITIVE, pii_types=pii, matched_public=public_hits, text=user_input
        )

    if public_hits:
        return Classification(level=Level.PUBLIC, matched_public=public_hits, text=user_input)

    if contextual_hits:
        return Classification(level=Level.PRIVATE, matched_private=contextual_hits, text=user_input)

    return Classification(level=Level.PUBLIC, text=user_input)


def is_private_or_sensitive(user_input: str) -> bool:
    """Cheap boolean gate used by the router before any cloud work."""
    return classify_request(user_input).level >= Level.SENSITIVE
