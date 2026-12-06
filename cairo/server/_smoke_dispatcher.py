"""Smoke test for cairo.server.dispatcher (socket-free dispatch).

Exercises every endpoint group against in-memory stores, a mock
fleet, a live AutomationEngine, and a fake async orchestrator.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import types
from collections.abc import Callable
from pathlib import Path

_HERE = Path(__file__).resolve().parent          # .../cairo/server
_ROOT = _HERE.parent.parent                       # .../My-Projects
sys.path.insert(0, str(_ROOT))

from cairo.core.audit import AuditLogger          # noqa: E402
from cairo.core.rules import AutomationEngine    # noqa: E402
from cairo.memory.routines import RoutineStore   # noqa: E402
from cairo.memory.snippets import SnippetStore   # noqa: E402
from cairo.server.dispatcher import RPCDispatcher, TaskBoard  # noqa: E402
from cairo.tools.adb import MockFleet           # noqa: E402

PASS, FAIL = [], []


def check(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}"
          + (f"  ({extra})" if extra and not cond else ""))


class FakeBus:
    """Collects publishes; satisfies AutomationEngine's bus contract."""

    def __init__(self) -> None:
        self.published = []

    def publish(self, channel, kind, payload, source="", **kw) -> None:
        self.published.append((channel, kind, payload, source))

    def subscribe(self, channel, handler, **kw) -> Callable:
        return lambda: None


class FakeConn:
    def __init__(self) -> None:
        self.events = []

    def send_event(self, kind, payload, req_id="") -> None:
        self.events.append((kind, payload, req_id))


class FakeOrchestrator:
    async def run_turn(self, user_input, **kw):
        return types.SimpleNamespace(
            answer=f"echo: {user_input}", provider="local",
            tool_trace=[{"tool": "fake", "status": "ok"}])


def main() -> int:
    print("Cairo RPC dispatcher smoke test")
    tmp = Path(tempfile.mkdtemp(prefix="cairo_disp_"))
    bus = FakeBus()
    rules = AutomationEngine(bus=bus)
    d = RPCDispatcher(
        routines=RoutineStore(db_path=":memory:"),
        snippets=SnippetStore(db_path=":memory:"),
        fleet=MockFleet(),
        tasks=TaskBoard(),
        audit=AuditLogger(),
        rules_engine=rules,
    )

    # --- hud.hello -----------------------------------------------------------
    r = d.dispatch("hud.hello")
    check("hud.hello ok + endpoints advertised",
          r["ok"] and "tasks.list" in r["result"]["endpoints"])

    # --- tasks ---------------------------------------------------------------
    r = d.dispatch("tasks.create", {"title": "Ship HUD", "priority": 3})
    tid = r["result"]["id"]
    check("tasks.create returns id", r["ok"] and tid.startswith("task_"))
    r = d.dispatch("tasks.update", {"id": tid, "status": "doing"})
    check("tasks.update status", r["ok"] and
          r["result"]["status"] == "doing")
    r = d.dispatch("tasks.update", {"id": tid, "status": "nonsense"})
    check("tasks.update rejects bad status", not r["ok"])
    r = d.dispatch("tasks.stats")
    check("tasks.stats by_status",
          r["ok"] and r["result"]["by_status"].get("doing") == 1)
    r = d.dispatch("tasks.get", {"id": "nope"})
    check("tasks.get unknown -> error frame", not r["ok"])

    # --- routines ------------------------------------------------------------
    r = d.dispatch("routines.create",
                   {"title": "Stretch", "category": "health",
                    "frequency": "daily"})
    rid = r["result"]["id"]
    check("routines.create returns id", r["ok"] and rid.startswith("rt_"))
    r = d.dispatch("routines.complete", {"id": rid, "rating": 4,
                                         "note": "good"})
    check("routines.complete logs", r["ok"] and r["result"]["rating"] == 4)
    r = d.dispatch("routines.due")
    check("routines.due list", r["ok"] and isinstance(r["result"], list))
    r = d.dispatch("routines.report")
    check("routines.report composite", r["ok"] and "routines" in r["result"])

    # --- notes ---------------------------------------------------------------
    r = d.dispatch("notes.create", {"title": "boot script",
                                    "content": "echo hi",
                                    "language": "bash",
                                    "tags": ["ops"]})
    check("notes.create ok", r["ok"] and r["result"]["id"])
    r = d.dispatch("notes.search", {"query": "boot"})
    check("notes.search finds snippet",
          r["ok"] and len(r["result"]) == 1)

    # --- adb -----------------------------------------------------------------
    r = d.dispatch("adb.status")
    check("adb.status mock fleet", r["ok"] and r["result"]["count"] >= 1
          and r["result"]["fleet"][0]["battery_pct"] is not None)

    # --- settings ------------------------------------------------------------
    r = d.dispatch("settings.set", {"key": "theme", "value": "light"})
    check("settings.set hud key", r["ok"]
          and r["result"]["applied_to"] == "hud")
    r = d.dispatch("settings.get")
    check("settings.get returns both sections", r["ok"]
          and "hud" in r["result"] and "config" in r["result"])
    r = d.dispatch("settings.set", {"key": "os.release", "value": 1})
    check("settings.set rejects unknown key", not r["ok"])

    # --- rules ----------------------------------------------------------------
    r = d.dispatch("rules.add", {
        "name": "low battery",
        "trigger_type": "metric",
        "trigger_spec": {"metric": "battery", "threshold": 20,
                         "operator": "<"},
        "conditions": [{"field": "battery", "op": "<", "value": 20}],
        "actions": [{"type": "publish_event", "params": {}},
                    {"type": "create_reminder",
                     "params": {"note": "battery low"}}],
    })
    rule_id = r["result"]["rule_id"] if r["ok"] else ""
    check("rules.add registers", r["ok"] and bool(rule_id), str(r))
    r = d.dispatch("rules.list")
    check("rules.list", r["ok"] and len(r["result"]) == 1)
    r = d.dispatch("rules.fire_event", {"id": rule_id,
                                        "payload": {"battery": 10},
                                        "source": "smoke"})
    check("rules.fire_event fires on condition",
          r["ok"] and r["result"]["fired"] is True, str(r))
    r = d.dispatch("rules.fire_event", {"id": rule_id,
                                        "payload": {"battery": 80}})
    check("rule skipped when condition unmet",
          r["ok"] and r["result"]["fired"] is False)
    r = d.dispatch("rules.toggle", {"id": rule_id, "enabled": False})
    check("rules.toggle off", r["ok"])
    r = d.dispatch("rules.fire_event", {"id": rule_id,
                                        "payload": {"battery": 10}})
    check("disabled rule does not fire",
          r["ok"] and r["result"]["fired"] is False)
    r = d.dispatch("rules.remove", {"id": rule_id})
    check("rules.remove", r["ok"] and r["result"]["removed"] is True)
    r = d.dispatch("rules.stats")
    check("rules.stats", r["ok"] and "total_rules" in r["result"])

    # --- chat (no orchestrator) ----------------------------------------------
    r = d.dispatch("chat.send", {"text": "hello"}, conn=FakeConn())
    check("chat.send without orchestrator degrades gracefully",
          r["ok"] and r["result"]["accepted"] is False)

    # --- chat (with fake orchestrator + fake conn) ---------------------------
    conn = FakeConn()
    d2 = RPCDispatcher(orchestrator=FakeOrchestrator())
    r = d2.dispatch("chat.send", {"text": "hello"}, conn=conn)
    check("chat.send accepted", r["ok"] and r["result"]["accepted"] is True)
    check("chat worker settled", d2.wait_idle(timeout=3.0))
    replies = [e for e in conn.events if e[0] == "chat.reply"]
    check("chat.reply pushed with answer",
          bool(replies) and replies[0][1].get("answer") == "echo: hello",
          str(conn.events))

    fc = FakeConn()
    d2.frame_handler(fc, {"type": "hud.hello", "payload": {},
                          "req_id": "req-1"})
    check("frame_handler correlates req_id on rpc.response",
          fc.events and fc.events[0][0] == "rpc.response"
          and fc.events[0][2] == "req-1")

    # --- metrics ---------------------------------------------------------------
    r = d.dispatch("metrics.get")
    m = r["result"] or {}
    check("metrics.get aggregates stores", r["ok"]
          and all(k in m for k in ("audit", "routines", "snippets",
                                   "tasks", "rules")),
          str(r))
    check("audit chain intact",
          m.get("audit", {}).get("last_hash_ok") is True
          and m.get("audit", {}).get("events", 0) > 0)

    # --- unknown method ----------------------------------------------------------
    r = d.dispatch("nope.none")
    check("unknown method -> error with known list",
          not r["ok"] and "known" in r and "tasks.list" in r.get("known", []))

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n  {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("  FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
