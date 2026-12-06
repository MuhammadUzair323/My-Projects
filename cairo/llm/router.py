"""Provider selection + a callable adapter for the orchestrator.

LLMRouter owns the live provider instances and implements the
fail-closed escalation order:

    local (Ollama)  ->  cloud (Groq, scrubbed)  ->  offline queue

The cloud hop is only ever taken for turns the core classifier
cleared as PUBLIC. ``make_llm_callable`` yields the exact
``(messages, tools=...) -> str`` signature the core Orchestrator
expects, so the orchestrator can be constructed with zero provider
knowledge.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Union

from ..core.config import Config, get_config
from ..core.privacy import RoutingDecision, RoutingPolicy
from .base import LLMError, LLMProvider, LLMResponse
from .groq import GroqProvider
from .ollama import OllamaProvider

log = logging.getLogger("cairo.llm.router")


class LLMRouter:
    """Chooses the concrete provider for a routing decision."""

    def __init__(
        self,
        config: Optional[Config] = None,
        *,
        local: Optional[OllamaProvider] = None,
        cloud: Optional[GroqProvider] = None,
        policy: Optional[RoutingPolicy] = None,
    ):
        self._config = config or get_config()
        self.local = local or OllamaProvider(self._config)
        self.cloud = cloud or GroqProvider(self._config)
        self.policy = policy or RoutingPolicy()

    # -- availability -------------------------------------------------------
    def local_up(self) -> bool:
        return self.local.is_available()

    def cloud_ready(self) -> bool:
        return self.cloud.configured

    def status(self) -> Dict[str, Any]:
        return {
            "local": {"up": self.local_up(), "model": self.local.model},
            "cloud": {"configured": self.cloud.configured, "model": self.cloud.model},
            "policy": "fail-closed",
        }

    # -- selection -----------------------------------------------------------
    def select(self, decision: RoutingDecision) -> Optional[LLMProvider]:
        """Map a routing decision to a live provider, or None when the
        turn must go to the offline queue (fail-closed)."""
        if decision.provider == "local":
            return self.local if self.local_up() else None
        if decision.provider == "cloud":
            return self.cloud if self.cloud_ready() else None
        return None  # "offline"

    # -- unified chat -----------------------------------------------------------
    def chat(self, decision: RoutingDecision,
             messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             **kwargs: Any) -> LLMResponse:
        provider = self.select(decision)
        if provider is None:
            raise LLMError(
                "selected provider is not reachable; turn is offline-queued",
                provider=decision.provider, retriable=True)
        response = provider.chat(messages, tools=tools, **kwargs)
        if response.provider == "groq":
            # Re-assert the scrub guarantee at the boundary as a tripwire.
            assert self.cloud.redactor is not None
        return response

    def chat_text(self, decision: RoutingDecision,
                  messages: List[Dict[str, Any]],
                  tools: Optional[List[Dict[str, Any]]] = None,
                  **kwargs: Any) -> str:
        return self.chat(decision, messages, tools=tools, **kwargs).text


# ---------------------------------------------------------------------------
# Adapter for the core Orchestrator
# ---------------------------------------------------------------------------

LLMCallable = Callable[..., Union[str, Any]]


def make_llm_callable(router: LLMRouter,
                      decision: RoutingDecision,
                      ) -> LLMCallable:
    """Return a closure with the orchestrator's expected signature:

        fn(messages, tools=...) -> str   (or a coroutine)

    The closure captures the provider already selected for this turn, so
    the orchestrator's multi-step loop keeps talking to the same backend
    for the whole turn (no mid-turn provider drift).
    """
    provider = router.select(decision)

    def _sync(messages: List[Dict[str, Any]],
              tools: Optional[List[Dict[str, Any]]] = None,
              **kwargs: Any) -> str:
        if provider is None:
            raise LLMError("no reachable provider for this turn",
                           provider=decision.provider)
        return provider.chat(messages, tools=tools, **kwargs).text

    return _sync
