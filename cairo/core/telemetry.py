"""Local-only telemetry collector — ring buffers + CSV/JSON export.

``TelemetryCollector`` records tool/llm/provider events with durations,
counts them, and computes rolling percentiles (p50, p95, p99). All
data stays on disk under ``<cache_dir>/telemetry`` and is never sent
anywhere. The HUD can fetch a JSON snapshot or download a CSV bundle.

Thread safety: single lock guards all structures. The collector is
shared by the dispatcher (RPC timing), orchestrator (tool timing), and
scheduler (periodic snapshot persist).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from .config import Config, get_config

log = logging.getLogger("cairo.core.telemetry")


@dataclass
class Aggregate:
    """Rolling statistics for one metric name."""

    name: str
    count: int = 0
    total_ms: float = 0.0
    min_ms: float = float("inf")
    max_ms: float = 0.0
    samples: Deque[float] = field(default_factory=lambda: deque(maxlen=1000))

    def record(self, duration_ms: float) -> None:
        self.count += 1
        self.total_ms += duration_ms
        self.min_ms = min(self.min_ms, duration_ms)
        self.max_ms = max(self.max_ms, duration_ms)
        self.samples.append(duration_ms)

    def mean(self) -> float:
        return self.total_ms / self.count if self.count else 0.0

    def percentile(self, p: float) -> float:
        """Approximate percentile from the reservoir (max 1000 samples)."""
        if not self.samples:
            return 0.0
        data = sorted(self.samples)
        idx = int(math.ceil(p * len(data))) - 1
        idx = max(0, min(idx, len(data) - 1))
        return data[idx]

    def snapshot(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "count": self.count,
            "mean_ms": round(self.mean(), 2),
            "min_ms": round(self.min_ms, 2) if self.min_ms != float("inf") else 0.0,
            "max_ms": round(self.max_ms, 2),
            "p50_ms": round(self.percentile(0.50), 2),
            "p95_ms": round(self.percentile(0.95), 2),
            "p99_ms": round(self.percentile(0.99), 2),
        }


class TelemetryCollector:
    """Thread-safe collector with in-memory ring and periodic persistence."""

    def __init__(self, config: Optional[Config] = None,
                 persist_interval_s: float = 60.0):
        self._config = config or get_config()
        self._persist_interval = persist_interval_s
        self._aggregates: Dict[str, Aggregate] = {}
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._total_events = 0

    def record(self, name: str, duration_ms: float,
               payload: Optional[Dict[str, Any]] = None) -> None:
        """Log one observation. Duration in milliseconds."""
        with self._lock:
            agg = self._aggregates.get(name)
            if agg is None:
                agg = Aggregate(name=name)
                self._aggregates[name] = agg
            agg.record(duration_ms)
            self._total_events += 1

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total_events": self._total_events,
                "by_name": {n: a.snapshot() for n, a in self._aggregates.items()},
            }

    def get_aggregate(self, name: str) -> Optional[Aggregate]:
        with self._lock:
            return self._aggregates.get(name)

    # -- persistence -----------------------------------------------------------
    def persist(self) -> List[str]:
        """Write current snapshot as JSON + one CSV per metric to disk.
        Returns list of file paths written."""
        cfg = self._config
        base = Path(cfg.cache_dir) / "telemetry"
        base.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        paths: List[str] = []

        snap = self.snapshot()
        # JSON
        json_path = base / f"telemetry-{stamp}.json"
        json_path.write_text(json.dumps(snap, indent=2, default=str), encoding="utf-8")
        paths.append(str(json_path))

        # CSV per metric
        for name, agg in self._aggregates.items():
            csv_path = base / f"{name}-{stamp}.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["name", "count", "mean_ms", "min_ms", "max_ms",
                                 "p50_ms", "p95_ms", "p99_ms"])
                s = agg.snapshot()
                writer.writerow([s["name"], s["count"], s["mean_ms"], s["min_ms"],
                                 s["max_ms"], s["p50_ms"], s["p95_ms"], s["p99_ms"]])
            paths.append(str(csv_path))
        return paths

    # -- lifecycle -------------------------------------------------------------
    def start(self) -> "TelemetryCollector":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="cairo-telemetry",
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        # Final flush
        self.persist()

    def _run(self) -> None:
        while not self._stop.wait(self._persist_interval):
            try:
                self.persist()
            except Exception:
                log.exception("telemetry persist failed")

    def export_csv_bundle(self) -> Dict[str, str]:
        """Return metric_name -> CSV text for in-memory download."""
        out: Dict[str, str] = {}
        with self._lock:
            for name, agg in self._aggregates.items():
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(["name", "count", "mean_ms", "min_ms", "max_ms",
                                 "p50_ms", "p95_ms", "p99_ms"])
                s = agg.snapshot()
                writer.writerow([s["name"], s["count"], s["mean_ms"], s["min_ms"],
                                 s["max_ms"], s["p50_ms"], s["p95_ms"], s["p99_ms"]])
                out[name] = buf.getvalue()
        return out

    def reset(self) -> None:
        """Clear all aggregates (used in tests)."""
        with self._lock:
            self._aggregates.clear()
            self._total_events = 0


_COLLECTOR: Optional[TelemetryCollector] = None
_COLLECTOR_LOCK = threading.Lock()


def get_collector() -> TelemetryCollector:
    """Process-wide singleton."""
    global _COLLECTOR
    with _COLLECTOR_LOCK:
        if _COLLECTOR is None:
            _COLLECTOR = TelemetryCollector()
            _COLLECTOR.start()
        return _COLLECTOR


def reset_collector() -> None:
    global _COLLECTOR
    with _COLLECTOR_LOCK:
        if _COLLECTOR:
            _COLLECTOR.stop()
        _COLLECTOR = None


__all__ = ["Aggregate", "TelemetryCollector", "get_collector", "reset_collector"]