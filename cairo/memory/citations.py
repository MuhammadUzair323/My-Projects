"""Citation helpers — structured citations for reports & HUD.

Provides a ``Citation`` dataclass and utilities to format a list of
``RecallResult`` (or any dict with source/source_id) into Markdown,
numbered footnotes, or an inline annotation map.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

from .recall import RecallResult


@dataclass
class Citation:
    """A single structured citation."""

    index: int  # 1-based footnote number
    source: str
    source_id: str
    text_preview: str
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}

    def markdown(self) -> str:
        """Footnote-style: [1] source:id — preview"""
        return f"[{self.index}] {self.source}:{self.source_id} — {self.text_preview}"

    def inline(self) -> str:
        """Inline bracket: [source:id]"""
        return f"[{self.source}:{self.source_id}]"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "source": self.source,
            "source_id": self.source_id,
            "text_preview": self.text_preview,
            "metadata": dict(self.metadata),
        }


def results_to_citations(results: Sequence[RecallResult],
                         max_preview: int = 80) -> List[Citation]:
    """Convert a sequence of RecallResult into numbered Citations."""
    citations: List[Citation] = []
    for i, r in enumerate(results, 1):
        preview = r.text[:max_preview].strip()
        citations.append(Citation(
            index=i,
            source=r.source,
            source_id=r.source_id,
            text_preview=preview,
            metadata=dict(r.metadata),
        ))
    return citations


def format_citation_list(citations: Sequence[Citation],
                         style: str = "markdown") -> str:
    """Render citations as a block.

    Styles:
      * "markdown" — footnote list
      * "inline"   — comma-separated inline brackets
      * "json"     — JSON array
    """
    if style == "inline":
        return ", ".join(c.inline() for c in citations)
    if style == "json":
        import json
        return json.dumps([c.to_dict() for c in citations], indent=2)
    # markdown (default)
    return "\n".join(c.markdown() for c in citations)


def annotate_text(text: str, citations: Sequence[Citation]) -> str:
    """Insert footnote markers [1], [2]... after sentences that contain
    a citation's source_id. Simple heuristic: if source_id appears in text,
    append the footnote index. Used for HUD answer rendering."""
    # This is a conservative placeholder — real annotation would need
    # alignment with the generation step. Here we just append the list.
    if not citations:
        return text
    footnotes = "\n\n" + format_citation_list(citations, "markdown")
    return text.rstrip() + footnotes


def source_report_md(results: Sequence[RecallResult]) -> str:
    """Group citations by source and render a Markdown section."""
    from collections import defaultdict
    grouped = defaultdict(list)
    for r in results:
        grouped[r.source].append(r)
    lines = ["## Sources", ""]
    for source in sorted(grouped):
        lines.append(f"### {source.capitalize()}")
        for r in grouped[source]:
            lines.append(f"- `{r.source_id}` — {r.text[:120].strip()} ({r.citation()})")
        lines.append("")
    return "\n".join(lines)


__all__ = ["Citation", "results_to_citations", "format_citation_list",
           "annotate_text", "source_report_md"]