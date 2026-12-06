"""EventBus — the internal message backbone of Cairo.

Every subsystem (voice, HUD, scheduler, monitors, plugins, LLM
providers) communicates through this bus instead of importing each
other directly. Subscribers get typed events; the bus keeps a
bounded in-memory ring per channel for HUD replay.

Stdlib-only: handlers may be sync or coroutine functions; coroutine
handlers are scheduled on the loop passed to ``start()``. Delivery is
synchronous for in-process handlers so unit tests stay deterministic.
"""
from __future__ import annotations

import itertools
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine, Dict, List, Optional

log = logging.getLogger("cairo.events")

Handler = Callable[["Event"], Any]

# Canonical channel names so the HUD and plugins share one vocabulary.
CHANNELS = (
    "voice", "hud", "llm", "tools", "scheduler",
    "monitor", "privacy", "plugin", "system",
)


@dataclass
class Event:
    """One message on the bus."""

    channel: str
    kind: str
    payload: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    seq: int = 0
    source: str = ""

    def id(self) -> str:
        return f"{self.channel}:{self.kind}:{self.seq}"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "channel": self.channel,
            "kind": self.kind,
            "payload": self.payload,
            "ts": self.ts,
            "seq": self.seq,
            "source": self.source,
        }


class _ChannelState:
    __slots__ = ("handlers", "history", "_cap")

    def __init__(self, history_cap: int) -> None:
        self.handlers: List[Handler] = []
        self.history: List[Event] = []
        self._cap = history_cap

    def push(self, ev: Event) -> None:
        self.history.append(ev)
        if len(self.history) > self._cap:
            del self.history[: len(self.history) - self._cap]


class EventBus:
    """Bounded, replay-capable pub/sub bus. Thread-safe publishing;
    ``replay()`` returns recent events on a channel so the HUD can
    reconstruct state after a reconnect."""

    def __init__(self, history_cap: int = 200, enabled_channels: Optional[List[str]] = None):
        self._channels: Dict[str, _ChannelState] = {
            name: _ChannelState(history_cap) for name in (enabled_channels or CHANNELS)
        }
        self._seq = itertools.count(1)
        self._lock = threading.RLock()
        self._all_history: List[Event] = []
        self._all_cap = history_cap * 2
        self._loop: Optional[Any] = None
        self._subscribers: List[Handler] = []

    # -- lifecycle --------------------------------------------------------
    def start(self, loop: Optional[Any] = None) -> None:
        """Attach an event loop so coroutine handlers get scheduled."""
        self._loop = loop

    # -- subscription -----------------------------------------------------
    def subscribe(self, channel: str, handler: Handler) -> Callable[[], None]:
        """Register a handler on one channel; returns an unsubscribe fn."""
        state = self._ensure(channel)
        with self._lock:
            state.handlers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in state.handlers:
                    state.handlers.remove(handler)

        return unsubscribe

    def on_any(self, handler: Handler) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._subscribers:
                    self._subscribers.remove(handler)

        return unsubscribe

    # -- publishing ----------------------------------------------------------
    def publish(self, channel: str, kind: str, payload: Optional[Dict[str, Any]] = None,
                source: str = "") -> Event:
        ev = Event(channel=channel, kind=kind, payload=payload or {}, source=source)
        with self._lock:
            ev.seq = next(self._seq)
            state = self._ensure(channel)
            state.push(ev)
            self._all_history.append(ev)
            if len(self._all_history) > self._all_cap:
                del self._all_history[: len(self._all_history) - self._all_cap]
            handlers = list(state.handlers) + list(self._subscribers)

        for handler in handlers:
            self._dispatch(handler, ev)
        return ev

    def _dispatch(self, handler: Handler, ev: Event) -> None:
        try:
            result = handler(ev)
            if isinstance(result, Coroutine):
                if self._loop is not None and self._loop.is_running():
                    self._loop.create_task(result)
                else:  # pragma: no cover - no loop attached in tests
                    result.close()
        except Exception:
            log.exception("event handler failed on %s:%s", ev.channel, ev.kind)

    # -- replay / introspection ------------------------------------------------
    def replay(self, channel: str, since_seq: int = 0, limit: int = 200) -> List[Event]:
        """Most recent events on a channel with seq > since_seq."""
        state = self._ensure(channel)
        with self._lock:
            events = [e for e in state.history if e.seq > since_seq]
        return events[-limit:]

    def recent(self, limit: int = 50) -> List[Event]:
        with self._lock:
            return list(self._all_history[-limit:])

    def stats(self) -> Dict[str, Dict[str, int]]:
        with self._lock:
            return {
                name: {"handlers": len(s.handlers), "history": len(s.history)}
                for name, s in self._channels.items()
            }

    def _ensure(self, channel: str) -> _ChannelState:
        with self._lock:
            if channel not in self._channels:
                self._channels[channel] = _ChannelState(self._all_cap)
            return self._channels[channel]


_BUS: Optional[EventBus] = None
_BUS_LOCK = threading.Lock()


def get_bus() -> EventBus:
    """Process-wide default bus; tests may construct their own instead."""
    global _BUS
    with _BUS_LOCK:
        if _BUS is None:
            _BUS = EventBus()
        return _BUS


def reset_bus() -> None:
    global _BUS
    with _BUS_LOCK:
        _BUS = None
