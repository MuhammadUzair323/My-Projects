"""Memory tools: recall long-term facts and search indexed documents.

Both delegate to the SQLite stores in ``cairo.memory``; the stores are
created lazily from the active config so a tool call can never fail
just because nobody bothered to wire the facade first. Read-only —
nothing here writes to memory (that happens via the privacy-gated
remember flow in the orchestrator).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

_store: Optional[Any] = None
_rag: Optional[Any] = None


def _memory_store() -> Any:
    global _store
    if _store is None:
        from ..memory import MemoryStore
        _store = MemoryStore()
    return _store


def _rag_index() -> Any:
    global _rag
    if _rag is None:
        from ..memory import RAGIndex
        _rag = RAGIndex()
    return _rag


def recall(query: str, limit: int = 5) -> Dict[str, Any]:
    return {"query": query, "memories":
            _memory_store().recall(query, limit=int(limit))}


def search_docs(query: str, k: int = 5) -> Dict[str, Any]:
    return {"query": query, "hits":
            _rag_index().search(query, k=int(k))}


def register(registry: ToolRegistry, config: Optional[Config] = None) -> None:
    registry.register(ToolSpec(
        name="memory.recall",
        description="Search Cairo's long-term memories (facts the user "
                    "told him) by keyword.",
        parameters={"query": "str", "limit": "int"},
        fn=lambda query, limit=5: recall(query, limit),
        local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="memory.search_docs",
        description="Full-text search over indexed local documents; "
                    "returns the best matching passages.",
        parameters={"query": "str", "k": "int"},
        fn=lambda query, k=5: search_docs(query, k),
        local_only=True, timeout_s=10.0))
