"""Session and multi-turn conversation manager.

Tracks conversation lifecycles, active context slices, token budgeting,
idle auto-timeout, and persists completed sessions into the memory store.
Provides the Orchestrator and Dispatcher with a clean, single-point API
for turn state, context retrieval, and conversation switching.

Public surface:
    Turn            one complete turn (user, assistant, tools, timing)
    SessionState    lifecycle enumeration (ACTIVE, IDLE, CLOSED, LOCKED)
    Session         one conversation instance with sliding context
    SessionManager  pool of sessions, active session switcher, persistence
"""
from __future__ import annotations

import enum
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .classifier import Classification, Level
from .summarizer import SessionDigest, compress_context, summarize_session

log = logging.getLogger("cairo.core.session")


class SessionState(str, enum.Enum):
    ACTIVE = "active"
    IDLE = "idle"
    CLOSED = "closed"
    LOCKED = "locked"


@dataclass
class Turn:
    """Represents a single turn cycle within a session."""

    turn_id: str
    user_input: str
    assistant_reply: str = ""
    provider: str = "local"
    classification: Optional[Classification] = None
    tool_trace: List[Dict[str, Any]] = field(default_factory=list)
    duration_ms: float = 0.0
    ts: float = field(default_factory=time.time)
    queued_offline: bool = False
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "user_input": self.user_input,
            "assistant_reply": self.assistant_reply,
            "provider": self.provider,
            "level": self.classification.level.name if self.classification else "PUBLIC",
            "tool_trace": list(self.tool_trace),
            "duration_ms": round(self.duration_ms, 2),
            "ts": self.ts,
            "queued_offline": self.queued_offline,
            "error": self.error,
        }

    def to_messages(self) -> List[Dict[str, str]]:
        """Convert into role/content message pairs for LLM consumption."""
        msgs = [{"role": "user", "content": self.user_input}]
        if self.assistant_reply:
            msgs.append({"role": "assistant", "content": self.assistant_reply})
        return msgs


@dataclass
class Session:
    """One conversation with a bounded sliding context window.

    The session is the unit of persistence: when it closes, its turns are
    exported into the MemoryStore conversation tables via
    :meth:`SessionManager`. While active it keeps a window of recent turns
    (plus a compressed context block when history exceeds the window),
    so the LLM context budget stays bounded even in marathon sessions.
    """

    session_id: str
    title: str = ""
    state: SessionState = SessionState.ACTIVE
    started_at: float = field(default_factory=time.time)
    last_active_at: float = field(default_factory=time.time)
    turns: List[Turn] = field(default_factory=list)
    window: int = 12
    context_budget_chars: int = 2400
    level: Level = Level.PUBLIC
    metadata: Dict[str, Any] = field(default_factory=dict)

    # -- turn lifecycle -------------------------------------------------------
    def begin_turn(self, user_input: str,
                   classification: Optional[Classification] = None) -> Turn:
        """Open a new turn; refreshes the idle clock and privacy level."""
        self.last_active_at = time.time()
        if self.state in (SessionState.CLOSED, SessionState.LOCKED):
            raise RuntimeError(f"cannot begin turn on {self.state.value} session")
        if self.state == SessionState.IDLE:
            self.state = SessionState.ACTIVE
        if classification is not None:
            self.level = max(self.level, classification.level)
        turn = Turn(turn_id=uuid.uuid4().hex[:12], user_input=user_input,
                    classification=classification)
        self.turns.append(turn)
        return turn

    def finish_turn(self, turn: Turn, reply: str, provider: str,
                    duration_ms: float, tool_trace: Optional[List[Dict[str, Any]]] = None,
                    queued_offline: bool = False, error: Optional[str] = None) -> Turn:
        turn.assistant_reply = reply
        turn.provider = provider
        turn.duration_ms = duration_ms
        if tool_trace:
            turn.tool_trace = tool_trace
        turn.queued_offline = queued_offline
        turn.error = error
        self.last_active_at = time.time()
        return turn

    def mark_idle(self) -> None:
        if self.state == SessionState.ACTIVE:
            self.state = SessionState.IDLE

    def close(self) -> SessionDigest:
        self.state = SessionState.CLOSED
        return self.digest()

    # -- context --------------------------------------------------------------
    def history(self) -> List[Dict[str, str]]:
        """Full history as LLM messages, oldest first."""
        out: List[Dict[str, str]] = []
        for turn in self.turns:
            out.extend(turn.to_messages())
        return out

    def context(self, budget_chars: Optional[int] = None) -> str:
        """Budgeted context block for prompting (see summarizer)."""
        return compress_context(self.history(),
                                budget_chars=budget_chars or self.context_budget_chars,
                                keep_recent=max(2, self.window // 3))

    def idle_seconds(self) -> float:
        return max(0.0, time.time() - self.last_active_at)

    def digest(self) -> SessionDigest:
        rows: List[Dict[str, Any]] = []
        for turn in self.turns:
            rows.append({
                "role": "user", "content": turn.user_input,
                "provider": turn.provider, "ts": turn.ts,
                "level": turn.classification.level.name if turn.classification else "PUBLIC",
                "tool_calls": len(turn.tool_trace),
            })
            if turn.assistant_reply:
                rows.append({
                    "role": "assistant", "content": turn.assistant_reply,
                    "provider": turn.provider, "ts": turn.ts + 0.001,
                    "level": turn.classification.level.name if turn.classification else "PUBLIC",
                    "tool_calls": len(turn.tool_trace),
                })
        return summarize_session(rows, self.session_id, self.started_at)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "title": self.title,
            "state": self.state.value,
            "started_at": self.started_at,
            "last_active_at": self.last_active_at,
            "turns": len(self.turns),
            "level": self.level.name,
            "metadata": dict(self.metadata),
        }


class SessionManager:
    """Pool of sessions with an active-session switcher and persistence.

    Ownership model: the manager owns sessions, callers get a session and
    its lifecycle is managed via the manager's helpers. When a session
    closes (explicitly or via idle timeout) its turns are exported into
    the MemoryStore so the conversation tables mirror live history.

    Thread safety: all methods acquire a single reentrant lock. The
    manager is shared between the WebSocket thread (chat dispatch) and
    the scheduler thread (idle sweep), so every accessor is guarded.
    """

    def __init__(self, store: Optional[Any] = None,
                 idle_timeout_s: float = 900.0,
                 window: int = 12):
        import threading

        self._store = store
        self._idle_timeout = float(idle_timeout_s)
        self._window = int(window)
        self._sessions: Dict[str, Session] = {}
        self._order: List[str] = []
        self._active: Optional[str] = None
        self._lock = threading.RLock()

    # -- pool management -------------------------------------------------------
    def create(self, title: str = "", session_id: Optional[str] = None) -> Session:
        sid = session_id or uuid.uuid4().hex[:12]
        with self._lock:
            while sid in self._sessions:
                sid = uuid.uuid4().hex[:12]
            session = Session(session_id=sid, title=title,
                              window=self._window)
            self._sessions[sid] = session
            self._order.append(sid)
            if self._active is None:
                self._active = sid
        return session

    def get(self, session_id: str) -> Optional[Session]:
        with self._lock:
            return self._sessions.get(session_id)

    def active(self) -> Optional[Session]:
        with self._lock:
            if self._active is None:
                return None
            return self._sessions.get(self._active)

    def switch(self, session_id: str) -> Session:
        """Make ``session_id`` the active conversation. Creates a new one
        if the id is unknown, so chat always has somewhere to land."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                session = Session(session_id=session_id, window=self._window)
                self._sessions[session_id] = session
                self._order.append(session_id)
            self._active = session_id
            return session

    def close(self, session_id: str) -> Optional[SessionDigest]:
        """Close one session; returns its digest (None if unknown)."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            digest = session.close()
            self._persist(digest, session)
            del self._sessions[session_id]
            if session_id in self._order:
                self._order.remove(session_id)
            if self._active == session_id:
                self._active = self._order[0] if self._order else None
        return digest

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._sessions[sid].to_dict() for sid in self._order]

    # -- idle sweep ------------------------------------------------------------
    def sweep_idle(self) -> List[str]:
        """Mark idle sessions and close ones past the idle timeout.

        Returns the ids closed by this sweep so the caller can audit or
        notify. Safe to call on every scheduler tick.
        """
        closed: List[str] = []
        with self._lock:
            for sid in list(self._order):
                session = self._sessions[sid]
                if session.idle_seconds() < self._idle_timeout:
                    continue
                if session.state == SessionState.ACTIVE:
                    session.mark_idle()
                elif session.state == SessionState.IDLE:
                    digest = session.close()
                    self._persist(digest, session)
                    closed.append(sid)
        for sid in closed:
            with self._lock:
                self._sessions.pop(sid, None)
                if sid in self._order:
                    self._order.remove(sid)
                if self._active == sid:
                    self._active = self._order[0] if self._order else None
        return closed

    # -- persistence -----------------------------------------------------------
    def _persist(self, digest: Optional[SessionDigest], session: Session) -> None:
        if self._store is None or digest is None:
            return
        try:
            title = session.title or f"session {session.session_id}"
            conv_id = self._store.start_conversation(title)
            for turn in session.turns:
                level = (turn.classification.level.name
                         if turn.classification else "PUBLIC")
                self._store.add_message(conv_id, "user", turn.user_input,
                                        turn.provider, level)
                if turn.assistant_reply:
                    self._store.add_message(conv_id, "assistant",
                                            turn.assistant_reply,
                                            turn.provider, level)
            log.debug("persisted session %s -> %s", session.session_id, conv_id)
        except Exception:
            log.exception("session persistence failed for %s", session.session_id)

    # -- introspection -----------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            states: Dict[str, int] = {}
            for session in self._sessions.values():
                states[session.state.value] = states.get(session.state.value, 0) + 1
            return {
                "sessions": len(self._sessions),
                "active": self._active,
                "idle_timeout_s": self._idle_timeout,
                "turns_total": sum(len(s.turns) for s in self._sessions.values()),
                "states": states,
            }


__all__ = ["SessionState", "Turn", "Session", "SessionManager"]
