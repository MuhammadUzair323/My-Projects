"""Token estimation, cost tracking, and budget guards for LLM providers.

``TokenEstimator`` provides a fast, stdlib-only approximation of token
counts (chars / 4 for English-like text, configurable). ``Pricing``
holds a table of per-model input/output costs per 1M tokens.
``BudgetGuard`` enforces a daily USD cap and emits alerts when the
limit is approached. ``CostTracker`` aggregates spend per provider/
model from actual ``LLMResponse`` usage dicts (when available) or
falls back to the estimator.

All data is local-only and persisted to ``cache_dir/llm_cost.jsonl``
for audit/reporting.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.llm.cost")


# Default pricing (USD per 1M tokens). Update as providers change.
DEFAULT_PRICING: Dict[str, Dict[str, Dict[str, float]]] = {
    "groq": {
        "llama-3.3-70b-versatile": {"input": 0.59, "output": 0.79},
        "llama-3.1-70b-versatile": {"input": 0.59, "output": 0.79},
        "mixtral-8x7b-32768": {"input": 0.24, "output": 0.24},
        "gemma2-9b-it": {"input": 0.0, "output": 0.0},
    },
    "ollama": {
        "phi3:mini": {"input": 0.0, "output": 0.0},
        "llama3.1:8b": {"input": 0.0, "output": 0.0},
        "llama3.1:70b": {"input": 0.0, "output": 0.0},
    },
}


@dataclass
class TokenEstimator:
    chars_per_token: float = 4.0

    def estimate(self, text: str) -> int:
        return max(1, int(len(text) / self.chars_per_token))

    def estimate_messages(self, messages: List[Dict[str, Any]]) -> int:
        total = 0
        for m in messages:
            total += self.estimate(str(m.get("content", "")))
            total += 4
        return total


@dataclass
class Pricing:
    table: Dict[str, Dict[str, Dict[str, float]]] = field(default_factory=lambda: DEFAULT_PRICING)

    def get(self, provider: str, model: str) -> Dict[str, float]:
        return self.table.get(provider, {}).get(model, {"input": 0.0, "output": 0.0})

    def cost_usd(self, provider: str, model: str,
                 input_tokens: int, output_tokens: int) -> float:
        rates = self.get(provider, model)
        return (input_tokens / 1_000_000.0) * rates.get("input", 0.0) + \
               (output_tokens / 1_000_000.0) * rates.get("output", 0.0)


@dataclass
class BudgetGuard:
    daily_cap_usd: float = 5.0
    warn_fraction: float = 0.8
    _spend_today: float = 0.0
    _day_stamp: str = field(default_factory=lambda: time.strftime("%Y%m%d"))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _check_day(self) -> None:
        today = time.strftime("%Y%m%d")
        if today != self._day_stamp:
            with self._lock:
                if today != self._day_stamp:
                    self._day_stamp = today
                    self._spend_today = 0.0

    def spend(self, amount_usd: float) -> None:
        self._check_day()
        with self._lock:
            self._spend_today += max(0.0, amount_usd)

    def can_spend(self, amount_usd: float) -> bool:
        self._check_day()
        with self._lock:
            return (self._spend_today + amount_usd) <= self.daily_cap_usd

    def remaining(self) -> float:
        self._check_day()
        with self._lock:
            return max(0.0, self.daily_cap_usd - self._spend_today)

    def status(self) -> Dict[str, Any]:
        self._check_day()
        with self._lock:
            pct = (self._spend_today / self.daily_cap_usd * 100.0
                   if self.daily_cap_usd > 0 else 0.0)
            return {
                "daily_cap_usd": self.daily_cap_usd,
                "spent_today_usd": round(self._spend_today, 6),
                "remaining_usd": round(max(0.0, self.daily_cap_usd - self._spend_today), 6),
                "pct_used": round(pct, 1),
                "warn": pct >= (self.warn_fraction * 100),
            }

    def reset(self) -> None:
        with self._lock:
            self._spend_today = 0.0
            self._day_stamp = time.strftime("%Y%m%d")


class CostTracker:
    """Aggregates spend from real LLMResponse usage or estimator fallback."""

    def __init__(self, config: Optional[Config] = None,
                 pricing: Optional[Pricing] = None,
                 estimator: Optional[TokenEstimator] = None,
                 budget: Optional[BudgetGuard] = None):
        self._config = config or get_config()
        self._pricing = pricing or Pricing()
        self._estimator = estimator or TokenEstimator()
        self._budget = budget or BudgetGuard()
        self._lock = threading.Lock()
        self._persist_path = Path(self._config.cache_dir) / "llm_cost.jsonl"
        self._by_provider: Dict[str, float] = {}
        self._by_model: Dict[str, float] = {}

    def record(self, response, provider: str, model: str) -> float:
        """Record one response; returns the USD cost for this call."""
        usage = getattr(response, "usage", {}) or {}
        input_tokens = int(usage.get("prompt_tokens", 0))
        output_tokens = int(usage.get("completion_tokens", 0))
        if input_tokens == 0 and output_tokens == 0:
            text = getattr(response, "text", "") or ""
            output_tokens = self._estimator.estimate(text)
        cost = self._pricing.cost_usd(provider, model, input_tokens, output_tokens)
        if cost > 0:
            self._budget.spend(cost)
            with self._lock:
                self._by_provider[provider] = self._by_provider.get(provider, 0.0) + cost
                self._by_model[f"{provider}:{model}"] = self._by_model.get(f"{provider}:{model}", 0.0) + cost
            self._persist(provider, model, input_tokens, output_tokens, cost)
        return cost

    def _persist(self, provider: str, model: str,
                 input_t: int, output_t: int, cost: float) -> None:
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "ts": time.time(),
                "provider": provider,
                "model": model,
                "input_tokens": input_t,
                "output_tokens": output_t,
                "cost_usd": cost,
            }
            with self._persist_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, separators=(',', ':')) + "\n")
        except Exception:
            log.exception("cost tracker persist failed")

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "by_provider": dict(self._by_provider),
                "by_model": dict(self._by_model),
                "budget": self._budget.status(),
            }

    def reset(self) -> None:
        with self._lock:
            self._by_provider.clear()
            self._by_model.clear()
        self._budget.reset()


__all__ = ["TokenEstimator", "Pricing", "BudgetGuard", "CostTracker"]