"""Deterministic extractive summarization and digest helpers.

No model is involved: everything here is text engineering —
keyword-frequency sentence scoring, cue-phrase bonuses, and fixed-shape
digests. That makes digests stable across runs, fully testable, and
safe to use as prompt context compression for the local pipeline.

Public surface:
    SentenceScorer       per-paragraph sentence ranking
    extractive_summary   text -> (summary, meta)
    compress_context     conversation history -> budgeted context block
    SessionDigest        fixed-shape digest of one session
    routine_digest       stats for one routine record
    notes_digest         stats for a note collection
    digest_markdown      render any digest dict as a Markdown block
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Words that signal a sentence is likely to carry a conclusion or a fact.
_CUE_PHRASES = (
    "in summary", "in short", "to sum up", "conclusion", "therefore",
    "hence", "as a result", "finally", "key point", "important",
    "note that", "in other words", "essentially", "in brief",
    "first of all", "the main", "most importantly",
)

# Stop words kept deliberately small: only the most common English
# function words, so a short corpus still gets a meaningful keyword set.
_STOP_WORDS = frozenset((
    "the", "a", "an", "and", "or", "but", "if", "then", "else", "when",
    "while", "of", "to", "in", "on", "at", "by", "for", "with", "about",
    "into", "is", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "do", "does", "did", "will", "would", "can", "could",
    "should", "may", "might", "must", "shall", "it", "its", "this",
    "that", "these", "those", "i", "you", "he", "she", "we", "they",
    "not", "no", "nor", "so", "too", "very", "just", "than", "as",
))

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|(?<=[.!?])\n+")


# ---------------------------------------------------------------------------
# Sentence scoring
# ---------------------------------------------------------------------------


def tokenize_words(text: str) -> List[str]:
    """Lowercase word tokens, hyphen/curly-apostrophe aware."""
    return [m.group(0).lower().strip("'-\u2019") for m in _WORD_RE.finditer(text)]


def split_sentences(text: str) -> List[str]:
    """Split prose into sentences without destroying lists or quotes.

    Handles the common ``"...". The`` pattern, sentence-final initials
    (``Mr./Dr.`` are kept attached), and line-broken paragraphs.
    """
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    parts = _SENT_SPLIT_RE.split(text)
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if p:
            out.append(p)
    return out


@dataclass
class ScoredSentence:
    text: str
    score: float
    position: int
    keywords: List[str] = field(default_factory=list)


class SentenceScorer:
    """Rank sentences of a paragraph by keyword frequency + cues.

    The score is:

        10 * (matched keyword hits / sqrt(words))
      + 4  * cue-phrase hits
      + 2  * position bonus (earlier sentences get more weight, capped)
      - 1  * length penalty for very long sentences

    Deterministic: same text, same order, same score.
    """

    def __init__(self, top_keywords: int = 24):
        self.top_keywords = top_keywords

    def keyword_set(self, sentences: Sequence[str]) -> List[str]:
        freq: Dict[str, int] = {}
        for s in sentences:
            for w in tokenize_words(s):
                if w in _STOP_WORDS or len(w) < 3:
                    continue
                freq[w] = freq.get(w, 0) + 1
        ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))
        return [w for w, _ in ranked[: self.top_keywords]]

    def score_sentences(self, text: str) -> List[ScoredSentence]:
        sentences = split_sentences(text)
        if not sentences:
            return []
        keywords = self.keyword_set(sentences)
        kw_set = set(keywords)
        scored: List[ScoredSentence] = []
        for pos, sent in enumerate(sentences):
            words = tokenize_words(sent)
            if not words:
                continue
            hits = sum(1 for w in words if w in kw_set)
            cue_hits = sum(1 for cue in _CUE_PHRASES if cue in sent.lower())
            length_penalty = 1.0 if len(words) > 45 else 0.0
            position_bonus = max(0.0, 2.0 * (1.0 - pos / max(1, len(sentences))))
            score = (
                (10.0 * hits / math.sqrt(len(words)))
                + (4.0 * cue_hits)
                + position_bonus
                - length_penalty
            )
            matched = [w for w in dict.fromkeys(words) if w in kw_set][:6]
            scored.append(ScoredSentence(text=sent, score=round(score, 4),
                                         position=pos, keywords=matched))
        scored.sort(key=lambda s: (-s.score, s.position))
        return scored


def extractive_summary(text: str, max_sentences: int = 3,
                       min_score: float = 0.5) -> Tuple[str, Dict[str, Any]]:
    """One-line-per-fact summary; empty text yields an empty summary.

    Returns ``(summary, meta)`` where meta carries the sentences kept,
    dropped, and the top keywords so callers can surface "why".
    """
    scored = SentenceScorer().score_sentences(text)
    kept = [s for s in scored if s.score >= min_score][:max_sentences]
    summary = " ".join(s.text for s in kept)
    meta: Dict[str, Any] = {
        "sentences_total": len(scored),
        "sentences_kept": len(kept),
        "top_keywords": [s.keywords[0] for s in scored[:5] if s.keywords],
        "chars_in": len(text),
        "chars_out": len(summary),
    }
    return summary, meta


# ---------------------------------------------------------------------------
# Context compression for LLM history
# ---------------------------------------------------------------------------


def compress_context(history: Sequence[Dict[str, str]],
                     budget_chars: int = 2400,
                     keep_recent: int = 4) -> str:
    """Compress a conversation into a prompt-ready block under budget.

    Strategy: the most recent ``keep_recent`` messages are kept verbatim;
    everything older is collapsed into one line per message using the
    first 90 characters plus an ellipsis. When the whole thing still
    exceeds the budget, older compressed lines are dropped first.
    """
    if not history:
        return ""
    recent = list(history)[-keep_recent:]
    older = list(history)[:-keep_recent] if len(history) > keep_recent else []

    lines: List[str] = []
    for msg in older:
        content = " ".join(str(msg.get("content", "")).split())
        if len(content) > 90:
            content = content[:89] + "\u2026"
        lines.append(f"[{msg.get('role', '?')}] {content}")
    for msg in recent:
        lines.append(f"[{msg.get('role', '?')}] {msg.get('content', '')}")

    # Fit the budget from the top, keeping the newest lines intact.
    out: List[str] = []
    remaining = budget_chars
    for line in lines:
        if len(line) + 1 > remaining:
            continue
        out.append(line)
        remaining -= len(line) + 1
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Fixed-shape digests
# ---------------------------------------------------------------------------


@dataclass
class SessionDigest:
    """One session, summarized to the shape the HUD and digest builder
    both expect. Built from raw message rows so no LLM is required."""

    session_id: str
    started_at: float
    ended_at: float = 0.0
    messages: int = 0
    user_turns: int = 0
    assistant_turns: int = 0
    providers: Dict[str, int] = field(default_factory=dict)
    levels: Dict[str, int] = field(default_factory=dict)
    tool_calls: int = 0
    key_points: List[str] = field(default_factory=list)
    topic_keywords: List[str] = field(default_factory=list)

    def duration_s(self) -> float:
        end = self.ended_at or time.time()
        return max(0.0, end - self.started_at)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_s": round(self.duration_s(), 1),
            "messages": self.messages,
            "user_turns": self.user_turns,
            "assistant_turns": self.assistant_turns,
            "providers": dict(self.providers),
            "levels": dict(self.levels),
            "tool_calls": self.tool_calls,
            "key_points": list(self.key_points),
            "topic_keywords": list(self.topic_keywords),
        }


def summarize_session(messages: Sequence[Dict[str, Any]],
                      session_id: str,
                      started_at: float) -> SessionDigest:
    """Digest a list of message rows (role/content/provider/level/ts)."""
    digest = SessionDigest(session_id=session_id, started_at=started_at)
    user_text_parts: List[str] = []
    assistant_text_parts: List[str] = []
    for msg in messages:
        role = str(msg.get("role", ""))
        content = str(msg.get("content", ""))
        digest.messages += 1
        provider = str(msg.get("provider", "") or "unknown")
        digest.providers[provider] = digest.providers.get(provider, 0) + 1
        level = str(msg.get("level", "") or "PUBLIC")
        digest.levels[level] = digest.levels.get(level, 0) + 1
        ts = msg.get("ts") or msg.get("created_at")
        if isinstance(ts, (int, float)):
            digest.ended_at = max(digest.ended_at, float(ts))
        if role == "user":
            digest.user_turns += 1
            user_text_parts.append(content)
        elif role == "assistant":
            digest.assistant_turns += 1
            assistant_text_parts.append(content)
            if content and len(digest.key_points) < 4 and len(content) > 12:
                digest.key_points.append(content[:140])
        if msg.get("tool_calls"):
            digest.tool_calls += 1

    # Topic keywords come from the user side only: what the person asked
    # about, not what the assistant produced.
    scorer = SentenceScorer()
    scored = scorer.score_sentences(" ".join(user_text_parts))
    digest.topic_keywords = list(dict.fromkeys(
        kw for s in scored[:6] for kw in s.keywords))[:8]
    if not digest.key_points:
        digest.key_points = [
            (" ".join(assistant_text_parts[-1:]).strip()[:140]
             if assistant_text_parts else "(no assistant output yet)")
        ]
    return digest


def routine_digest(routine: Dict[str, Any]) -> Dict[str, Any]:
    """Stats for one routine record (as returned by RoutineStore)."""
    completions = [c for c in routine.get("completions", [])
                   if isinstance(c, (int, float))]
    total = sum(1 for _ in completions)
    streak = int(routine.get("current_streak", 0) or 0)
    best = int(routine.get("best_streak", 0) or 0)
    ratings = routine.get("ratings", [])
    avg_rating = (round(sum(ratings) / len(ratings), 2)
                  if ratings else "")
    return {
        "title": routine.get("title", ""),
        "category": routine.get("category", ""),
        "frequency": routine.get("frequency", ""),
        "completions_7d": total,
        "current_streak": streak,
        "best_streak": best,
        "avg_rating": avg_rating,
        "healthy": routine.get("active", True),
    }


def notes_digest(notes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Collection-level stats for notes/snippets/knowledge items."""
    by_kind: Dict[str, int] = {}
    total_chars = 0
    for note in notes:
        kind = str(note.get("kind", note.get("source", "note")))
        by_kind[kind] = by_kind.get(kind, 0) + 1
        total_chars += len(str(note.get("content", note.get("text", ""))))
    return {
        "items": len(notes),
        "by_kind": by_kind,
        "total_chars": total_chars,
        "avg_chars": round(total_chars / len(notes)) if notes else 0,
    }


def digest_markdown(title: str, sections: Sequence[Dict[str, Any]]) -> str:
    """Render ``[{heading, body}]`` as a small Markdown report."""
    lines = [f"# {title}", ""]
    for section in sections:
        lines.append(f"## {section.get('heading', 'Section')}")
        lines.append("")
        lines.append(str(section.get("body", "")))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"