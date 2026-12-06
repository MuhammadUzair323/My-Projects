"""Common test fixtures and fakes for Cairo test suite."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

from cairo.core.audit import AuditEvent, AuditLedger
from cairo.core.classifier import Classification, Level, classify_request
from cairo.core.config import Config
from cairo.core.event_bus import EventBus, Event
from cairo.core.orchestrator import ToolRegistry, ToolSpec, Orchestrator, TurnResult
from cairo.core.privacy import CairoPrivacy, PIIRedactor, RoutingDecision, RoutingPolicy
from cairo.core.summarizer import extractive_summary, compress_context, SessionDigest, summarize_session
from cairo.llm.base import LLMError, LLMProvider, LLMResponse
from cairo.llm.cache import LLMCache, CacheStats
from cairo.llm.cost import TokenEstimator, Pricing, BudgetGuard, CostTracker
from cairo.llm.guardrails import GuardrailChain, validate_schema, extract_json_object
from cairo.llm.transcript import TurnTranscript, TranscriptLogger
from cairo.memory.recall import MemoryRecall, RecallResult
from cairo.memory.workspace_index import WorkspaceIndex
from cairo.tools.inspector import _resolve_safe_path


# ---------------------------------------------------------------------------
# Fake implementations for isolated testing
# ---------------------------------------------------------------------------


class FakeLLMProvider(LLMProvider):
    name = "fake"

    def __init__(self, responses: Optional[List[str]] = None):
        self._responses = responses or ["ok"]
        self._idx = 0
        self.calls: List[Dict[str, Any]] = []

    def is_available(self) -> bool:
        return True

    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             **kwargs: Any) -> LLMResponse:
        self.calls.append({"messages": messages, "tools": tools, "kwargs": kwargs})
        resp = self._responses[self._idx % len(self._responses)]
        self._idx += 1
        return LLMResponse(text=resp, provider="fake", model="fake", latency_ms=1.0)


class FakeConfig(Config):
    def __init__(self):
        super().__init__()
        self.host = "127.0.0.1"
        self.http_port = 18080
        self.ws_port = 18765
        self.data_dir = "/tmp/cairo_test_data"
        self.db_path = "/tmp/cairo_test_data/cairo.db"
        self.rag_db_path = "/tmp/cairo_test_data/cairo_rag.db"
        self.cache_dir = "/tmp/cairo_test_data/cache"
        self.workspace_sandbox = "/tmp/cairo_test_workspace"
        self.local_model = "fake"
        self.groq_api_key = ""
        self.prefer_local_for_public = True


class FakeEventBus(EventBus):
    def __init__(self):
        super().__init__()
        self.published: List[Event] = []

    def publish(self, channel: str, kind: str, payload: Optional[Dict[str, Any]] = None,
                source: str = "") -> Event:
        ev = super().publish(channel, kind, payload, source)
        self.published.append(ev)
        return ev


class FakeToolRegistry(ToolRegistry):
    def __init__(self):
        super().__init__()
        self.register(ToolSpec(
            name="echo",
            description="Echo back the input",
            parameters={"text": "string"},
            fn=lambda text: f"echo: {text}",
        ))


class FakeMemoryStore:
    def __init__(self):
        self.conversations: Dict[str, Dict] = {}
        self.messages: List[Dict] = []
        self.memories: Dict[str, Dict] = {}
        self.offline_queue: Dict[str, Dict] = {}

    def start_conversation(self, title: str = "") -> str:
        cid = f"conv_{len(self.conversations)}"
        self.conversations[cid] = {"title": title, "started": time.time()}
        return cid

    def add_message(self, conversation_id: str, role: str, content: str,
                    provider: str = "", level: str = "PUBLIC") -> int:
        msg = {"conversation_id": conversation_id, "role": role,
               "content": content, "provider": provider, "level": level, "ts": time.time()}
        self.messages.append(msg)
        return len(self.messages)

    def recent_messages(self, conversation_id: str, limit: int = 20) -> List[Dict]:
        return [m for m in self.messages if m["conversation_id"] == conversation_id][-limit:]

    def context_messages(self, conversation_id: str, limit: int = 10) -> List[Dict[str, str]]:
        return [{"role": m["role"], "content": m["content"]}
                for m in self.recent_messages(conversation_id, limit)]

    def remember(self, content: str, kind: str = "fact", strength: float = 1.0) -> str:
        mid = f"mem_{len(self.memories)}"
        self.memories[mid] = {"id": mid, "kind": kind, "content": content,
                              "strength": strength, "created": time.time()}
        return mid

    def recall(self, query: str, limit: int = 5) -> List[Dict]:
        return [m for m in self.memories.values() if query.lower() in m["content"].lower()][:limit]

    def queue_offline(self, user_input: str, reason: str = "") -> str:
        qid = f"q_{len(self.offline_queue)}"
        self.offline_queue[qid] = {"input": user_input, "reason": reason, "ts": time.time()}
        return qid

    def offline_pending(self) -> List[Dict]:
        return list(self.offline_queue.values())

    def offline_count(self) -> int:
        return len(self.offline_queue)


class FakeRAGIndex:
    def __init__(self):
        self.docs: List[Dict] = []

    def index_file(self, path: str) -> int:
        self.docs.append({"path": path, "indexed": time.time()})
        return 1

    def search(self, query: str, k: int = 5) -> List[Dict]:
        return [{"doc_id": "d1", "path": "test.txt", "title": "Test",
                 "chunk": f"Content matching {query}", "score": 1.0}] if self.docs else []


class FakeRoutines:
    def list_routines(self, active_only: bool = False, category: Optional[str] = None) -> List[Dict]:
        return [
            {"id": "r1", "title": "Morning stretch", "category": "health",
             "frequency": "daily", "active": True, "completions": [time.time()],
             "current_streak": 5, "best_streak": 10, "ratings": [4, 5]},
        ]

    def stats(self) -> Dict:
        return {"total": 1, "active": 1}


class FakeSnippets:
    def list_snippets(self, language: Optional[str] = None, limit: int = 100) -> List[Dict]:
        return [{"id": "s1", "title": "test.py", "content": "print('hello')",
                 "language": "python", "ts": time.time()}]


class FakeKnowledge:
    def list_nodes(self, type: Optional[str] = None) -> List[Dict]:
        return [{"id": "n1", "label": "Test Node", "type": "concept",
                 "properties": {"desc": "A test node"}, "ts": time.time()}]

    def stats(self) -> Dict:
        return {"nodes": 1, "edges": 0}


class FakeSessions:
    def __init__(self):
        from cairo.core.session import SessionManager
        self._mgr = SessionManager()

    def list_sessions(self) -> List[Dict]:
        return self._mgr.list_sessions()

    def get(self, session_id: str):
        return self._mgr.get(session_id)


class FakeAudit:
    def __init__(self):
        self._ledger = AuditLedger(":memory:")
        self._ledger.append(AuditEvent(method="test", params={}, ok=True))

    def get(self, last: int = 50) -> List[AuditEvent]:
        return self._ledger.get(last=last)

    def verify_chain(self) -> bool:
        return self._ledger.verify_chain()


class FakeTelemetry:
    def snapshot(self) -> Dict:
        return {"by_name": {}, "total_events": 0}


# ---------------------------------------------------------------------------
# Test utilities
# ---------------------------------------------------------------------------


def assert_eventually(condition, timeout=2.0, interval=0.05):
    """Wait for condition to become true."""
    start = time.time()
    while time.time() - start < timeout:
        if condition():
            return
        time.sleep(interval)
    raise AssertionError("Condition not met within timeout")


def run_async(coro):
    """Run an async coroutine in a fresh loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------------------
# Fixture aggregate
# ---------------------------------------------------------------------------


@dataclass
class Fixture:
    config: Config
    bus: EventBus
    tool_registry: ToolRegistry
    memory: FakeMemoryStore
    rag: FakeRAGIndex
    routines: FakeRoutines
    snippets: FakeSnippets
    knowledge: FakeKnowledge
    sessions: FakeSessions
    audit: FakeAudit
    telemetry: FakeTelemetry
    llm: FakeLLMProvider
    orchestrator: Orchestrator

    @classmethod
    def create(cls) -> "Fixture":
        config = FakeConfig()
        bus = FakeEventBus()
        tool_registry = FakeToolRegistry()
        memory = FakeMemoryStore()
        rag = FakeRAGIndex()
        routines = FakeRoutines()
        snippets = FakeSnippets()
        knowledge = FakeKnowledge()
        sessions = FakeSessions()
        audit = FakeAudit()
        telemetry = FakeTelemetry()
        llm = FakeLLMProvider()
        orchestrator = Orchestrator(
            llm=lambda m, tools=None: llm.chat(m, tools).text,
            registry=tool_registry,
            bus=bus,
            config=config,
        )
        return cls(config=config, bus=bus, tool_registry=tool_registry,
                   memory=memory, rag=rag, routines=routines, snippets=snippets,
                   knowledge=knowledge, sessions=sessions, audit=audit,
                   telemetry=telemetry, llm=llm, orchestrator=orchestrator)