"""Provider-agnostic message + response types and the LLM contract."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class LLMError(Exception):
    """Raised when a provider cannot fulfill a request."""

    def __init__(self, message: str, provider: str = "", retriable: bool = True):
        super().__init__(message)
        self.provider = provider
        self.retriable = retriable


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------


def message(role: str, content: str, **extra: Any) -> Dict[str, Any]:
    """Build one chat message. Roles: system / user / assistant / tool."""
    msg: Dict[str, Any] = {"role": role, "content": content}
    msg.update(extra)
    return msg


@dataclass
class Message:
    """Typed convenience wrapper; use ``.to_dict()`` where the provider
    API wants plain dicts."""

    role: str
    content: str
    tool_call_id: str = ""
    name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        if self.name:
            d["name"] = self.name
        return d


@dataclass
class LLMResponse:
    """Normalized result of one chat completion."""

    text: str
    provider: str
    model: str = ""
    latency_ms: float = 0.0
    usage: Dict[str, int] = field(default_factory=dict)
    raw: Optional[Dict[str, Any]] = None

    @property
    def ok(self) -> bool:
        return bool(self.text.strip()) or bool(self.usage)


# ---------------------------------------------------------------------------
# Provider contract
# ---------------------------------------------------------------------------


class LLMProvider(ABC):
    """What the router and orchestrator need from any backend.

    ``chat`` accepts plain message dicts (OpenAI-shaped) plus an
    optional tools list of JSON schemas; returns a normalized
    LLMResponse. Providers must never block for more than their
    timeout and must raise LLMError on hard failures.
    """

    name: str = "abstract"

    @abstractmethod
    def is_available(self) -> bool:
        """Cheap liveness probe (short timeout, no generation)."""

    @abstractmethod
    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             **kwargs: Any) -> LLMResponse:
        """One chat completion; kwargs may carry model/temperature/..."""

    def chat_stream(self, messages: List[Dict[str, Any]],
                    tools: Optional[List[Dict[str, Any]]] = None,
                    **kwargs: Any) -> List[str]:
        """Synchronous chunk iterator fallback: collect the full stream.
        Providers with real streaming override this."""
        resp = self.chat(messages, tools=tools, **kwargs)
        return [resp.text] if resp.text else []


# ---------------------------------------------------------------------------
# Helpers shared by urllib-based providers
# ---------------------------------------------------------------------------


def http_json(url: str, payload: Optional[Dict[str, Any]] = None,
              method: str = "POST", headers: Optional[Dict[str, str]] = None,
              timeout_s: float = 60.0,
              ) -> Dict[str, Any]:
    """Minimal JSON-over-HTTP helper (urllib, stdlib only)."""
    import json
    import urllib.error
    import urllib.request

    data = None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    if payload is not None and method == "POST":
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise LLMError(f"HTTP {exc.code}: {detail}", provider="http") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise LLMError(f"request to {url} failed: {exc}", provider="http",
                       retriable=True) from exc


def now_ms() -> float:
    return time.time() * 1000.0
