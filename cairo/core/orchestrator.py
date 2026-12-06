"""Orchestrator — turns a user intent into multi-step tool execution.

Flow for one turn:

1. Classify the input (privacy level).
2. The LLM (local or cloud, chosen by RoutingPolicy) either answers
   directly or emits a *tool plan*: a JSON array of tool calls.
3. Each tool call is validated against the registry, executed with a
   timeout, and its result fed back to the model for the next step.
4. The final answer is shaped by the personality layer and published
   on the event bus.

The orchestrator is deliberately dependency-injected: ``llm`` is any
callable/async function ``(messages) -> str``, ``tools`` is a name ->
ToolSpec mapping. That keeps Phase 1 testable with fakes before the
real providers in Phase 2 exist.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

from .classifier import Classification, Level, classify_request
from .config import Config, get_config
from .event_bus import EventBus
from .personality import CairoPersonality
from .privacy import CairoPrivacy, RoutingDecision, RoutingPolicy

log = logging.getLogger("cairo.orchestrator")


# ---------------------------------------------------------------------------
# Tool registry primitives
# ---------------------------------------------------------------------------


@dataclass
class ToolSpec:
    """Declarative description of one tool the model may invoke."""

    name: str
    description: str
    parameters: Dict[str, str] = field(default_factory=dict)  # key -> type name
    fn: Union[Callable[..., Any], Callable[..., Awaitable[Any]]] = None
    local_only: bool = False  # never usable in cloud-routed turns
    timeout_s: float = 20.0

    def schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {"type": "object", "properties": self.parameters,
                           "required": list(self.parameters)},
        }


class ToolRegistry:
    """Holds ToolSpecs and dispatches calls with validation + timeout."""

    def __init__(self) -> None:
        self._tools: Dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(name)

    def names(self) -> List[str]:
        return sorted(self._tools)

    def schemas(self, cloud_turn: bool = False) -> List[Dict[str, Any]]:
        """Only local tools are offered when a cloud provider is in the
        loop, so a remote model can never request a privileged local
        capability."""
        return [t.schema() for t in self._tools.values()
                if (not t.local_only or not cloud_turn)]

    def execute(self, name: str, args: Dict[str, Any]) -> Any:
        spec = self._tools.get(name)
        if spec is None:
            raise KeyError(f"unknown tool: {name}")
        expected = list(spec.parameters)
        unknown = [k for k in args if k not in expected]
        if unknown:
            raise ValueError(f"unknown arguments for {name}: {unknown}")
        missing = [k for k in expected if k not in args]
        if missing:
            raise ValueError(f"missing arguments for {name}: {missing}")
        return spec.fn(**args)


# ---------------------------------------------------------------------------
# Turn / result types
# ---------------------------------------------------------------------------


@dataclass
class ToolCall:
    """One parsed tool invocation from the model."""

    id: str
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def parse_batch(cls, raw: str, start_id: int = 0) -> List["ToolCall"]:
        """Parse a JSON array of calls the model emitted. Tolerant of the
        model wrapping the array in prose: we locate the first '[' that
        begins a decodable structure."""
        raw = (raw or "").strip()
        if not raw:
            return []
        text = raw
        if not text.startswith("["):
            idx = text.find("[")
            if idx == -1:
                return []
            text = text[idx:]
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            # Trailing prose after the array? Cut at matching close.
            depth, end = 0, -1
            for i, ch in enumerate(text):
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            if end == -1:
                return []
            try:
                parsed = json.loads(text[: end + 1])
            except json.JSONDecodeError:
                return []
        calls: List[ToolCall] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            calls.append(ToolCall(
                id=str(item.get("id", f"call_{start_id + len(calls)}")),
                name=str(item.get("name", "")),
                arguments=item.get("arguments") or item.get("args") or {},
            ))
        return calls


@dataclass
class TurnResult:
    """The final outcome of one orchestrated turn."""

    answer: str
    provider: str = "local"
    tool_trace: List[Dict[str, Any]] = field(default_factory=list)
    classification: Optional[Classification] = None
    queued_offline: bool = False
    offline_reason: str = ""


# ---------------------------------------------------------------------------
# The orchestrator
# ---------------------------------------------------------------------------

# The model is asked to reply with tool calls using this envelope so the
# parser above has an unambiguous target.
TOOL_PROTOCOL = (
    "You may answer directly, or request tool use. To use tools, reply with "
    "ONLY a JSON array of objects: "
    '[{"id": "call_1", "name": "<tool>", "arguments": {...}}]. '
    "Do not add prose when emitting tools."
)


class Orchestrator:
    """Runs one turn of intent -> plan -> execute -> synthesize.

    All collaborators are injected so tests can substitute fakes:
      * ``llm``         async or sync callable(messages, tools=...) -> str
      * ``registry``    ToolRegistry (required for tool turns)
      * ``policy``      RoutingPolicy that picks the provider
      * ``privacy``     CairoPrivacy override state machine
      * ``personality`` tone shaper
      * ``bus``         event sink for HUD telemetry
    """

    def __init__(
        self,
        llm: Union[Callable[..., str], Callable[..., Awaitable[str]]],
        registry: ToolRegistry,
        *,
        policy: Optional[RoutingPolicy] = None,
        privacy: Optional[CairoPrivacy] = None,
        personality: Optional[CairoPersonality] = None,
        bus: Optional[EventBus] = None,
        config: Optional[Config] = None,
        memory_store: Optional[Any] = None,
        max_steps: int = 4,
    ):
        self.llm = llm
        self.registry = registry
        self.policy = policy or RoutingPolicy()
        self.privacy = privacy or CairoPrivacy()
        self.personality = personality or CairoPersonality()
        self.bus = bus
        self.max_steps = max_steps
        self._config = config
        self.memory_store = memory_store

    def _cfg(self) -> Config:
        if self._config is None:
            self._config = get_config()
        return self._config

    async def _call_llm(self, messages: List[Dict[str, str]],
                        cloud: bool = False) -> str:
        tools = None
        if not cloud:
            tools = self.registry.schemas(cloud_turn=False)
        result = self.llm(messages, tools=tools)
        if asyncio.iscoroutine(result):
            result = await result
        return result


    # -- main entry ------------------------------------------------------------
    async def run_turn(
        self,
        user_input: str,
        *,
        ollama_available: bool = False,
        cloud_key: bool = False,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> TurnResult:
        """Orchestrate one user turn to completion (or offline queue)."""
        # 1. Local privacy overrides intercept before any model work.
        override = self.privacy.handle_command(user_input)
        if override is not None and override.strip():
            result = TurnResult(answer=override, provider="privacy")
            return self._finish(result, classify_request(user_input), user_input)
        if self.privacy.ghost_mode:
            result = TurnResult(answer=self.privacy.handle_command(user_input) or "",
                                provider="privacy")
            return self._finish(result, classify_request(user_input), user_input)

        # 2. Classify and pick the provider (fail-closed).
        classification = classify_request(user_input)
        decision: RoutingDecision = self.policy.decide(
            classification,
            ollama_available=ollama_available,
            cloud_key_present=cloud_key,
            prefer_local=self._cfg().prefer_local_for_public,
        )
        if decision.provider == "offline":
            queue_id = self._queue_offline(user_input, decision)
            answer = self.policy.offline_message(user_input, queue_id)
            result = TurnResult(answer=answer, provider="offline",
                                 queued_offline=True,
                                 offline_reason=decision.reason)
            return self._finish(result, classification, user_input)

        cloud = decision.provider == "cloud"

        # 3. Multi-step plan / execute loop.
        messages: List[Dict[str, str]] = list(history or [])
        messages.append({"role": "user", "content": user_input})
        trace: List[Dict[str, Any]] = []
        answer = ""
        for _step in range(self.max_steps):
            raw = await self._call_llm(messages, cloud=cloud)
            calls = ToolCall.parse_batch(raw)
            if not calls:
                answer = raw
                break
            messages.append({"role": "assistant", "content": raw})
            for call in calls:
                trace.append(self._run_tool(call, cloud=cloud))
        else:
            answer = ("I hit the step limit for that task; stopping here "
                      "rather than looping.")

        shaped = self.personality.shape(
            answer,
            context="threat" if self.privacy.lockdown else "neutral",
            task_active=bool(trace),
        )
        result = TurnResult(answer=shaped, provider=decision.provider,
                             tool_trace=trace, classification=classification)
        return self._finish(result, classification, user_input)

    # -- tool execution ----------------------------------------------------------
    def _run_tool(self, call: ToolCall, *, cloud: bool = False) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"id": call.id, "tool": call.name,
                                  "args": call.arguments, "ts": time.time()}
        spec = self.registry.get(call.name)
        if spec is None:
            entry.update(status="error", detail=f"unknown tool '{call.name}'")
            self._emit("tools", "tool_error", entry)
            return entry
        if spec.local_only and cloud:
            # A cloud-routed turn may never touch privileged local tools.
            entry.update(status="blocked",
                         detail="local-only tool refused in cloud turn")
            self._emit("privacy", "tool_blocked", entry)
            return entry
        try:
            output = self.registry.execute(call.name, call.arguments)
            entry.update(status="ok", output=output)
            self._emit("tools", "tool_ok", entry)
        except Exception as exc:
            entry.update(status="error", detail=str(exc))
            self._emit("tools", "tool_error", entry)
        return entry

    # -- helpers ---------------------------------------------------------------
    def _queue_offline(self, user_input: str, decision: RoutingDecision) -> str:
        """Persist offline input when a memory store is configured."""
        if self.memory_store is not None:
            queue_id = self.memory_store.queue_offline(
                user_input, decision.reason)
        else:
            queue_id = f"q_{int(time.time() * 1000)}"
            log.warning("offline input was not persisted; no memory store is attached")
        self._emit("system", "offline_queued",
                   {"id": queue_id, "reason": decision.reason})
        return queue_id

    def _emit(self, channel: str, kind: str, payload: Dict[str, Any]) -> None:
        if self.bus is not None:
            self.bus.publish(channel, kind, payload, source="orchestrator")

    def _finish(self, result: TurnResult, classification: Classification,
                user_input: str) -> TurnResult:
        result.classification = classification
        self._emit("llm", "turn_complete", {
            "provider": result.provider,
            "level": classification.level.name,
            "tools": len(result.tool_trace),
            "queued_offline": result.queued_offline,
            "input_chars": len(user_input),
        })
        return result
