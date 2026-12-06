"""Unified memory recall pipeline — merges snippets, knowledge, RAG, workspace.

``MemoryRecall`` is the single entry point the orchestrator and HUD use to
fetch context for a query. It fans out to the available stores (snippets,
knowledge graph, RAG index, workspace index), normalises the hits into
``RecallResult`` objects with a common shape, ranks them by a blend of
relevance score and recency, and returns a budgeted context block plus
an explicit citation list.

All stores are optional — missing stores simply yield zero results.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ..core.config import Config, get_config

log = logging.getLogger("cairo.memory.recall")


@dataclass
class RecallResult:
    """One hit from any memory source, normalised for ranking & citation."""

    text: str
    source: str  # "snippets" | "knowledge" | "rag" | "workspace"
    source_id: str
    score: float
    metadata: Dict[str, Any] = field(default_factory=dict)

    def citation(self) -> str:
        """Short human-readable citation like [snippets:my-fn] or [rag:main.py]."""
        return f"[{self.source}:{self.source_id}]"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "source": self.source,
            "source_id": self.source_id,
            "score": round(self.score, 4),
            "citation": self.citation(),
            "metadata": dict(self.metadata),
        }


class MemoryRecall:
    """Fans out to all memory stores, merges & ranks hits."""

    def __init__(self, config: Optional[Config] = None,
                 snippets: Optional[Any] = None,
                 knowledge: Optional[Any] = None,
                 rag: Optional[Any] = None,
                 workspace: Optional[Any] = None):
        self._config = config or get_config()
        self.snippets = snippets
        self.knowledge = knowledge
        self.rag = rag
        self.workspace = workspace

    def recall(self, query: str, limit: int = 10,
               min_score: float = 0.0) -> List[RecallResult]:
        """Fan out to all stores, merge, rank, deduplicate, cap at limit."""
        all_hits: List[RecallResult] = []

        # 1. Snippets (FTS5 or LIKE)
        if self.snippets is not None:
            try:
                for snip in self.snippets.search(query, limit=limit * 2):
                    all_hits.append(RecallResult(
                        text=snip.get("content", "")[:500],
                        source="snippets",
                        source_id=snip.get("id", ""),
                        score=snip.get("score", 1.0) if "score" in snip else 1.0,
                        metadata={"title": snip.get("title", ""),
                                  "language": snip.get("language", "")},
                    ))
            except Exception:
                log.exception("recall: snippets failed")

        # 2. Knowledge graph (label-based match via list_nodes filter)
        if self.knowledge is not None:
            try:
                tokens = [t for t in query.lower().split() if len(t) > 2]
                for node in self.knowledge.list_nodes()[:200]:
                    label = str(node.get("label", "")).lower()
                    if any(t in label for t in tokens):
                        all_hits.append(RecallResult(
                            text=str(node.get("properties", {})),
                            source="knowledge",
                            source_id=node.get("id", ""),
                            score=1.0,
                            metadata={"type": node.get("type", ""),
                                      "label": node.get("label", "")},
                        ))
            except Exception:
                log.exception("recall: knowledge failed")

        # 3. RAG index (BM25)
        if self.rag is not None:
            try:
                for hit in self.rag.search(query, k=limit * 2):
                    all_hits.append(RecallResult(
                        text=hit.get("chunk", "")[:500],
                        source="rag",
                        source_id=hit.get("doc_id", ""),
                        score=abs(hit.get("score", 0.0)),
                        metadata={"path": hit.get("path", ""),
                                  "title": hit.get("title", "")},
                    ))
            except Exception:
                log.exception("recall: rag failed")

        # 4. Workspace index (substring on rel_path)
        if self.workspace is not None:
            try:
                for entry in self.workspace.search(query, limit=limit):
                    if entry.kind == "text":
                        all_hits.append(RecallResult(
                            text=f"{entry.rel_path} (size={entry.size})",
                            source="workspace",
                            source_id=entry.path,
                            score=0.5,
                            metadata={"ext": entry.ext, "mtime": entry.mtime},
                        ))
            except Exception:
                log.exception("recall: workspace failed")

        # Rank: score desc, then source priority (snippets > knowledge > rag > workspace)
        source_priority = {"snippets": 4, "knowledge": 3, "rag": 2, "workspace": 1}
        all_hits.sort(key=lambda h: (-h.score, -source_priority.get(h.source, 0)))

        # Deduplicate by (source, source_id) keeping highest score
        seen = set()
        deduped: List[RecallResult] = []
        for h in all_hits:
            key = (h.source, h.source_id)
            if key not in seen:
                seen.add(key)
                deduped.append(h)

        # Filter by min_score
        filtered = [h for h in deduped if h.score >= min_score]
        return filtered[:limit]

    def context_block(self, query: str, limit: int = 6,
                      max_chars: int = 2000) -> str:
        """Format top hits into a prompt-ready context block with citations."""
        hits = self.recall(query, limit=limit)
        if not hits:
            return ""
        parts: List[str] = []
        budget = max_chars
        for hit in hits:
            snippet = hit.text[:300].strip()
            if not snippet:
                continue
            parts.append(f"- {hit.citation()} {snippet}")
            budget -= len(parts[-1])
            if budget <= 0:
                break
        return "\n".join(parts)

    def citations(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Explicit citation list for the HUD / report renderer."""
        return [h.to_dict() for h in self.recall(query, limit=limit)]


__all__ = ["RecallResult", "MemoryRecall"]