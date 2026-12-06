"""Context window & conversation memory manager.

Implements:
  * ``TokenEstimator`` — fast heuristic token counter for English text.
  * ``EntityExtractor`` — pulls out names, tools, URLs, file paths, dates, numbers.
  * ``TopicSummarizer`` — compresses a conversation history into a dense summary
    preserving salient entities and decisions.
  * ``ContextManager`` — manages sliding-window history under a token budget,
    applies rolling summaries, and preserves system prompt + recent turns.
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Common stop words for summarizer relevance scoring
_STOP_WORDS = frozenset(
    """
    a an the and or but if then else when while for to in on at by of with is
    are was were be been being have has had do does did will would can could
    should may might must shall i you he she it we they me him her us them
    my your his its our their this that these those what which who whom how
    why where am yes no not so too very just also
    """.split()
)

_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_FILE_RE = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s\"']{2,})|(?:\.{1,2}/[^\s\"']+)|(?:[\w\-./\\]+\.(?:py|js|ts|html|css|json|yaml|yml|md|csv|txt|log))"
)
_DATE_RE = re.compile(
    r"(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}(?:,\s*\d{4})?|\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*)",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_NAME_RE = re.compile(r"\b([A-Z][a-z]{1,30})\b")


@dataclass
class TokenBudget:
    """Token budget for a managed context window."""

    max_tokens: int = 8000
    system_reserve: int = 1000
    user_reserve: int = 1500
    history_budget_ratio: float = 0.6
    summary_threshold: float = 0.75

    @property
    def history_budget(self) -> int:
        available = self.max_tokens - self.system_reserve - self.user_reserve
        return int(available * self.history_budget_ratio)


class TokenEstimator:
    """Cheap BPE-ish token estimator (~1.3 tokens per word on average)."""

    def estimate(self, text: str) -> int:
        if not text:
            return 0
        words = len(text.split())
        extra = len(re.findall(r"[^a-zA-Z0-9\s]", text)) // 2
        return max(1, int(words * 1.3) + extra)

    def estimate_messages(self, messages: List[Dict[str, str]]) -> int:
        total = 0
        for m in messages:
            total += self.estimate(str(m.get("content", "")))
            total += 4
        return total


class EntityExtractor:
    """Extracts salient entities from free text."""

    def extract(self, text: str) -> Dict[str, List[str]]:
        urls = sorted(set(_URL_RE.findall(text)))
        files = sorted(set(_FILE_RE.findall(text)))
        dates = sorted(set(d.strip() for d in _DATE_RE.findall(text)))
        numbers = sorted(set(_NUMBER_RE.findall(text)))
        names: List[str] = []
        for n in _NAME_RE.findall(text):
            if n.lower() not in _STOP_WORDS and n not in names:
                names.append(n)
        tools: List[str] = []
        for m in re.finditer(r"\b([a-z_]+(?:\.[a-z_]+)+)\b", text):
            name = m.group(1)
            if name not in tools:
                tools.append(name)
        return {
            "urls": urls,
            "files": files,
            "dates": dates,
            "numbers": numbers,
            "names": names[:20],
            "tools": tools,
        }

class TopicSummarizer:
    """Compresses a message history into a compact summary string."""

    def __init__(self, estimator: Optional[TokenEstimator] = None):
        self.estimator = estimator or TokenEstimator()
        self.entities = EntityExtractor()

    def summarize(self, messages: List[Dict[str, str]], target_tokens: int = 300) -> str:
        """Produce a dense summary of *messages* within *target_tokens*."""
        if not messages:
            return ""

        entity_counts: Dict[str, int] = {}
        for m in messages:
            content = str(m.get("content", ""))
            ents = self.entities.extract(content)
            for key in ("names", "tools"):
                for e in ents.get(key, []):
                    entity_counts[e] = entity_counts.get(e, 0) + 1

        top_entities = sorted(entity_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
        top_entity_str = ", ".join(f"{e} ({c})" for e, c in top_entities) if top_entities else "none"

        word_counts: Dict[str, int] = {}
        for m in messages:
            for word in re.findall(r"[a-zA-Z]{4,}", str(m.get("content", "")).lower()):
                if word not in _STOP_WORDS:
                    word_counts[word] = word_counts.get(word, 0) + 1
        top_keywords = sorted(word_counts.items(), key=lambda kv: kv[1], reverse=True)[:8]
        keyword_str = ", ".join(k for k, _ in top_keywords) if top_keywords else "none"

        user_msgs = [m for m in messages if m.get("role") == "user"]
        key_turns: List[str] = []
        if user_msgs:
            key_turns.append(f"First ask: {user_msgs[0]['content'][:120]}")
        if len(user_msgs) > 2:
            key_turns.append(f"Latest ask: {user_msgs[-1]['content'][:120]}")

        decisions: List[str] = []
        for m in messages:
            if m.get("role") == "assistant":
                for marker in re.finditer(
                    r"(?:concluded|decided|planned|created|updated|failed|completed)[:\s]([^\n.]{5,80})",
                    str(m.get("content", "")),
                    re.IGNORECASE,
                ):
                    decisions.append(marker.group(1).strip())
                    if len(decisions) >= 5:
                        break
            if len(decisions) >= 5:
                break

        parts = [
            f"Summary ({len(messages)} turns):",
            f"Entities: {top_entity_str}",
            f"Topics: {keyword_str}",
        ]
        if key_turns:
            parts.extend(key_turns)
        if decisions:
            parts.append("Decisions: " + "; ".join(decisions))

        summary = " | ".join(parts)
        while self.estimator.estimate(summary) > target_tokens and len(summary) > 80:
            summary = summary[: int(len(summary) * 0.85)] + "…"
        return summary


@dataclass
class ContextManager:
    """Manages a rolling conversation history under a TokenBudget.

    When estimated usage exceeds ``budget.summary_threshold`` of the
    ``history_budget``, older turns are replaced by a rolling summary while
    the system prompt and the most recent N turns are always preserved.
    """

    budget: TokenBudget = field(default_factory=TokenBudget)
    keep_recent: int = 6
    system_prompt: str = ""
    history: List[Dict[str, Any]] = field(default_factory=list)
    rolling_summary: str = ""
    _estimator: TokenEstimator = field(default_factory=TokenEstimator, repr=False)
    _summarizer: TopicSummarizer = field(default_factory=TopicSummarizer, repr=False)

    def estimate_usage(self) -> int:
        base = self._estimator.estimate(self.system_prompt)
        base += self._estimator.estimate(self.rolling_summary)
        base += self._estimator.estimate_messages(self.history)
        return base

    def usage_ratio(self) -> float:
        total = self.budget.system_reserve + self.budget.user_reserve + self.budget.history_budget
        return min(1.0, self.estimate_usage() / max(1, total))

    def add_message(self, role: str, content: str, meta: Optional[Dict[str, Any]] = None) -> None:
        entry: Dict[str, Any] = {
            "role": role,
            "content": content,
            "ts": time.time(),
            "meta": meta or {},
        }
        self.history.append(entry)
        self._maybe_compact()

    def _maybe_compact(self) -> None:
        threshold = int(self.budget.history_budget * self.budget.summary_threshold)
        if self._estimator.estimate_messages(self.history) > threshold:
            self.compact()

    def compact(self, summary_target_tokens: int = 300) -> None:
        """Replace older history with a rolling summary, preserving recent turns."""
        if len(self.history) <= self.keep_recent:
            return
        split_at = len(self.history) - self.keep_recent
        older = self.history[:split_at]
        fold_input = ([{"role": "system", "content": f"[PRIOR SUMMARY] {self.rolling_summary}"}]
                      if self.rolling_summary else []) + older
        self.rolling_summary = self._summarizer.summarize(fold_input, target_tokens=summary_target_tokens)
        self.history = self.history[split_at:]

    def get_context_messages(self) -> List[Dict[str, str]]:
        """Return the final message list to feed into an LLM call."""
        out: List[Dict[str, str]] = []
        if self.system_prompt:
            out.append({"role": "system", "content": self.system_prompt})
        if self.rolling_summary:
            out.append({"role": "system", "content": f"[COMPACTED HISTORY]\n{self.rolling_summary}"})
        out.extend({"role": m["role"], "content": m["content"]} for m in self.history)
        return out

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(self.rolling_summary.encode("utf-8"))
        for m in self.history:
            digest.update(str(m.get("content", "")).encode("utf-8"))
        return digest.hexdigest()[:16]

    def stats(self) -> Dict[str, Any]:
        return {
            "history_turns": len(self.history),
            "has_summary": bool(self.rolling_summary),
            "usage_tokens": self.estimate_usage(),
            "usage_ratio": round(self.usage_ratio(), 3),
            "budget_tokens": self.budget.max_tokens,
        }

    def reset(self) -> None:
        self.history.clear()
        self.rolling_summary = ""


__all__ = [
    "TokenBudget",
    "TokenEstimator",
    "EntityExtractor",
    "TopicSummarizer",
    "ContextManager",
]
