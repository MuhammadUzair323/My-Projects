"""Memory subsystem — local SQLite + FTS5 (stdlib, no vector DB).

Modules:
    store          schema, conversations, facts, offline replay queue
    rag            full-text retrieval over indexed documents
    routines       recurring habits, streaks, due-today lists
    snippets       versioned code / note snippets with FTS5 search
    knowledge      local knowledge graph (nodes, typed edges, BFS paths)
    workspace_index file index for sandbox roots (mtime/size/hash + search)
    recall         unified recall pipeline across all stores + citations

Everything persists under ``<data_dir>/cairo.db`` so the assistant
survives restarts and the offline queue can be drained when a pipeline
comes back.
"""
from .store import MemoryStore
from .rag import RAGIndex
from .routines import RoutineStore
from .snippets import SnippetStore
from .knowledge import KnowledgeGraph
from .workspace_index import WorkspaceIndex, IndexEntry
from .recall import MemoryRecall, RecallResult
from .tasks import TaskStore
from .citations import Citation, results_to_citations, format_citation_list

__all__ = ["MemoryStore", "RAGIndex", "RoutineStore", "SnippetStore",
           "KnowledgeGraph", "WorkspaceIndex", "IndexEntry",
           "MemoryRecall", "RecallResult", "Citation",
           "results_to_citations", "format_citation_list", "TaskStore"]
