"""WS RPC dispatcher: maps HUD WebSocket frames to local Cairo services.

The :class:`WSServer` passes every authenticated JSON frame to one
callback; :class:`RPCDispatcher` *is* that callback. Frames are routed
by their ``type`` field (the RPC method name), parameters arrive in
``payload``, and each reply is a single ``rpc.response`` frame tagged
with the request's ``req_id`` so the HUD can correlate:

    -> {"type": "tasks.list", "payload": {...}, "req_id": "<uuid>"}
    <- {"type": "rpc.response",
        "payload": {"ok": true, "rpc": "tasks.list", "result": [...]},
        "req_id": "<uuid>"}

Endpoints (grouped by area):

* ``hud.hello``         — service identity, endpoint list, tool names.
* ``chat.*``             — local conversation history, search, export and turns.
* ``tasks.*``           — SQLite-backed :class:`TaskBoard` (create/list/update/stats).
* ``routines.*``        — :class:`RoutineStore` CRUD, due list, report.
* ``notes.*``           — :class:`SnippetStore` search / create / stats.
* ``workspace.*``       — bounded local file/content search and index refresh.
* ``metrics.get``       — aggregated store / engine / audit statistics.
* ``adb.*``             — local device status and user-confirmed SMS actions.
* ``settings.get/set``  — whitelisted config + runtime HUD settings.
* ``rules.*``           — :class:`AutomationEngine` list/add/toggle/remove/fire.

Every successful or failed RPC is recorded in the hash-chained audit
log when an :class:`AuditLogger` is attached, so the HUD's telemetry
panel and the compliance trail stay consistent.
"""
from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.server.rpc")


# ---------------------------------------------------------------------------
# Task board (in-memory by default, SQLite-backed in the application)
# ---------------------------------------------------------------------------

@dataclass
class TaskItem:
    """One unit of tracked work on the HUD task panel."""

    id: str
    title: str
    status: str = "todo"          # todo | doing | done | blocked
    priority: int = 2             # 1 (low) .. 3 (high)
    notes: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    due_at: Optional[float] = None
    tags: List[str] = field(default_factory=list)
    completed_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "priority": self.priority,
            "notes": self.notes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "due_at": self.due_at,
            "tags": list(self.tags),
            "completed_at": self.completed_at,
        }


_TASK_STATUSES = ("todo", "doing", "done", "blocked")


class TaskBoard:
    """Thread-safe task list with optional SQLite persistence."""

    def __init__(self, store: Optional[Any] = None) -> None:
        self._lock = threading.RLock()
        self._tasks: Dict[str, TaskItem] = {}
        self._store = store

    @staticmethod
    def _normalize_due_at(value: Any) -> Optional[float]:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ValueError("due_at must be an ISO date/time or Unix timestamp")
        if isinstance(value, (int, float)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("due_at timestamp must be positive and finite")
            return float(value)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value).timestamp()
            except ValueError as exc:
                raise ValueError("due_at must be an ISO date/time") from exc
        raise ValueError("due_at must be an ISO date/time or Unix timestamp")

    @staticmethod
    def _normalize_tags(value: Any) -> List[str]:
        if not isinstance(value, list):
            raise ValueError("tags must be a list of strings")
        if len(value) > 20 or any(not isinstance(tag, str) for tag in value):
            raise ValueError("tags must contain at most 20 strings")
        tags = []
        for tag in value:
            clean = tag.strip()
            if not clean or len(clean) > 40:
                raise ValueError("tags must be 1-40 non-empty characters")
            if clean.casefold() not in {item.casefold() for item in tags}:
                tags.append(clean)
        return tags

    def _get_item(self, task_id: str) -> Optional[TaskItem]:
        if self._store is not None:
            raw = self._store.get(task_id)
            return TaskItem(**raw) if raw else None
        item = self._tasks.get(task_id)
        return TaskItem(**item.to_dict()) if item else None

    def _save_item(self, item: TaskItem) -> None:
        if self._store is not None:
            self._store.save(item.to_dict())
        else:
            self._tasks[item.id] = item

    def create(self, title: str, priority: int = 2,
               notes: str = "", due_at: Any = None,
               tags: Optional[List[str]] = None) -> Dict[str, Any]:
        if not isinstance(title, str) or not title.strip():
            raise ValueError("task title must not be empty")
        clean_title = title.strip()
        if len(clean_title) > 200:
            raise ValueError("task title exceeds 200 characters")
        if isinstance(priority, bool) or not isinstance(priority, int) or priority not in (1, 2, 3):
            raise ValueError("priority must be 1, 2, or 3")
        if not isinstance(notes, str) or len(notes) > 5000:
            raise ValueError("notes must be a string of at most 5000 characters")
        tid = f"task_{uuid.uuid4().hex[:10]}"
        now = time.time()
        item = TaskItem(
            id=tid, title=clean_title, priority=priority,
            notes=notes, created_at=now, updated_at=now,
            due_at=self._normalize_due_at(due_at),
            tags=self._normalize_tags(tags or []),
        )
        with self._lock:
            if self._store is not None:
                self._store.create(item.to_dict())
            else:
                self._tasks[tid] = item
        return item.to_dict()

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            t = self._get_item(task_id)
            return t.to_dict() if t else None

    def list(self, status: Optional[str] = None,
             limit: int = 100, priority: Optional[int] = None,
             query: str = "") -> List[Dict[str, Any]]:
        if status and status not in _TASK_STATUSES:
            raise ValueError(f"status must be one of {_TASK_STATUSES}")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        if priority is not None and (
                isinstance(priority, bool) or priority not in (1, 2, 3)):
            raise ValueError("priority must be 1, 2, or 3")
        if self._store is not None:
            return self._store.list(status, limit, priority, query)
        with self._lock:
            items = list(self._tasks.values())
        items.sort(key=lambda t: (-t.priority, t.created_at))
        if status:
            items = [t for t in items if t.status == status]
        if priority is not None:
            items = [t for t in items if t.priority == priority]
        clean_query = query.strip().casefold()
        if clean_query:
            items = [t for t in items
                     if clean_query in f"{t.title} {t.notes} {' '.join(t.tags)}".casefold()]
        return [t.to_dict() for t in items[:limit]]

    def update(self, task_id: str, **fields: Any) -> Dict[str, Any]:
        allowed = {"status", "priority", "notes", "title", "due_at", "tags"}
        invalid = set(fields) - allowed
        if invalid:
            raise ValueError(f"fields not updatable: {sorted(invalid)}")
        with self._lock:
            item = self._get_item(task_id)
            if item is None:
                raise KeyError(f"unknown task: {task_id}")
            if "status" in fields:
                st = str(fields["status"]).lower()
                if st not in _TASK_STATUSES:
                    raise ValueError(
                        f"status must be one of {_TASK_STATUSES}")
                item.status = st
                item.completed_at = time.time() if st == "done" else None
            if "priority" in fields:
                priority = fields["priority"]
                if isinstance(priority, bool) or not isinstance(priority, int) or priority not in (1, 2, 3):
                    raise ValueError("priority must be 1, 2, or 3")
                item.priority = priority
            if "notes" in fields:
                if not isinstance(fields["notes"], str) or len(fields["notes"]) > 5000:
                    raise ValueError("notes must be a string of at most 5000 characters")
                item.notes = fields["notes"]
            if "title" in fields:
                title = fields["title"]
                if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
                    raise ValueError("title must contain 1-200 characters")
                item.title = title.strip()
            if "due_at" in fields:
                item.due_at = self._normalize_due_at(fields["due_at"])
            if "tags" in fields:
                item.tags = self._normalize_tags(fields["tags"])
            item.updated_at = time.time()
            self._save_item(item)
            return item.to_dict()

    def delete(self, task_id: str) -> bool:
        with self._lock:
            if self._store is not None:
                return self._store.delete(task_id)
            return self._tasks.pop(task_id, None) is not None

    def stats(self) -> Dict[str, Any]:
        if self._store is not None:
            return self._store.stats()
        with self._lock:
            by_status: Dict[str, int] = {}
            for t in self._tasks.values():
                by_status[t.status] = by_status.get(t.status, 0) + 1
            total = len(self._tasks)
            now = time.time()
            today = datetime.now().date()
            overdue = sum(1 for task in self._tasks.values()
                          if task.due_at is not None and task.due_at < now
                          and task.status not in ("done", "blocked"))
            due_today = sum(1 for task in self._tasks.values()
                           if task.due_at is not None
                           and datetime.fromtimestamp(task.due_at).date() == today
                           and task.status not in ("done", "blocked"))
            done = by_status.get("done", 0)
            return {
                "total": total, "by_status": by_status,
                "overdue": overdue, "due_today": due_today,
                "completion_rate": round(done / total, 3) if total else 0.0,
            }


class RPCDispatcher:
    """Routes HUD RPC frames to local services.

    Injected collaborators are all optional; missing pieces degrade
    gracefully (a ``chat.send`` without an orchestrator records the
    message and reports the absence instead of failing the frame).
    Pass ``dispatcher.frame_handler`` to :class:`WSServer`::

        WSServer(cfg, on_message=dispatcher.frame_handler)
    """

    #: method names advertised by ``hud.hello`` and by tests.
    ENDPOINTS = (
        "hud.hello",
        "hello",
        "chat.send", "chat.new", "chat.sessions", "chat.history",
        "chat.delete", "chat.export",
        "offline.pending", "offline.resolve",
        "tasks.create", "tasks.list", "tasks.get", "tasks.update", "tasks.delete",
        "tasks.stats",
        "routines.list", "routines.get", "routines.create", "routines.update",
        "routines.delete", "routines.complete", "routines.due",
        "routines.due_today", "routines.report",
        "notes.list", "notes.get", "notes.search", "notes.create", "notes.stats",
        "workspace.search", "workspace.refresh", "workspace.stats",
        "metrics.get", "metrics.export",
        "adb.status", "adb.list", "adb.get", "adb.sms.status", "adb.sms.send",
        "settings.get", "settings.set",
        "settings.patch",
        "rules.list", "rules.get", "rules.add", "rules.create",
        "rules.update", "rules.toggle", "rules.remove", "rules.delete",
        "rules.fire_event", "rules.test", "rules.stats",
        "diagnostics.run",
    )

    #: config fields the HUD may mutate live (everything else is read-only).
    SETTABLE_CONFIG_KEYS = frozenset({"prefer_local_for_public"})

    def __init__(self,
                 config: Optional[Config] = None,
                 orchestrator: Optional[Any] = None,
                 bus: Optional[Any] = None,
                 audit: Optional[Any] = None,
                 rules_engine: Optional[Any] = None,
                 rag_index: Optional[Any] = None,
                 knowledge: Optional[Any] = None,
                 routines: Optional[Any] = None,
                 snippets: Optional[Any] = None,
                 workspace_index: Optional[Any] = None,
                 tasks: Optional[TaskBoard] = None,
                 fleet: Optional[Any] = None,
                 context: Optional[Any] = None,
                 tool_registry: Optional[Any] = None,
                 telemetry: Optional[Any] = None,
                 memory_store: Optional[Any] = None):
        self.config = config or get_config()
        self.orchestrator = orchestrator
        self.bus = bus
        self.audit = audit
        self.rules_engine = rules_engine
        self.rag_index = rag_index
        self.knowledge = knowledge
        self.routines = routines
        self.snippets = snippets
        self.workspace_index = workspace_index
        self._owned_stores: List[Any] = []
        if tasks is not None:
            self.tasks = tasks
        else:
            from ..memory.tasks import TaskStore
            task_store = TaskStore(config=self.config)
            self.tasks = TaskBoard(store=task_store)
            self._owned_stores.append(task_store)
        self._memory_store: Optional[Any] = memory_store
        self.fleet = fleet
        self.context = context
        self.tool_registry = tool_registry
        self.telemetry = telemetry
        self._hud_settings: Dict[str, Any] = {"theme": "dark"}
        self._settings_lock = threading.Lock()
        self._started = time.time()
        self._chat_threads: List[threading.Thread] = []
        self._chat_lock = threading.Lock()
        self._conversation_lock = threading.RLock()
        self._active_conversation_id: Optional[str] = None
        self._handlers = {
            "hud.hello": self._h_hello,
            "hello": self._h_hello,
            "chat.send": self._h_chat_send,
            "chat.new": self._h_chat_new,
            "chat.sessions": self._h_chat_sessions,
            "chat.history": self._h_chat_history,
            "chat.delete": self._h_chat_delete,
            "chat.export": self._h_chat_export,
            "offline.pending": self._h_offline_pending,
            "offline.resolve": self._h_offline_resolve,
            "tasks.create": self._h_task_create,
            "tasks.list": self._h_task_list,
            "tasks.get": self._h_task_get,
            "tasks.update": self._h_task_update,
            "tasks.delete": self._h_task_delete,
            "tasks.stats": self._h_task_stats,
            "routines.list": self._h_routines_list,
            "routines.get": self._h_routines_get,
            "routines.create": self._h_routines_create,
            "routines.update": self._h_routines_update,
            "routines.delete": self._h_routines_delete,
            "routines.complete": self._h_routines_complete,
            "routines.due": self._h_routines_due,
            "routines.due_today": self._h_routines_due,
            "routines.report": self._h_routines_report,
            "notes.list": self._h_notes_list,
            "notes.get": self._h_notes_get,
            "notes.search": self._h_notes_search,
            "notes.create": self._h_notes_create,
            "notes.stats": self._h_notes_stats,
            "workspace.search": self._h_workspace_search,
            "workspace.refresh": self._h_workspace_refresh,
            "workspace.stats": self._h_workspace_stats,
            "metrics.get": self._h_metrics,
            "metrics.export": self._h_metrics_export,
            "adb.status": self._h_adb_status,
            "adb.list": self._h_adb_list,
            "adb.get": self._h_adb_status,
            "adb.sms.status": self._h_adb_sms_status,
            "adb.sms.send": self._h_adb_sms_send,
            "settings.get": self._h_settings_get,
            "settings.set": self._h_settings_set,
            "settings.patch": self._h_settings_patch,
            "rules.list": self._h_rules_list,
            "rules.get": self._h_rules_get,
            "rules.add": self._h_rules_add,
            "rules.create": self._h_rules_add,
            "rules.update": self._h_rules_update,
            "rules.toggle": self._h_rules_toggle,
            "rules.remove": self._h_rules_remove,
            "rules.delete": self._h_rules_remove,
            "rules.fire_event": self._h_rules_fire_event,
            "rules.test": self._h_rules_fire_event,
            "rules.stats": self._h_rules_stats,
            "diagnostics.run": self._h_diagnostics,
        }

    # -- lazy default stores ----------------------------------------------------
    def _routines_store(self) -> Any:
        if self.routines is None:
            from ..memory.routines import RoutineStore
            self.routines = RoutineStore(config=self.config)
            self._owned_stores.append(self.routines)
        return self.routines

    def _snippets_store(self) -> Any:
        if self.snippets is None:
            from ..memory.snippets import SnippetStore
            self.snippets = SnippetStore(config=self.config)
            self._owned_stores.append(self.snippets)
        return self.snippets

    def _workspace_store(self) -> Any:
        if self.workspace_index is None:
            from ..memory.workspace_index import WorkspaceIndex
            self.workspace_index = WorkspaceIndex(config=self.config)
            self._owned_stores.append(self.workspace_index)
        return self.workspace_index

    def _conversation_store(self) -> Any:
        if self._memory_store is None:
            from ..memory.store import MemoryStore
            self._memory_store = MemoryStore(config=self.config)
            self._owned_stores.append(self._memory_store)
        return self._memory_store

    def close(self) -> None:
        """Close SQLite stores created lazily by this dispatcher."""
        stores, self._owned_stores = self._owned_stores, []
        for store in reversed(stores):
            try:
                store.close()
            except Exception:
                log.exception("failed to close dispatcher store %s", type(store).__name__)

    def _fleet(self) -> Any:
        if self.fleet is None:
            from ..tools.adb import MockFleet
            self.fleet = MockFleet()
        return self.fleet


    # -- frame entry points ------------------------------------------------------
    def frame_handler(self, conn: Any, obj: Dict[str, Any]) -> None:
        """WSServer ``on_message`` callback: route, then reply on the socket."""
        method = str(obj.get("type", ""))
        params = obj.get("payload") or {}
        req_id = str(obj.get("req_id", ""))
        if method == "chat.send":
            # Synchronous ack now; the final answer arrives as chat.reply
            # once the orchestration turn completes in its worker thread.
            resp = self.dispatch(method, params, conn=conn)
        else:
            resp = self.dispatch(method, params)
        conn.send_event("rpc.response", resp, req_id=req_id)

    def dispatch(self, method: str,
                 params: Optional[Dict[str, Any]] = None,
                 conn: Optional[Any] = None) -> Dict[str, Any]:
        """Pure, socket-free dispatch — the unit that tests drive."""
        params = params or {}
        started = time.time()
        ok, payload, error = True, None, ""
        handler = self._handlers.get(method)
        if handler is None:
            ok, error = False, f"unknown rpc method: {method}"
            payload = {"known": list(self.ENDPOINTS)}
        else:
            try:
                if method == "chat.send":
                    payload = handler(params, conn)
                else:
                    payload = handler(params)
            except KeyError as exc:
                ok, error = False, str(exc)
            except (ValueError, TypeError) as exc:
                ok, error = False, f"bad params: {exc}"
            except Exception as exc:  # never let a handler kill the session
                log.exception("rpc %s failed", method)
                ok, error = False, f"{method} failed: {exc}"
        result: Dict[str, Any] = {
            "ok": ok,
            "rpc": method,
            "result": payload if ok else None,
            "error": error,
            "elapsed_ms": round((time.time() - started) * 1000, 1),
            "ts": started,
        }
        if not ok and isinstance(payload, dict) and "known" in payload:
            result["known"] = payload["known"]  # hint for HUD autocomplete
        self._audit_record(method, ok, error)
        if self.telemetry is not None:
            metric_name = f"rpc.{method}" if method in self._handlers else "rpc.unknown"
            try:
                self.telemetry.record(metric_name, result["elapsed_ms"])
            except Exception:
                log.exception("telemetry record failed for %s", metric_name)
        if self.bus is not None:
            self.bus.publish(
                "hud", "rpc", {"method": method, "ok": ok,
                                "elapsed_ms": result["elapsed_ms"]},
                source="rpc_dispatcher")
        return result

    def _audit_record(self, method: str, ok: bool, error: str) -> None:
        if self.audit is None:
            return
        try:
            from ..core.audit import AuditSeverity
            self.audit.record(
                AuditSeverity.INFO if ok else AuditSeverity.WARNING,
                subsystem="ws", actor="hud",
                action=f"rpc.{method}",
                details={"ok": ok, "error": error})
        except Exception:
            log.error("audit record failed for rpc.%s", method, exc_info=True)

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until all in-flight chat turns finish (test helper)."""
        with self._chat_lock:
            threads = list(self._chat_threads)
        for t in threads:
            t.join(timeout)
        return all(not t.is_alive() for t in threads)


    # -- hud.hello -------------------------------------------------------------
    def _h_hello(self, p: Dict[str, Any]) -> Dict[str, Any]:
        tools = self.tool_registry.names() if self.tool_registry else []
        return {
            "service": "cairo",
            "version": "1.0",
            "endpoints": list(self.ENDPOINTS),
            "tools": tools,
            "orchestrator_attached": self.orchestrator is not None,
            "rules_engine_attached": self.rules_engine is not None,
            "uptime_s": round(time.time() - self._started, 1),
            "ws_heartbeat_interval": self.config.ws_heartbeat_interval,
        }

    # -- chat.send ---------------------------------------------------------------
    def _h_chat_send(self, p: Dict[str, Any],
                     conn: Optional[Any] = None) -> Dict[str, Any]:
        text = str(p.get("text", "")).strip()
        if not text:
            raise ValueError("'text' is required")
        turn_id = f"turn_{uuid.uuid4().hex[:10]}"
        from ..core.classifier import classify_request
        classification = classify_request(text)
        level = classification.level.name
        store = self._conversation_store()
        requested_id = str(p.get("session_id") or "").strip()
        with self._conversation_lock:
            if requested_id:
                if store.get_conversation(requested_id) is None:
                    raise KeyError(f"unknown conversation: {requested_id}")
                conversation_id = requested_id
            elif (self._active_conversation_id
                  and store.get_conversation(self._active_conversation_id)):
                conversation_id = self._active_conversation_id
            else:
                conversation_id = store.start_conversation()
            self._active_conversation_id = conversation_id
            conversation = store.get_conversation(conversation_id)
            if conversation and not conversation["title"]:
                store.set_conversation_title(
                    conversation_id, text[:80].strip() or "New conversation")
            store.add_message(conversation_id, "user", text, level=level)
        if self.context is not None:
            self.context.add_message("user", text)
        if self.orchestrator is None:
            return {"turn_id": turn_id, "accepted": False,
                    "session_id": conversation_id,
                    "note": "no LLM orchestrator attached; message recorded"}
        target = conn  # push chat.reply when the turn completes

        def _run() -> None:
            try:
                outcome = asyncio.run(self.orchestrator.run_turn(text))
            except Exception as exc:
                log.exception("chat turn failed")
                answer, provider, trace = f"turn failed: {exc}", "error", []
            else:
                answer = getattr(outcome, "answer", str(outcome))
                provider = getattr(outcome, "provider", "")
                trace = getattr(outcome, "tool_trace", []) or []
            if store.get_conversation(conversation_id) is not None:
                try:
                    store.add_message(
                        conversation_id, "assistant", answer,
                        provider=str(provider), level=level)
                except Exception:
                    log.exception("could not persist assistant response for %s",
                                  conversation_id)
            if self.context is not None:
                self.context.add_message("assistant", answer)
            if target is not None:
                target.send_event("chat.reply", {
                    "turn_id": turn_id, "answer": answer,
                    "provider": provider, "tool_trace": trace,
                    "session_id": conversation_id,
                })
        t = threading.Thread(target=_run, name=f"chat-{turn_id}",
                             daemon=True)
        with self._chat_lock:
            self._chat_threads.append(t)
        t.start()
        return {"turn_id": turn_id, "accepted": True,
                "session_id": conversation_id,
                "note": "turn running; answer will arrive as chat.reply"}

    def _h_chat_new(self, p: Dict[str, Any]) -> Dict[str, Any]:
        title = str(p.get("title", "")).strip()
        with self._conversation_lock:
            conversation_id = self._conversation_store().start_conversation(title)
            self._active_conversation_id = conversation_id
        return {"session_id": conversation_id}

    def _h_chat_sessions(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        return self._conversation_store().list_conversations(
            query=str(p.get("query", "")),
            limit=int(p.get("limit", 50)),
            offset=int(p.get("offset", 0)))

    def _h_chat_history(self, p: Dict[str, Any]) -> Dict[str, Any]:
        conversation_id = str(p.get("session_id", "")).strip()
        if not conversation_id:
            raise KeyError("'session_id' is required")
        before = p.get("before")
        if before is not None:
            before = int(before)
        return self._conversation_store().conversation_history(
            conversation_id,
            limit=int(p.get("limit", 100)),
            before=before)

    def _h_chat_delete(self, p: Dict[str, Any]) -> Dict[str, Any]:
        conversation_id = str(p.get("session_id", "")).strip()
        if not conversation_id:
            raise KeyError("'session_id' is required")
        removed = self._conversation_store().delete_conversation(conversation_id)
        if not removed:
            raise KeyError(f"unknown conversation: {conversation_id}")
        with self._conversation_lock:
            if self._active_conversation_id == conversation_id:
                self._active_conversation_id = None
        return {"session_id": conversation_id, "removed": True}

    def _h_chat_export(self, p: Dict[str, Any]) -> Dict[str, Any]:
        conversation_id = str(p.get("session_id", "")).strip()
        if not conversation_id:
            raise KeyError("'session_id' is required")
        return self._conversation_store().export_conversation(conversation_id)

    def _h_offline_pending(self, p: Dict[str, Any]) -> Dict[str, Any]:
        items = self._conversation_store().offline_pending()
        return {"count": len(items), "items": items}

    def _h_offline_resolve(self, p: Dict[str, Any]) -> Dict[str, Any]:
        queue_id = str(p.get("id", "")).strip()
        if not queue_id:
            raise KeyError("'id' is required")
        if not self._conversation_store().offline_mark_resolved(queue_id):
            raise KeyError(f"unknown or already resolved offline item: {queue_id}")
        return {"id": queue_id, "resolved": True}

    # -- tasks.* -----------------------------------------------------------------
    def _h_task_create(self, p: Dict[str, Any]) -> Dict[str, Any]:
        return self.tasks.create(
            title=str(p.get("title", "")),
            priority=int(p.get("priority", 2)),
            notes=str(p.get("notes", "")),
            due_at=p.get("due_at"),
            tags=p.get("tags") or [])

    def _h_task_list(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        return self.tasks.list(status=p.get("status") or None,
                               limit=int(p.get("limit", 100)),
                               priority=(int(p["priority"])
                                         if p.get("priority") not in (None, "") else None),
                               query=str(p.get("query", "")))

    def _h_task_get(self, p: Dict[str, Any]) -> Dict[str, Any]:
        tid = str(p.get("id", ""))
        if not tid:
            raise KeyError("'id' is required")
        item = self.tasks.get(tid)
        if item is None:
            raise KeyError(f"unknown task: {tid}")
        return item

    def _h_task_update(self, p: Dict[str, Any]) -> Dict[str, Any]:
        tid = str(p.get("id", ""))
        if not tid:
            raise KeyError("'id' is required")
        fields = {k: p[k] for k in (
            "status", "priority", "notes", "title", "due_at", "tags")
                  if k in p}
        if not fields:
            raise ValueError("no updatable fields supplied "
                             "(status/priority/notes/title/due_at/tags)")
        try:
            return self.tasks.update(tid, **fields)
        except KeyError:
            raise

    def _h_task_stats(self, p: Dict[str, Any]) -> Dict[str, Any]:
        return self.tasks.stats()

    def _h_task_delete(self, p: Dict[str, Any]) -> Dict[str, Any]:
        task_id = str(p.get("id", ""))
        if not task_id:
            raise KeyError("'id' is required")
        return {"id": task_id, "removed": self.tasks.delete(task_id)}

    # -- routines.* -----------------------------------------------------------------
    def _h_routines_list(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        return self._routines_store().list_routines(
            active_only=bool(p.get("active_only", False)),
            category=p.get("category") or None,
            query=str(p.get("query", "")))

    def _h_routines_get(self, p: Dict[str, Any]) -> Dict[str, Any]:
        routine_id = str(p.get("id", ""))
        if not routine_id:
            raise KeyError("'id' is required")
        routine = self._routines_store().get_routine(routine_id)
        if routine is None:
            raise KeyError(f"unknown routine: {routine_id}")
        return routine

    def _h_routines_create(self, p: Dict[str, Any]) -> Dict[str, Any]:
        title = str(p.get("title", "")).strip()
        if not title:
            raise ValueError("'title' is required")
        return self._routines_store().create_routine(
            title=title,
            category=str(p.get("category", "routine")),
            frequency=str(p.get("frequency", "daily")),
            time_of_day=str(p.get("time_of_day", "")),
            target=int(p.get("target", 1)))

    def _h_routines_update(self, p: Dict[str, Any]) -> Dict[str, Any]:
        routine_id = str(p.get("id", ""))
        if not routine_id:
            raise KeyError("'id' is required")
        fields = {k: p[k] for k in (
            "title", "category", "frequency", "weekday_mask",
            "time_of_day", "target", "active") if k in p}
        if not fields:
            raise ValueError("no routine fields supplied")
        routine = self._routines_store().update_routine(routine_id, **fields)
        if routine is None:
            raise KeyError(f"unknown routine: {routine_id}")
        return routine

    def _h_routines_delete(self, p: Dict[str, Any]) -> Dict[str, Any]:
        routine_id = str(p.get("id", ""))
        if not routine_id:
            raise KeyError("'id' is required")
        return {"id": routine_id,
                "removed": self._routines_store().delete_routine(routine_id)}

    def _h_routines_complete(self, p: Dict[str, Any]) -> Dict[str, Any]:
        rid = str(p.get("id", ""))
        if not rid:
            raise KeyError("'id' is required")
        try:
            return self._routines_store().log_completion(
                rid, note=str(p.get("note", "")),
                rating=int(p.get("rating", 0)))
        except KeyError:
            raise
        except ValueError as exc:
            raise ValueError(f"invalid rating: {exc}")

    def _h_routines_due(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        return self._routines_store().due_today()

    def _h_routines_report(self, p: Dict[str, Any]) -> Dict[str, Any]:
        return self._routines_store().export_report()

    # -- notes.* -------------------------------------------------------------------
    def _h_notes_search(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        q = str(p.get("query", "")).strip()
        if not q:
            raise ValueError("'query' is required")
        return self._snippets_store().search(q, limit=int(p.get("limit", 10)))

    def _h_notes_list(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        return self._snippets_store().list_snippets(
            tag=p.get("tag") or None,
            pinned_only=bool(p.get("pinned_only", False)),
            query=str(p.get("query", "")),
        )[:max(1, min(500, int(p.get("limit", 50))))]

    def _h_notes_get(self, p: Dict[str, Any]) -> Dict[str, Any]:
        snippet_id = str(p.get("id", ""))
        if not snippet_id:
            raise KeyError("'id' is required")
        snippet = self._snippets_store().get(snippet_id)
        if snippet is None:
            raise KeyError(f"unknown note: {snippet_id}")
        return snippet

    def _h_notes_create(self, p: Dict[str, Any]) -> Dict[str, Any]:
        title = str(p.get("title", "")).strip()
        content = str(p.get("content", ""))
        if not title:
            raise ValueError("'title' is required")
        if not content:
            raise ValueError("'content' is required")
        return self._snippets_store().create(
            title=title, content=content,
            language=str(p.get("language", "text")),
            tags=p.get("tags") or [])

    def _h_notes_stats(self, p: Dict[str, Any]) -> Dict[str, Any]:
        return self._snippets_store().stats()

    # -- workspace.* ------------------------------------------------------------
    def _h_workspace_search(self, p: Dict[str, Any]) -> Dict[str, Any]:
        query = str(p.get("query", "")).strip()
        if not query:
            raise ValueError("'query' is required")
        mode = str(p.get("mode", "both")).lower()
        if mode not in {"paths", "content", "both"}:
            raise ValueError("mode must be paths, content, or both")
        limit = int(p.get("limit", 50))
        index = self._workspace_store()
        result: Dict[str, Any] = {"query": query, "mode": mode}
        if mode in {"paths", "both"}:
            result["files"] = [entry.to_dict()
                               for entry in index.search(query, limit=limit)]
        if mode in {"content", "both"}:
            result["content"] = index.search_content(query, limit=limit)
        return result

    def _h_workspace_refresh(self, p: Dict[str, Any]) -> Dict[str, Any]:
        index = self._workspace_store()
        extensions = p.get("extensions")
        if extensions is not None and not isinstance(extensions, list):
            raise ValueError("'extensions' must be a list")
        updated = index.refresh(extensions=extensions)
        return {"updated": updated, "stats": index.stats()}

    def _h_workspace_stats(self, p: Dict[str, Any]) -> Dict[str, Any]:
        return self._workspace_store().stats()

    # -- metrics.get ------------------------------------------------------------------
    def _h_metrics(self, p: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if self.audit is not None:
            last = self.audit.last()
            recent = [event.to_dict() for event in self.audit.query(limit=20)]
            minute_ago = time.time() - 60
            out["audit"] = {"events": len(self.audit),
                            "total_events": len(self.audit),
                            "events_last_minute": len(self.audit.query(
                                since=minute_ago, limit=10000)),
                            "recent_events": recent,
                            "last_hash_ok": bool(last and last.valid_hash),
                            "last_event": (last.to_dict() if last else None)}
        if self.rag_index is not None:
            try:
                out["rag"] = self.rag_index.status()
            except Exception:
                out["rag"] = {"error": "rag status unavailable"}
        if self.knowledge is not None:
            out["knowledge"] = self.knowledge.stats()
        out["routines"] = self._routines_store().stats()
        out["snippets"] = self._snippets_store().stats()
        if self.rules_engine is not None:
            out["rules"] = self.rules_engine.stats()
        out["tasks"] = self.tasks.stats()
        out["context"] = self.context.stats() if self.context else None
        if self.telemetry is not None:
            out["telemetry"] = self.telemetry.snapshot()
        return out

    def _h_metrics_export(self, p: Dict[str, Any]) -> Dict[str, Any]:
        export_format = str(p.get("format", "json")).lower()
        if export_format == "json":
            payload = self.telemetry.snapshot() if self.telemetry else {}
            return {"format": "json", "content": payload}
        if export_format == "csv":
            payload = self.telemetry.export_csv() if self.telemetry else (
                "name,count,mean_ms,min_ms,max_ms,p50_ms,p95_ms,p99_ms\n")
            return {"format": "csv", "content": payload}
        raise ValueError("format must be json or csv")

    def _h_diagnostics(self, p: Dict[str, Any]) -> Dict[str, Any]:
        from ..core.diagnostics import Diagnostics
        return Diagnostics(self.config).run().to_dict()

    # -- adb.status ---------------------------------------------------------------------
    def _h_adb_status(self, p: Dict[str, Any]) -> Dict[str, Any]:
        serial = str(p.get("serial", ""))
        return self._fleet().status(serial)

    def _h_adb_list(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        fleet = self._fleet()
        if hasattr(fleet, "devices_list"):
            result = fleet.devices_list()
            return result.get("devices", [])
        return self._h_adb_status(p).get("fleet", [])

    def _h_adb_sms_status(self, p: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "enabled": bool(self.config.adb_allow_sms),
            "requires_local_confirmation": True,
        }

    def _h_adb_sms_send(self, p: Dict[str, Any]) -> Dict[str, Any]:
        if p.get("confirmed") is not True:
            raise ValueError("SMS requires explicit confirmation in the local HUD")
        from ..tools.adb import send_sms
        result = send_sms(
            serial=str(p.get("serial", "")),
            number=str(p.get("number", "")),
            body=p.get("body", ""),
            config=self.config,
            confirmed=True,
        )
        if result.get("error"):
            raise ValueError(result["error"])
        return result

    # -- settings.* ------------------------------------------------------------------
    def _h_settings_get(self, p: Dict[str, Any]) -> Dict[str, Any]:
        with self._settings_lock:
            hud = dict(self._hud_settings)
        return {"hud": hud, "host": self.config.host,
                "http_port": self.config.http_port,
                "ws_port": self.config.ws_port,
                "ws_heartbeat_interval": self.config.ws_heartbeat_interval,
                "config": {k: getattr(self.config, k)
                           for k in self.SETTABLE_CONFIG_KEYS}}

    def _h_settings_patch(self, p: Dict[str, Any]) -> Dict[str, Any]:
        updates = p.get("settings", p)
        if not isinstance(updates, dict) or not updates:
            raise ValueError("settings patch must be a non-empty object")
        allowed = self.SETTABLE_CONFIG_KEYS | {"theme", "accent"}
        invalid = set(updates) - allowed
        if invalid:
            raise ValueError(f"keys not settable: {sorted(invalid)}")
        results = [self._h_settings_set({"key": key, "value": value})
                   for key, value in updates.items()]
        return {"updated": results}

    def _h_settings_set(self, p: Dict[str, Any]) -> Dict[str, Any]:
        key = str(p.get("key", ""))
        value = p.get("value")
        if not key:
            raise ValueError("'key' is required")
        with self._settings_lock:
            if key in self._hud_settings or key in ("theme", "accent"):
                self._hud_settings[key] = value
                where = "hud"
            elif key in self.SETTABLE_CONFIG_KEYS:
                if key == "prefer_local_for_public":
                    value = bool(value)
                setattr(self.config, key, value)
                where = "config"
            else:
                raise ValueError(f"key not settable: {key}")
            if where == "hud":
                snapshot = dict(self._hud_settings)
            else:
                snapshot = {key: value}
        return {"key": key, "value": value, "applied_to": where,
                "current": snapshot}

    # -- rules.* ---------------------------------------------------------------------
    def _h_rules_list(self, p: Dict[str, Any]) -> List[Dict[str, Any]]:
        eng = self.rules_engine
        if eng is None:
            return []
        return [r.to_dict() for r in eng.list_rules()]

    def _h_rules_get(self, p: Dict[str, Any]) -> Dict[str, Any]:
        rule_id = str(p.get("id", ""))
        if not rule_id or self.rules_engine is None:
            raise KeyError("'id' is required or no rules engine attached")
        rule = self.rules_engine.get_rule(rule_id)
        if rule is None:
            raise KeyError(f"unknown rule: {rule_id}")
        return rule.to_dict()

    def _h_rules_add(self, p: Dict[str, Any]) -> Dict[str, Any]:
        from ..core.rules import (ActionType, AutomationEngine,
                                  AutomationRule, ComparisonOp,
                                  RuleAction, RuleCondition, TriggerType)
        eng = self.rules_engine
        if eng is None or not isinstance(eng, AutomationEngine):
            raise ValueError("no rules engine attached")
        name = str(p.get("name", "")).strip()
        if not name:
            raise ValueError("'name' is required")
        trigger = p.get("trigger") or {}
        tt_raw = str(p.get("trigger_type", trigger.get("type", "event"))).lower()
        try:
            trigger_type = TriggerType(tt_raw)
        except ValueError:
            raise ValueError(f"trigger_type must be one of "
                             f"{[t.value for t in TriggerType]}")
        conditions = [
            RuleCondition(field_path=str(c.get("field", "")),
                          op=ComparisonOp(str(c.get("op", "=="))),
                          value=c.get("value"))
            for c in (p.get("conditions") or [])]
        actions = [
            RuleAction(type=ActionType(str(a.get("type", "log_summary"))),
                       params=(a.get("params") or {}),
                       label=str(a.get("label", "")))
            for a in (p.get("actions") or [])]
        rule = AutomationRule.new(
            name,
            description=str(p.get("description", "")),
            trigger_type=trigger_type,
            trigger_spec=(p.get("trigger_spec") or trigger.get("spec") or {}),
            conditions=conditions,
            actions=actions,
            cooldown_s=float(p.get("cooldown_s", 30.0)))
        eng.register(rule)
        return rule.to_dict()

    def _h_rules_update(self, p: Dict[str, Any]) -> Dict[str, Any]:
        rule_id = str(p.get("id", ""))
        if not rule_id or self.rules_engine is None:
            raise KeyError("'id' is required or no rules engine attached")
        rule = self.rules_engine.get_rule(rule_id)
        if rule is None:
            raise KeyError(f"unknown rule: {rule_id}")
        if "enabled" not in p:
            raise ValueError("only the enabled field is editable")
        self.rules_engine.toggle(rule_id, bool(p["enabled"]))
        return self.rules_engine.get_rule(rule_id).to_dict()
    def _h_rules_toggle(self, p: Dict[str, Any]) -> Dict[str, Any]:
        rid = str(p.get("id", ""))
        if not rid:
            raise KeyError("'id' is required")
        if self.rules_engine is None:
            raise ValueError("no rules engine attached")
        if not self.rules_engine.toggle(rid, bool(p.get("enabled", True))):
            raise KeyError(f"unknown rule: {rid}")
        return {"id": rid, "enabled": bool(p.get("enabled", True))}

    def _h_rules_remove(self, p: Dict[str, Any]) -> Dict[str, Any]:
        rid = str(p.get("id", ""))
        if not rid:
            raise KeyError("'id' is required")
        if self.rules_engine is None or \
                not self.rules_engine.unregister(rid):
            raise KeyError(f"unknown rule: {rid}")
        return {"id": rid, "removed": True}

    def _h_rules_fire_event(self, p: Dict[str, Any]) -> Dict[str, Any]:
        rid = str(p.get("id", ""))
        if not rid:
            raise KeyError("'id' is required")
        if self.rules_engine is None:
            raise ValueError("no rules engine attached")
        rule = self.rules_engine.get_rule(rid)
        if rule is None:
            raise KeyError(f"unknown rule: {rid}")
        res = self.rules_engine.evaluate_event(
            rule, p.get("payload") or {}, source=str(p.get("source", "hud")))
        return res.to_dict()

    def _h_rules_stats(self, p: Dict[str, Any]) -> Dict[str, Any]:
        if self.rules_engine is None:
            return {"total_rules": 0}
        return self.rules_engine.stats()



def build_dispatcher(config: Optional[Config] = None, **kwargs: Any) -> RPCDispatcher:
    """Convenience factory: wire the dispatcher to a live orchestration
    stack. Pass any subset of ``orchestrator``, ``rules_engine``,
    ``audit``, ``rag_index``, ``knowledge``, ``bus`` ... — everything
    else degrades to lazy local defaults.
    """
    return RPCDispatcher(config=config or get_config(), **kwargs)


def make_ws_server(dispatcher: RPCDispatcher,
                  config: Optional[Config] = None) -> Any:
    """Build the WSServer with this dispatcher as its frame router.

    Every HUD frame lands on :meth:`RPCDispatcher.frame_handler`, and
    responses reply on the same connection via ``req_id`` correlation.
    """
    from .websocket import WSServer
    return WSServer(config=config or dispatcher.config,
                    on_message=dispatcher.frame_handler)


__all__ = ["RPCDispatcher", "TaskBoard", "TaskItem", "build_dispatcher",
           "make_ws_server"]
