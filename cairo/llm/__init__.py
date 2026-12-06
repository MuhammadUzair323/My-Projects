"""LLM provider abstraction — stdlib-only clients.

Modules:
    base        Message/LLMResponse types + the LLMProvider contract
    ollama      local model server client (urllib, streaming)
    groq        cloud fallback client with mandatory PII scrubbing
    router      provider selection driven by core.RoutingPolicy
    cache       content-hash response cache with TTL + LRU
    cost        token estimation, pricing table, daily budget guard
    guardrails  injection detection, JSON extraction, schema validation
    transcript  structured turn transcripts for audit/replay

No third-party HTTP stack: everything uses urllib so the desktop app
runs on a bare CPython install.
"""
from .base import Message, LLMResponse, LLMError, LLMProvider
from .ollama import OllamaProvider
from .groq import GroqProvider
from .router import LLMRouter, make_llm_callable
from .cache import LLMCache, CacheStats, get_cache, reset_cache
from .cost import TokenEstimator, Pricing, BudgetGuard, CostTracker
from .guardrails import (GuardrailError, detect_injection, extract_json_object,
                         extract_json_array, validate_schema, GuardrailChain,
                         GuardrailResult)
from .transcript import TurnTranscript, TranscriptLogger

__all__ = [
    "Message", "LLMResponse", "LLMError", "LLMProvider",
    "OllamaProvider", "GroqProvider",
    "LLMRouter", "make_llm_callable",
    "LLMCache", "CacheStats", "get_cache", "reset_cache",
    "TokenEstimator", "Pricing", "BudgetGuard", "CostTracker",
    "GuardrailError", "detect_injection", "extract_json_object",
    "extract_json_array", "validate_schema", "GuardrailChain",
    "GuardrailResult",
    "TurnTranscript", "TranscriptLogger",
]
