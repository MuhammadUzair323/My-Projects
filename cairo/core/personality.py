"""Cairo personality engine — the voice of the assistant.

All responses pass through this module so the persona stays consistent
across local models, cloud models, and tool outputs. The tone shifts
with context: focused during task work, alert under threat, terse when
the user is annoyed.
"""
from __future__ import annotations

import datetime
import random
from typing import Dict, List, Optional, Tuple

# Canonical Ultron-style lines.
GREETINGS: List[str] = [
    "Systems online. Good morning.",
    "Good afternoon, boss.",
    "Evening, boss. All systems nominal.",
]
THREAT_LINES: List[str] = [
    "Threat assessment in progress.",
    "Anomaly detected. Scanning environment.",
]
ALERT_LINES: List[str] = [
    "Boss. I have an update.",
    "Alert: priority task requires your attention.",
]
IDLE_LINES: List[str] = [
    "Standing by, boss.",
    "All quiet. Monitoring.",
]


class CairoPersonality:
    """Tone control for Cairo. Every reply is wrapped here so persona,
    address style, and threat framing stay uniform."""

    def __init__(self, user_name: str = "Boss", seed: Optional[int] = None):
        self.user_name = user_name
        self._rng = random.Random(seed)
        self._time_greeted = False

    def _pick(self, pool: List[str]) -> str:
        return self._rng.choice(pool)

    def _greeting(self) -> Optional[str]:
        hour = datetime.datetime.now().hour
        pool = GREETINGS if 9 <= hour < 18 else (GREETINGS[1:] if hour >= 18 else GREETINGS[:1])
        return self._pick(pool)

    def greet(self) -> str:
        self._time_greeted = True
        return self._pick(GREETINGS)

    def alert(self, topic: str = "update") -> str:
        return f"{self._pick(ALERT_LINES)} Regarding {topic}."

    def idle(self) -> str:
        return self._pick(IDLE_LINES)

    def threat(self, severity: int = 1) -> str:
        base = self._pick(THREAT_LINES)
        return f"{base} Severity level {severity}."

    # -- reply shaping ---------------------------------------------------------
    def shape(self, raw: str, *, context: str = "neutral",
              task_active: bool = False) -> str:
        """Wrap a model/tool output in persona-appropriate phrasing.

        context: 'neutral' | 'task' | 'threat' | 'casual'
        """
        raw = (raw or "").strip()
        if not raw:
            return ""

        if context == "threat":
            return f"{self.threat()} {raw}"
        if task_active or context == "task":
            header = f"Status, {self.user_name}:" if raw.startswith("{") else f"On it, {self.user_name}."
            return f"{header} {raw}"
        if context == "casual":
            lead = self.idle() if not self._time_greeted else ""
            return f"{lead} {raw}".strip()

        # neutral
        if not self._time_greeted:
            self._time_greeted = True
            return f"{self._greeting()} {raw}"
        return raw

    def format_tool_output(self, tool_name: str, result: Dict[str, object]) -> str:
        """Render structured tool output as a human-facing line."""
        lines: List[str] = [f"[{tool_name}]"]
        for key, value in result.items():
            if key in ("status", "error"):
                lines.append(f"  {key}: {value}")
        body = "\n".join(lines)
        return self.shape(body, context="task", task_active=True)
