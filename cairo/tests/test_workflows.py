"""Workflow DAG validation, execution, retry, and failure contracts."""
from __future__ import annotations

import unittest

from cairo.core.event_bus import EventBus
from cairo.core.orchestrator import ToolRegistry, ToolSpec
from cairo.core.workflows import (
    StepStatus,
    TaskStep,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowStatus,
)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.calls = []
        self.registry.register(ToolSpec(
            name="record",
            description="Record an input for this test",
            parameters={"value": "string"},
            fn=lambda value: self.calls.append(value) or value.upper(),
        ))
        self.bus = EventBus()
        self.events = []
        self.bus.subscribe("tools", self.events.append)
        self.executor = WorkflowExecutor(self.registry, self.bus)

    def test_validate_rejects_missing_and_cyclic_dependencies(self):
        plan = WorkflowPlan("bad", "Invalid", steps=[
            TaskStep("a", "A", depends_on=["missing"]),
            TaskStep("b", "B", depends_on=["c"]),
            TaskStep("c", "C", depends_on=["b"]),
        ])
        errors = plan.validate_dag()
        self.assertTrue(any("unknown step" in error for error in errors))
        self.assertIn("Workflow contains cyclic dependencies", errors)

    def test_dry_run_validates_without_running_tools(self):
        plan = WorkflowPlan("dry", "Dry run", steps=[
            TaskStep("a", "A", "record", {"value": "once"}),
            TaskStep("b", "B", "missing"),
        ])
        result = self.executor.dry_run(plan)
        self.assertFalse(result["valid"])
        self.assertEqual(self.calls, [])
        self.assertIn("not found", result["errors"][0])

    def test_execute_orders_dependencies_and_publishes_events(self):
        plan = WorkflowPlan("ordered", "Ordered run", steps=[
            TaskStep("first", "First", "record", {"value": "first"}),
            TaskStep("second", "Second", "record", {"value": "second"},
                     depends_on=["first"]),
        ])
        execution = self._run(plan)
        self.assertEqual(execution.status, WorkflowStatus.COMPLETED)
        self.assertEqual(self.calls, ["first", "second"])
        self.assertEqual(execution.results["second"].output, "SECOND")
        self.assertIn("workflow_started", [event.kind for event in self.events])
        self.assertIn("workflow_completed", [event.kind for event in self.events])

    def test_failed_fatal_step_skips_dependents(self):
        plan = WorkflowPlan("failure", "Fatal failure", steps=[
            TaskStep("fail", "Fail", "missing", retry_limit=0),
            TaskStep("after", "After", "record", {"value": "never"},
                     depends_on=["fail"]),
        ])
        execution = self._run(plan)
        self.assertEqual(execution.status, WorkflowStatus.FAILED)
        self.assertEqual(execution.results["fail"].status, StepStatus.FAILED)
        self.assertEqual(execution.results["after"].status, StepStatus.SKIPPED)
        self.assertEqual(self.calls, [])

    def _run(self, plan):
        import asyncio
        return asyncio.run(self.executor.execute(plan))


if __name__ == "__main__":
    unittest.main()
