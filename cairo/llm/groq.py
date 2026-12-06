"""Groq cloud fallback — always PII-scrubbed before egress.

The cloud provider is optional (no key = disabled). When used, every
message in the request is passed through the core PII redactor so the
remote endpoint only ever sees anonymized text. This is a hard
requirement: no scrubbed path exists that skips the redactor.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config
from ..core.privacy import PIIRedactor
from .base import LLMError, LLMProvider, LLMResponse, http_json, now_ms


class GroqProvider(LLMProvider):
    name = "groq"

    def __init__(self, config: Optional[Config] = None,
                 redactor: Optional[PIIRedactor] = None,
                 timeout_s: float = 60.0):
        self._config = config or get_config()
        self.redactor = redactor or PIIRedactor()
        self.timeout_s = timeout_s
        self.base_url = (self._config.groq_base_url or "https://api.groq.com/openai/v1").rstrip("/")
        self.api_key = self._config.groq_api_key
        self.model = self._config.groq_model

    @property
    def configured(self) -> bool:
        return bool(self.api_key) and not self.api_key.startswith("sk-PLACEHOLDER")

    def is_available(self) -> bool:
        """Available == key present. We don't ping the cloud on every
        route decision (latency + quota); the router only asks when a
        cloud turn was actually selected."""
        return self.configured

    # -- scrubbing --------------------------------------------------------------
    def scrub_messages(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        scrubbed: List[Dict[str, Any]] = []
        for msg in messages:
            clone = dict(msg)
            content = clone.get("content")
            if isinstance(content, str):
                cleaned, _ = self.redactor.redact(content)
                clone["content"] = cleaned
            scrubbed.append(clone)
        return scrubbed

    # -- generation ---------------------------------------------------------------
    def chat(self, messages: List[Dict[str, Any]],
             tools: Optional[List[Dict[str, Any]]] = None,
             **kwargs: Any) -> LLMResponse:
        if not self.configured:
            raise LLMError("Groq API key not configured", provider=self.name,
                           retriable=False)
        started = now_ms()
        payload: Dict[str, Any] = {
            "model": kwargs.get("model") or self.model,
            "messages": self.scrub_messages(messages),
        }
        if tools:
            payload["tools"] = [
                {"type": "function",
                 "function": {"name": t.get("name"),
                              "description": t.get("description"),
                              "parameters": t.get("parameters", {})}}
                for t in tools
            ]
        if kwargs.get("temperature") is not None:
            payload["temperature"] = float(kwargs["temperature"])
        if kwargs.get("max_tokens"):
            payload["max_tokens"] = int(kwargs["max_tokens"])

        data = http_json(
            f"{self.base_url}/chat/completions",
            payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout_s=self.timeout_s,
        )
        choices = data.get("choices") or []
        text = ""
        tool_calls = []
        if choices:
            choice_msg = choices[0].get("message", {})
            text = choice_msg.get("content", "") or ""
            tool_calls = choice_msg.get("tool_calls") or []
        if tool_calls:
            slim = [{"id": tc.get("id"), "name": tc.get("function", {}).get("name"),
                     "arguments": _safe_args(tc.get("function", {}).get("arguments"))}
                    for tc in tool_calls]
            text = (text + "\n" + json.dumps(slim)).strip()
        return LLMResponse(
            text=text,
            provider=self.name,
            model=payload["model"],
            latency_ms=now_ms() - started,
            usage=data.get("usage", {}),
            raw=data,
        )


def _safe_args(raw: Any) -> Dict[str, Any]:
    """Groq returns tool arguments as a JSON string; normalize to dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {"raw": raw}
    return {}
