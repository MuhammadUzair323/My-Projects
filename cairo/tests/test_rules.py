"""Tests for automation rules engine."""

import time
import unittest
from datetime import datetime
from cairo.core.rules import (
    AutomationEngine,
    AutomationRule,
    TriggerType,
    ActionType,
    RuleCondition,
    RuleAction,
    ComparisonOp,
    cron_next_fire,
)
from cairo.core.event_bus import EventBus
from cairo.core.orchestrator import ToolRegistry, ToolSpec


class RulesTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        self.registry = ToolRegistry()
        self.engine = AutomationEngine(bus=self.bus, registry=self.registry)

    def tearDown(self):
        self.engine.shutdown()

    def test_create_and_register_rule(self):
        rule = AutomationRule.new(
            name="Test Rule",
            trigger_type=TriggerType.CRON,
            trigger_spec={"expr": "0 9 * * *"},
            actions=[RuleAction(type=ActionType.LOG_SUMMARY, params={"message": "Hi"})],
        )
        self.engine.register(rule)
        fetched = self.engine.get_rule(rule.rule_id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "Test Rule")

    def test_list_and_toggle_rules(self):
        r1 = AutomationRule.new(name="R1", trigger_type=TriggerType.EVENT, trigger_spec={"channel": "system"})
        r2 = AutomationRule.new(name="R2", trigger_type=TriggerType.INTERVAL, trigger_spec={"seconds": 60})
        self.engine.register(r1)
        self.engine.register(r2)
        rules = self.engine.list_rules()
        self.assertEqual(len(rules), 2)

        self.engine.toggle(r1.rule_id, False)
        self.assertFalse(self.engine.get_rule(r1.rule_id).enabled)

    def test_unregister_rule(self):
        r1 = AutomationRule.new(name="Del", trigger_type=TriggerType.INTERVAL)
        self.engine.register(r1)
        self.engine.unregister(r1.rule_id)
        self.assertIsNone(self.engine.get_rule(r1.rule_id))

    def test_cron_next_fire(self):
        now = datetime(2024, 1, 1, 0, 0, 0)  # 2024-01-01 00:00:00
        next_fire = cron_next_fire("0 9 * * *", now)
        self.assertEqual(next_fire, datetime(2024, 1, 1, 9, 0, 0))

    def test_cron_daily(self):
        now = datetime(2024, 1, 1, 0, 0, 0)
        next_fire = cron_next_fire("0 0 * * *", now)
        self.assertEqual(next_fire, datetime(2024, 1, 2, 0, 0, 0))

    def test_trigger_on_event(self):
        rule = AutomationRule.new(
            name="Event Rule",
            trigger_type=TriggerType.EVENT,
            trigger_spec={"channel": "system", "kind": "custom"},
            actions=[RuleAction(type=ActionType.LOG_SUMMARY, params={"message": "Event Triggered"})],
        )
        self.engine.register(rule)
        res = self.engine.evaluate_event(rule, {"key": "val"}, source="custom")
        self.assertTrue(res.fired)
        self.assertEqual(rule.fire_count, 1)

    def test_cooldown(self):
        rule = AutomationRule.new(
            name="Cooldown",
            trigger_type=TriggerType.EVENT,
            trigger_spec={"channel": "system"},
            cooldown_s=60.0,
            actions=[RuleAction(type=ActionType.LOG_SUMMARY, params={"message": "Test"})],
        )
        res1 = self.engine.evaluate_event(rule, {})
        self.assertTrue(res1.fired)
        res2 = self.engine.evaluate_event(rule, {})
        self.assertFalse(res2.fired)
        self.assertEqual(res2.reason, "in cooldown")

    def test_metric_trigger(self):
        rule = AutomationRule.new(
            name="Metric Rule",
            trigger_type=TriggerType.METRIC,
            trigger_spec={"metric": "cpu", "operator": ">", "threshold": 90.0},
            actions=[RuleAction(type=ActionType.LOG_SUMMARY, params={"message": "High CPU"})],
        )
        self.engine.register(rule)
        res_low = self.engine.evaluate_metric(rule.rule_id, "cpu", 80.0)
        self.assertFalse(res_low.fired)
        res_high = self.engine.evaluate_metric(rule.rule_id, "cpu", 95.0)
        self.assertTrue(res_high.fired)

    def test_rule_condition_check(self):
        cond = RuleCondition(field_path="user.role", op=ComparisonOp.EQ, value="admin")
        self.assertTrue(cond.check({"user": {"role": "admin"}}))
        self.assertFalse(cond.check({"user": {"role": "guest"}}))

    def test_tool_trigger_action(self):
        tool_called = []
        self.registry.register(ToolSpec(
            name="my_tool",
            description="test tool",
            parameters={},
            fn=lambda: tool_called.append(True),
        ))
        rule = AutomationRule.new(
            name="Tool Rule",
            trigger_type=TriggerType.EVENT,
            actions=[RuleAction(type=ActionType.TRIGGER_TOOL, params={"tool": "my_tool"})],
        )
        res = self.engine.evaluate_event(rule, {})
        self.assertTrue(res.fired)
        self.assertTrue(len(tool_called) == 1)


if __name__ == "__main__":
    unittest.main()
