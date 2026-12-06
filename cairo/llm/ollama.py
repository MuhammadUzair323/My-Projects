"""Ollama client — the local model pipeline.

Speaks Ollama's HTTP API with urllib: /api/tags for liveness,
/api/chat for completions (streaming NDJSON supported).
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Optional

from ..core.config import Config, get_config
from .base import LLMError, LLMProvider, LLMResponse, http_json, now_ms


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, config: Optional[Config] = None, timeout_s: float = 120.0):
        self._config = config or get_config()
        self.timeout_s = timeout_s
        self.base_url = self._config.ollama_url.rstrip("/")
        self.model = self._config.local_model

    # -- liveness -------------------------------------------------------------
    def is_available(self) -> bool:
        try:
            http_json(f"{self.base_url}/api/tags", method="GET",
                      timeout_s=2.0)
            return True
        except LLMError:
            return False

    def list_models(self) -> List[str]:
        try:
            data = http_json(f"{self.base_url}/api/tags", method="GET",
                             timeout_s=5.0)
        except LLMError:
            return []
        return [m.get("name", "") for m in data.get("models", [])]

    # -- generation ------------------------------------------------------------
    def _build_payload(self, messages: List[Dict[str, Any]],
                       tools: Optional[List[Dict[str, Any]]],
                       stream: bool, **kwargs: Any) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": kwargs.get("model") or self.model,
            "messages": messages,
            "stream": stream,
            "options": {
                "temperature": kwargs.get("temperature", 0.7),
            },
        }
        if kwargs.get("max_tokens"):
            payload["options"]["num_predict"] = int(kwargs["max_tokens"])
        if tools:
            payload["tools"] = tools
        return payload

    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             **kwargs: Any) -> LLMResponse:
        started = now_ms()
        payload = self._build_payload(messages, tools, stream=False, **kwargs)
        data = http_json(f"{self.base_url}/api/chat", payload,
                         timeout_s=self.timeout_s)
        msg = data.get("message", {})
        text = msg.get("content", "")
        # Ollama appends tool calls as a structured field.
        tool_calls = msg.get("tool_calls") or []
        if tool_calls:
            text = text + "\n" + json.dumps(tool_calls, default=list)
        resp = LLMResponse(
            text=text,
            provider=self.name,
            model=payload["model"],
            latency_ms=now_ms() - started,
            usage={
                "prompt_tokens": data.get("prompt_eval_count", 0),
                "completion_tokens": data.get("eval_count", 0),
            },
            raw=data,
        )
        return resp

    def chat_stream(self, messages: List[Dict[str, Any]],
                    tools: Optional[List[Dict[str, Any]]] = None,
                    **kwargs: Any) -> List[str]:
        """Collect a full NDJSON stream into chunks (sync, stdlib)."""
        payload = self._build_payload(messages, tools, stream=True, **kwargs)
        import urllib.request
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
        chunks: List[str] = []
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            for line in resp:
                line = line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    part = json.loads(line)
                except json.JSONDecodeError:
                    continue
                piece = part.get("message", {}).get("content", "")
                if piece:
                    chunks.append(piece)
        return chunks
