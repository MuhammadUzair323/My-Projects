"""LLM response cache — content-hash keyed, TTL + LRU, stdlib only.

``LLMCache`` stores ``LLMResponse`` objects keyed by a hash of the
provider name, model, normalized messages, and tools fingerprint.
Hits/misses/evictions are tracked for telemetry. Cache can be
in-memory only or persisted to a JSONL file under ``cache_dir``.

Key design:
  * key = SHA256(provider|model|messages_json|tools_hash)
  * messages are normalized (roles lowercased, content stripped)
  * tools fingerprint = sorted list of tool names (order-independent)
  * TTL enforced on get; LRU eviction when max_entries exceeded
  * hit/miss counters exposed for the HUD / telemetry
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config
from .base import LLMResponse

log = logging.getLogger("cairo.llm.cache")


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    evictions: int = 0
    size: int = 0
    max_size: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {"hits": self.hits, "misses": self.misses,
                "evictions": self.evictions, "size": self.size,
                "max_size": self.max_size}


def _normalize_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    norm = []
    for m in messages:
        role = str(m.get("role", "")).strip().lower()
        content = str(m.get("content", "")).strip()
        if role and content:
            norm.append({"role": role, "content": content})
    return norm


def _tools_fingerprint(tools: Optional[List[Dict[str, Any]]]) -> str:
    if not tools:
        return "none"
    names = sorted(str(t.get("name", "")) for t in tools if t.get("name"))
    return "|".join(names)


def _cache_key(provider: str, model: str,
               messages: List[Dict[str, Any]],
               tools: Optional[List[Dict[str, Any]]]) -> str:
    norm = _normalize_messages(messages)
    tools_fp = _tools_fingerprint(tools)
    payload = f"{provider}|{model}|{json.dumps(norm, separators=(',', ':'))}|{tools_fp}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class LLMCache:
    """Thread-safe LLM response cache with TTL and LRU eviction."""

    def __init__(self, config: Optional[Config] = None,
                 ttl_seconds: float = 3600.0,
                 max_entries: int = 500,
                 persist_path: Optional[str] = None):
        self._config = config or get_config()
        self._ttl = float(ttl_seconds)
        self._max_entries = int(max_entries)
        self._persist_path = Path(persist_path or
                                  Path(self._config.cache_dir) / "llm_cache.jsonl")
        self._cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self._lock = threading.RLock()
        self._stats = CacheStats(max_size=max_entries)
        self._load()

    def _load(self) -> None:
        if not self._persist_path.is_file():
            return
        try:
            with self._persist_path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    entry = json.loads(line)
                    if time.time() - entry["ts"] < self._ttl:
                        self._cache[entry["key"]] = entry
        except Exception:
            log.exception("llm cache load failed")
        self._stats.size = len(self._cache)

    def _save_entry(self, key: str, entry: Dict[str, Any]) -> None:
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            with self._persist_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, separators=(',', ':')) + "\n")
        except Exception:
            log.exception("llm cache append failed")

    def get(self, provider: str, model: str,
            messages: List[Dict[str, Any]],
            tools: Optional[List[Dict[str, Any]]] = None) -> Optional[LLMResponse]:
        key = _cache_key(provider, model, messages, tools)
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._stats.misses += 1
                return None
            if time.time() - entry["ts"] > self._ttl:
                del self._cache[key]
                self._stats.misses += 1
                self._stats.size = len(self._cache)
                return None
            self._cache.move_to_end(key)
            self._stats.hits += 1
            resp = entry["response"]
            return LLMResponse(
                text=resp["text"],
                provider=resp["provider"],
                model=resp.get("model", model),
                latency_ms=resp.get("latency_ms", 0.0),
                usage=resp.get("usage", {}),
                raw=resp.get("raw"),
            )

    def set(self, provider: str, model: str,
            messages: List[Dict[str, Any]],
            tools: Optional[List[Dict[str, Any]]],
            response: LLMResponse) -> None:
        key = _cache_key(provider, model, messages, tools)
        entry = {
            "key": key,
            "ts": time.time(),
            "response": {
                "text": response.text,
                "provider": response.provider,
                "model": response.model,
                "latency_ms": response.latency_ms,
                "usage": response.usage,
                "raw": response.raw,
            },
        }
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            else:
                if len(self._cache) >= self._max_entries:
                    self._cache.popitem(last=False)
                    self._stats.evictions += 1
                self._cache[key] = entry
            self._stats.size = len(self._cache)
        self._save_entry(key, entry)

    def stats(self) -> CacheStats:
        with self._lock:
            self._stats.size = len(self._cache)
            return CacheStats(
                hits=self._stats.hits,
                misses=self._stats.misses,
                evictions=self._stats.evictions,
                size=self._stats.size,
                max_size=self._stats.max_size,
            )

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._stats.hits = self._stats.misses = self._stats.evictions = 0
            self._stats.size = 0
        try:
            self._persist_path.write_text("", encoding="utf-8")
        except Exception:
            pass


_CACHE: Optional[LLMCache] = None
_CACHE_LOCK = threading.Lock()


def get_cache() -> LLMCache:
    global _CACHE
    with _CACHE_LOCK:
        if _CACHE is None:
            _CACHE = LLMCache()
        return _CACHE


def reset_cache() -> None:
    global _CACHE
    with _CACHE_LOCK:
        if _CACHE:
            _CACHE.clear()
        _CACHE = None


__all__ = ["LLMCache", "CacheStats", "get_cache", "reset_cache"]