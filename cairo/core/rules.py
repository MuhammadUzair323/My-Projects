"""Rule & trigger automation engine — event, time, and condition driven rules.

A rule chains together a *trigger*, optional *guards* (conditions), and a list
of *actions*. Triggers:
  * EVENT   — fires when an Event on the EventBus matches a channel/kind.
  * INTERVAL— fires on a fixed period (seconds) via the scheduler tick.
  * CRON    — fires on a 5-field cron expression (minute-res) computed by a
              stdlib-only scheduler (no third-party cron library).
  * METRIC  — fires when a telemetry metric crosses a threshold.

Actions:
  * LOG_SUMMARY    — publish a digest to the scheduler/activity channel.
  * CREATE_REMINDER— enqueue a reminder record.
  * TRIGGER_TOOL   — call a ToolRegistry entry.
  * PUBLISH_EVENT  — forward a synthesized event to another channel.
  * RUN_WORKFLOW   — start a WorkflowPlan.

Every firing is rate-limited by a per-rule cooldown and logged with an audit
stamp so the HUD can display the automation activity feed.
"""
from __future__ import annotations

import enum
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Set

from .event_bus import EventBus, Event
from .orchestrator import ToolRegistry
from .workflows import WorkflowExecutor, WorkflowPlan


class TriggerType(enum.Enum):
    EVENT = "event"
    INTERVAL = "interval"
    CRON = "cron"
    METRIC = "metric"


class ActionType(enum.Enum):
    LOG_SUMMARY = "log_summary"
    CREATE_REMINDER = "create_reminder"
    TRIGGER_TOOL = "trigger_tool"
    PUBLISH_EVENT = "publish_event"
    RUN_WORKFLOW = "run_workflow"


class ComparisonOp(enum.Enum):
    EQ = "=="
    NEQ = "!="
    GT = ">"
    GTE = ">="
    LT = "<"
    LTE = "<="
    CONTAINS = "contains"
    MATCHES = "matches"

    def evaluate(self, left: Any, right: Any) -> bool:
        try:
            if self is ComparisonOp.EQ:
                return left == right
            if self is ComparisonOp.NEQ:
                return left != right
            if self is ComparisonOp.GT:
                return left > right
            if self is ComparisonOp.GTE:
                return left >= right
            if self is ComparisonOp.LT:
                return left < right
            if self is ComparisonOp.LTE:
                return left <= right
            if self is ComparisonOp.CONTAINS:
                return str(right) in str(left)
            if self is ComparisonOp.MATCHES:
                return bool(re.search(str(right), str(left)))
        except (TypeError, ValueError, re.error):
            return False
        return False


@dataclass
class RuleCondition:
    """A single guard checked against the trigger payload/metric value."""

    field_path: str
    op: ComparisonOp
    value: Any

    def check(self, context: Dict[str, Any]) -> bool:
        actual: Any = context
        for part in self.field_path.split("."):
            if isinstance(actual, dict):
                actual = actual.get(part)
            else:
                return False
        return self.op.evaluate(actual, self.value)

    def to_dict(self) -> Dict[str, Any]:
        return {"field": self.field_path, "op": self.op.value, "value": self.value}


@dataclass
class RuleAction:
    """One executable action appended to a rule's chain."""

    type: ActionType
    params: Dict[str, Any] = field(default_factory=dict)
    label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"type": self.type.value, "label": self.label, "params": self.params}


@dataclass
class AutomationRule:
    """A complete automation rule definition."""

    rule_id: str
    name: str
    description: str = ""
    trigger_type: TriggerType = TriggerType.EVENT
    trigger_spec: Dict[str, Any] = field(default_factory=dict)
    conditions: List[RuleCondition] = field(default_factory=list)
    actions: List[RuleAction] = field(default_factory=list)
    enabled: bool = True
    cooldown_s: float = 30.0
    last_fired_at: float = 0.0
    fire_count: int = 0
    last_error: str = ""

    @classmethod
    def new(cls, name: str, **kwargs: Any) -> "AutomationRule":
        rid = f"rule_{uuid_hex()[:10]}"
        return cls(rule_id=rid, name=name, **kwargs)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "description": self.description,
            "trigger_type": self.trigger_type.value,
            "trigger_spec": self.trigger_spec,
            "conditions": [c.to_dict() for c in self.conditions],
            "actions": [a.to_dict() for a in self.actions],
            "enabled": self.enabled,
            "cooldown_s": self.cooldown_s,
            "last_fired_at": self.last_fired_at,
            "fire_count": self.fire_count,
            "last_error": self.last_error,
        }


def uuid_hex() -> str:
    import uuid
    return uuid.uuid4().hex


class RuleResult:
    """Outcome of attempting to fire a rule."""

    def __init__(self, fired: bool, reason: str = "", errors: Optional[List[str]] = None):
        self.fired = fired
        self.reason = reason
        self.errors = errors or []

    def to_dict(self) -> Dict[str, Any]:
        return {"fired": self.fired, "reason": self.reason, "errors": self.errors}


# ---------------------------------------------------------------------------
# Stdlib-only 5-field cron next-fire calculator
# ---------------------------------------------------------------------------


def _parse_cron_field(expr: str, lo: int, hi: int, is_dow: bool = False) -> Optional[Set[int]]:
    """Parse one cron field into a set of allowed integers.

    ``None`` is returned for the wildcard ``*`` (meaning "every value"),
    which callers treat as "match all". Supports ``*``, ``*/n``, ``a-b``,
    ``a,b,c`` and arbitrary combinations thereof.
    """
    expr = expr.strip()
    if expr == "*":
        return None

    allowed: Set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, _, step_s = part.partition("/")
            try:
                step = int(step_s)
            except ValueError:
                step = 1
            part = base
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, _, b = part.partition("-")
            start, end = int(a), int(b)
        else:
            start = end = int(part)
        allowed.update(v for v in range(start, end + 1, step) if lo <= v <= hi)

    if is_dow:
        if 7 in allowed:
            allowed.discard(7)
            allowed.add(0)
    return allowed


def _cron_day_matches(day, dom: Optional[Set[int]], dow: Optional[Set[int]]) -> bool:
    cron_dow = (day.weekday() + 1) % 7
    dom_star = dom is None
    dow_star = dow is None
    if dom_star and dow_star:
        return True
    if dom_star:
        return cron_dow in dow
    if dow_star:
        return day.day in dom
    return (day.day in dom) or (cron_dow in dow)


def cron_next_fire(expr: str, after: datetime) -> datetime:
    """Return the next datetime strictly after *after* matching *expr*."""
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"cron expression must have 5 fields, got {len(fields)}")
    minute_f = _parse_cron_field(fields[0], 0, 59)
    hour_f = _parse_cron_field(fields[1], 0, 23)
    dom_f = _parse_cron_field(fields[2], 1, 31)
    month_f = _parse_cron_field(fields[3], 1, 12)
    dow_f = _parse_cron_field(fields[4], 0, 7, is_dow=True)

    start = after.replace(second=0, microsecond=0)
    base_date = start.date()
    minutes = sorted(minute_f) if minute_f is not None else list(range(60))
    hours = sorted(hour_f) if hour_f is not None else list(range(24))

    for offset in range(400):
        day = datetime.combine(base_date + timedelta(days=offset),
                               datetime.min.time()).date()
        if month_f is not None and day.month not in month_f:
            continue
        if not _cron_day_matches(day, dom_f, dow_f):
            continue
        for hour in hours:
            if offset == 0 and hour < start.hour:
                continue
            for minute in minutes:
                if offset == 0 and hour == start.hour and minute <= start.minute:
                    continue
                candidate = datetime(day.year, day.month, day.day, hour, minute)
                if candidate > after:
                    return candidate
    return after + timedelta(days=120)


class AutomationEngine:
    """Evaluates rules against events, intervals, cron schedules, and metrics."""

    def __init__(
        self,
        bus: Optional[EventBus] = None,
        registry: Optional[ToolRegistry] = None,
        workflows: Optional[WorkflowExecutor] = None,
    ):
        self.bus = bus
        self.registry = registry
        self.workflows = workflows
        self._rules: Dict[str, AutomationRule] = {}
        self._cron_next: Dict[str, float] = {}
        self._interval_last: Dict[str, float] = {}
        self._unsubscribe: List[Callable[[], None]] = []
        self._listeners: List[Callable[[AutomationRule, Dict[str, Any]], None]] = []
        self._fire_history: List[Dict[str, Any]] = []

    # -- registration ----------------------------------------------------
    def register(self, rule: AutomationRule, subscribe_events: bool = True) -> AutomationRule:
        self._rules[rule.rule_id] = rule
        self._cron_next[rule.rule_id] = self._next_cron(rule)
        if subscribe_events and rule.trigger_type is TriggerType.EVENT and self.bus is not None:
            un = self.bus.subscribe(rule.trigger_spec.get("channel", "system"),
                                    self._make_event_handler(rule))
            self._unsubscribe.append(un)
        if self.bus is not None:
            self.bus.publish("scheduler", "rule_registered",
                             {"rule_id": rule.rule_id, "name": rule.name},
                             source="automation_engine")
        return rule

    def register_many(self, rules: List[AutomationRule]) -> None:
        for r in rules:
            self.register(r)

    def unregister(self, rule_id: str) -> bool:
        rule = self._rules.pop(rule_id, None)
        if rule is None:
            return False
        self._cron_next.pop(rule_id, None)
        self._interval_last.pop(rule_id, None)
        if self.bus is not None:
            self.bus.publish("scheduler", "rule_unregistered",
                             {"rule_id": rule_id}, source="automation_engine")
        return True

    def get_rule(self, rule_id: str) -> Optional[AutomationRule]:
        return self._rules.get(rule_id)

    def list_rules(self) -> List[AutomationRule]:
        return list(self._rules.values())

    def toggle(self, rule_id: str, enabled: bool) -> bool:
        rule = self._rules.get(rule_id)
        if rule is None:
            return False
        rule.enabled = enabled
        return True

    # -- event subscription ----------------------------------------------
    def _make_event_handler(self, rule: AutomationRule) -> Callable[[Event], None]:
        def _handler(ev: Event) -> None:
            spec = rule.trigger_spec
            kind = spec.get("kind")
            if kind and ev.kind != kind:
                return
            self.evaluate_event(rule, ev.payload, source=ev.kind)
        return _handler

    def evaluate_event(self, rule: AutomationRule, payload: Dict[str, Any],
                       source: str = "") -> RuleResult:
        if not rule.enabled:
            return RuleResult(False, "rule disabled")
        now = time.time()
        if rule.cooldown_s > 0 and (now - rule.last_fired_at) < rule.cooldown_s:
            return RuleResult(False, "in cooldown")
        if rule.conditions and not all(c.check(payload) for c in rule.conditions):
            return RuleResult(False, "guard condition not met")
        return self._execute_rule(rule, {"payload": payload, "source": source})

    # -- scheduling --------------------------------------------------------
    def tick(self, now: Optional[float] = None) -> List[RuleResult]:
        now = now if now is not None else time.time()
        results: List[RuleResult] = []
        for rule in list(self._rules.values()):
            if not rule.enabled:
                continue
            if rule.trigger_type is TriggerType.INTERVAL:
                interval = float(rule.trigger_spec.get("seconds", 60))
                last = self._interval_last.get(rule.rule_id, 0.0)
                if last == 0.0 or (now - last) >= interval:
                    self._interval_last[rule.rule_id] = now
                    results.append(self._execute_rule(rule, {"now": now}))
            elif rule.trigger_type is TriggerType.CRON:
                next_fire = self._cron_next.get(rule.rule_id, 0.0)
                if next_fire <= now:
                    self._cron_next[rule.rule_id] = self._next_cron(rule)
                    results.append(self._execute_rule(rule, {"now": now}))
        return results

    def _next_cron(self, rule: AutomationRule) -> float:
        expr = rule.trigger_spec.get("expr", "0 9 * * *")
        try:
            nxt = cron_next_fire(expr, datetime.now())
            return nxt.timestamp()
        except (ValueError, AttributeError):
            return time.time() + float(rule.trigger_spec.get("fallback_seconds", 3600))


    # -- metric triggers ---------------------------------------------------
    def evaluate_metric(self, rule_id: str, metric_name: str, value: float) -> RuleResult:
        rule = self._rules.get(rule_id)
        if rule is None or rule.trigger_type is not TriggerType.METRIC:
            return RuleResult(False, "not a metric rule")
        if not rule.enabled:
            return RuleResult(False, "rule disabled")
        spec = rule.trigger_spec
        if spec.get("metric") != metric_name:
            return RuleResult(False, "metric name mismatch")
        threshold = float(spec.get("threshold", 0.0))
        op = spec.get("operator", ">")
        hit = {
            ">": value > threshold,
            ">=": value >= threshold,
            "<": value < threshold,
            "<=": value <= threshold,
            "==": value == threshold,
        }.get(op, False)
        if not hit:
            return RuleResult(False, "threshold not crossed")
        now = time.time()
        if rule.cooldown_s > 0 and (now - rule.last_fired_at) < rule.cooldown_s:
            return RuleResult(False, "in cooldown")
        return self._execute_rule(rule, {"metric": metric_name, "value": value})

    # -- action execution ---------------------------------------------------
    def _execute_rule(self, rule: AutomationRule, context: Dict[str, Any]) -> RuleResult:
        errors: List[str] = []
        for action in rule.actions:
            try:
                self._run_action(action, context)
            except Exception as exc:
                errors.append(f"{action.type.value}: {exc}")
        now = time.time()
        rule.last_fired_at = now
        rule.fire_count += 1
        rule.last_error = "; ".join(errors) if errors else ""

        record = {
            "rule_id": rule.rule_id,
            "name": rule.name,
            "ts": now,
            "fired": not errors,
            "errors": errors,
            "context_keys": sorted(context.keys()),
        }
        self._fire_history.append(record)
        if len(self._fire_history) > 500:
            self._fire_history = self._fire_history[-500:]

        payload = {"rule_id": rule.rule_id, "name": rule.name,
                  "fired": not errors, "errors": errors, "ts": now}
        if self.bus is not None:
            self.bus.publish("scheduler", "rule_fired", payload, source="automation_engine")
        for listener in self._listeners:
            try:
                listener(rule, context)
            except Exception:
                pass
        return RuleResult(not errors, "rule fired" if not errors else "completed with errors", errors)


    def _run_action(self, action: RuleAction, context: Dict[str, Any]) -> None:
        p = action.params
        if action.type is ActionType.LOG_SUMMARY:
            if self.bus is None:
                raise RuntimeError("no EventBus wired into the automation engine")
            self.bus.publish(p.get("channel", "scheduler"), "log_summary",
                             {"message": p.get("message", ""), "context": context},
                             source="automation_engine")
        elif action.type is ActionType.CREATE_REMINDER:
            if self.bus is None:
                raise RuntimeError("no EventBus wired into the automation engine")
            self.bus.publish("scheduler", "reminder_created",
                             {"title": p.get("title", ""), "due": p.get("due"),
                              "context": context}, source="automation_engine")
        elif action.type is ActionType.TRIGGER_TOOL:
            if self.registry is None:
                raise RuntimeError("no ToolRegistry wired into the automation engine")
            self.registry.execute(p["tool"], p.get("args", {}))
        elif action.type is ActionType.PUBLISH_EVENT:
            if self.bus is None:
                raise RuntimeError("no EventBus wired into the automation engine")
            self.bus.publish(p.get("channel", "system"), p.get("kind", "auto_event"),
                             p.get("payload", context), source="automation_engine")
        elif action.type is ActionType.RUN_WORKFLOW:
            if self.workflows is None:
                raise RuntimeError("no WorkflowExecutor wired into the automation engine")
            plan = p.get("plan")
            if not isinstance(plan, WorkflowPlan):
                raise ValueError("run_workflow action requires a WorkflowPlan in params['plan']")
            import asyncio
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(self.workflows.execute(plan, dry_run=p.get("dry_run", False)))
            finally:
                loop.close()

    # -- introspection -----------------------------------------------------
    def on_fire(self, listener: Callable[[AutomationRule, Dict[str, Any]], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _un() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)
        return _un

    def stats(self) -> Dict[str, Any]:
        return {
            "total_rules": len(self._rules),
            "enabled": sum(1 for r in self._rules.values() if r.enabled),
            "total_fires": sum(r.fire_count for r in self._rules.values()),
            "history_size": len(self._fire_history),
        }

    def recent_fires(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(self._fire_history[-limit:])

    def shutdown(self) -> None:
        for un in self._unsubscribe:
            try:
                un()
            except Exception:
                pass
        self._unsubscribe.clear()


__all__ = [
    "TriggerType",
    "ActionType",
    "ComparisonOp",
    "RuleCondition",
    "RuleAction",
    "AutomationRule",
    "RuleResult",
    "AutomationEngine",
    "cron_next_fire",
]
