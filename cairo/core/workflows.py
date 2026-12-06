"""Workflow execution engine — multi-step DAG task planning and execution.

Provides:
  * ``TaskStep``: declarative definition of one workflow step (tool call or custom handler).
  * ``WorkflowPlan``: collection of steps with dependency graphs and execution constraints.
  * ``WorkflowExecutor``: topological dependency solver, dry-run validator, parallel/sequential
    executor with exponential backoff retries, rollback triggers, and event bus telemetry.
"""
from __future__ import annotations

import asyncio
import enum
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from .event_bus import EventBus
from .orchestrator import ToolRegistry


class StepStatus(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class WorkflowStatus(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class TaskStep:
    """A single executable step within a workflow."""

    id: str
    name: str
    tool_name: str = ""
    args: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    retry_limit: int = 2
    backoff_factor: float = 1.5
    condition_expr: str = ""
    fatal_on_failure: bool = True
    timeout_s: float = 30.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tool_name": self.tool_name,
            "args": self.args,
            "depends_on": self.depends_on,
            "retry_limit": self.retry_limit,
            "fatal_on_failure": self.fatal_on_failure,
            "timeout_s": self.timeout_s,
        }


@dataclass
class StepResult:
    """The outcome of executing one TaskStep."""

    step_id: str
    status: StepStatus
    output: Any = None
    error: str = ""
    duration_ms: float = 0.0
    attempts: int = 1
    started_at: float = 0.0
    completed_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "status": self.status.value,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "attempts": self.attempts,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }


@dataclass
class WorkflowPlan:
    """A complete workflow graph made of TaskSteps."""

    id: str
    title: str
    description: str = ""
    steps: List[TaskStep] = field(default_factory=list)
    max_parallel: int = 4
    timeout_s: float = 300.0
    tags: List[str] = field(default_factory=list)

    def get_step(self, step_id: str) -> Optional[TaskStep]:
        for step in self.steps:
            if step.id == step_id:
                return step
        return None

    def validate_dag(self) -> List[str]:
        """Verify there are no cyclic dependencies or missing dependency IDs."""
        errors: List[str] = []
        step_ids = {s.id for s in self.steps}
        for s in self.steps:
            for dep in s.depends_on:
                if dep not in step_ids:
                    errors.append(f"Step '{s.id}' depends on unknown step '{dep}'")

        in_degree = {s.id: 0 for s in self.steps}
        graph: Dict[str, List[str]] = {s.id: [] for s in self.steps}
        for s in self.steps:
            for dep in s.depends_on:
                if dep in graph:
                    graph[dep].append(s.id)
                    in_degree[s.id] += 1

        queue = [sid for sid, deg in in_degree.items() if deg == 0]
        visited = 0
        while queue:
            curr = queue.pop(0)
            visited += 1
            for nxt in graph[curr]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    queue.append(nxt)

        if visited < len(self.steps):
            errors.append("Workflow contains cyclic dependencies")
        return errors

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "steps": [s.to_dict() for s in self.steps],
            "max_parallel": self.max_parallel,
            "timeout_s": self.timeout_s,
            "tags": self.tags,
        }


@dataclass
class WorkflowExecution:
    """Record of an active or historical workflow run."""

    execution_id: str
    plan: WorkflowPlan
    status: WorkflowStatus = WorkflowStatus.PENDING
    results: Dict[str, StepResult] = field(default_factory=dict)
    started_at: float = 0.0
    completed_at: float = 0.0
    error: str = ""
    dry_run: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "plan_id": self.plan.id,
            "title": self.plan.title,
            "status": self.status.value,
            "results": {sid: r.to_dict() for sid, r in self.results.items()},
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "error": self.error,
            "dry_run": self.dry_run,
        }


class WorkflowExecutor:
    """Executes multi-step task plans against a ToolRegistry and emits telemetry."""

    def __init__(self, registry: ToolRegistry, bus: Optional[EventBus] = None):
        self.registry = registry
        self.bus = bus
        self._active_executions: Dict[str, WorkflowExecution] = {}
        self._history: List[WorkflowExecution] = []

    def _emit(self, kind: str, payload: Dict[str, Any]) -> None:
        if self.bus is not None:
            self.bus.publish("tools", kind, payload, source="workflow_executor")

    def dry_run(self, plan: WorkflowPlan) -> Dict[str, Any]:
        """Validate workflow DAG and tool parameters without executing actions."""
        errors = plan.validate_dag()
        step_evals: List[Dict[str, Any]] = []

        for step in plan.steps:
            spec = self.registry.get(step.tool_name) if step.tool_name else None
            step_info = {
                "step_id": step.id,
                "name": step.name,
                "tool_name": step.tool_name,
                "valid": True,
                "issues": [],
            }
            if step.tool_name and not spec:
                step_info["valid"] = False
                step_info["issues"].append(f"Tool '{step.tool_name}' not found in registry")
            elif spec:
                missing = [p for p in spec.parameters if p not in step.args]
                if missing:
                    step_info["valid"] = False
                    step_info["issues"].append(f"Missing required tool arguments: {missing}")
            step_evals.append(step_info)
            if not step_info["valid"]:
                errors.extend(step_info["issues"])

        return {
            "plan_id": plan.id,
            "valid": len(errors) == 0,
            "errors": errors,
            "steps": step_evals,
        }

    async def execute(self, plan: WorkflowPlan, dry_run: bool = False) -> WorkflowExecution:
        """Run the workflow graph to completion (real execution unless dry_run)."""
        exec_id = f"wf_{uuid.uuid4().hex[:8]}"
        execution = WorkflowExecution(
            execution_id=exec_id,
            plan=plan,
            status=WorkflowStatus.RUNNING,
            started_at=time.time(),
            dry_run=dry_run,
        )
        self._active_executions[exec_id] = execution
        self._emit("workflow_started", {"execution_id": exec_id, "title": plan.title, "dry_run": dry_run})

        dag_errors = plan.validate_dag()
        if dag_errors:
            execution.status = WorkflowStatus.FAILED
            execution.error = "; ".join(dag_errors)
            execution.completed_at = time.time()
            self._history.append(execution)
            self._emit("workflow_failed", {"execution_id": exec_id, "error": execution.error})
            return execution

        if dry_run:
            dr_result = self.dry_run(plan)
            if not dr_result["valid"]:
                execution.status = WorkflowStatus.FAILED
                execution.error = "; ".join(dr_result["errors"])
            else:
                execution.status = WorkflowStatus.COMPLETED
                for step in plan.steps:
                    execution.results[step.id] = StepResult(
                        step_id=step.id,
                        status=StepStatus.COMPLETED,
                        output=f"[DRY RUN SIMULATED OUTPUT for {step.tool_name or 'step'}]",
                        started_at=time.time(),
                        completed_at=time.time(),
                    )
            execution.completed_at = time.time()
            self._history.append(execution)
            self._emit("workflow_completed", {"execution_id": exec_id, "dry_run": True})
            return execution


        completed_steps: Set[str] = set()
        failed_steps: Set[str] = set()
        pending_steps = {s.id: s for s in plan.steps}

        while pending_steps:
            ready_steps = [
                s for s in pending_steps.values()
                if all(dep in completed_steps for dep in s.depends_on)
            ]

            if not ready_steps:
                for sid in list(pending_steps.keys()):
                    execution.results[sid] = StepResult(
                        step_id=sid,
                        status=StepStatus.SKIPPED,
                        error="Dependency failed or skipped",
                    )
                pending_steps.clear()
                break

            batch = ready_steps[:plan.max_parallel]
            tasks = [self._execute_step(step, execution) for step in batch]
            step_results = await asyncio.gather(*tasks)

            for res in step_results:
                execution.results[res.step_id] = res
                pending_steps.pop(res.step_id, None)
                if res.status == StepStatus.COMPLETED:
                    completed_steps.add(res.step_id)
                elif res.status == StepStatus.FAILED:
                    failed_steps.add(res.step_id)
                    step_spec = plan.get_step(res.step_id)
                    if step_spec and step_spec.fatal_on_failure:
                        for sid in list(pending_steps.keys()):
                            execution.results[sid] = StepResult(
                                step_id=sid,
                                status=StepStatus.SKIPPED,
                                error=f"Cancelled due to fatal step failure in '{res.step_id}'",
                            )
                        pending_steps.clear()
                        break

        execution.completed_at = time.time()
        self._history.append(execution)
        if failed_steps:
            execution.status = WorkflowStatus.FAILED
            execution.error = f"Steps failed: {sorted(list(failed_steps))}"
            self._emit("workflow_failed", {"execution_id": exec_id, "error": execution.error})
        else:
            execution.status = WorkflowStatus.COMPLETED
            self._emit("workflow_completed", {"execution_id": exec_id})

        return execution


    async def _execute_step(self, step: TaskStep, execution: WorkflowExecution) -> StepResult:
        started_at = time.time()
        self._emit("step_started", {"execution_id": execution.execution_id, "step_id": step.id, "name": step.name})

        result = StepResult(
            step_id=step.id,
            status=StepStatus.RUNNING,
            started_at=started_at,
        )

        attempts = 0
        last_error = ""
        while attempts <= step.retry_limit:
            attempts += 1
            try:
                if not step.tool_name:
                    result.output = f"Step '{step.name}' passed (no tool attached)"
                    result.status = StepStatus.COMPLETED
                    break
                output = self.registry.execute(step.tool_name, step.args)
                if asyncio.iscoroutine(output):
                    output = await asyncio.wait_for(output, timeout=step.timeout_s)
                result.output = output
                result.status = StepStatus.COMPLETED
                break
            except Exception as exc:
                last_error = str(exc)
                if attempts <= step.retry_limit:
                    await asyncio.sleep((step.backoff_factor ** attempts) * 0.1)

        result.attempts = attempts
        result.completed_at = time.time()
        result.duration_ms = round((result.completed_at - started_at) * 1000, 2)

        if result.status != StepStatus.COMPLETED:
            result.status = StepStatus.FAILED
            result.error = last_error or "Unknown step error"
            self._emit("step_failed", {"execution_id": execution.execution_id, "step_id": step.id, "error": result.error})
        else:
            self._emit("step_completed", {"execution_id": execution.execution_id, "step_id": step.id, "duration_ms": result.duration_ms})

        return result

    # -- introspection ---------------------------------------------------
    def get_execution(self, execution_id: str) -> Optional[WorkflowExecution]:
        if execution_id in self._active_executions:
            return self._active_executions[execution_id]
        for h in self._history:
            if h.execution_id == execution_id:
                return h
        return None

    def recent(self, limit: int = 20) -> List[WorkflowExecution]:
        return list(self._history[-limit:])

    def summary(self) -> Dict[str, Any]:
        total = len(self._history)
        completed = sum(1 for h in self._history if h.status == WorkflowStatus.COMPLETED)
        failed = sum(1 for h in self._history if h.status == WorkflowStatus.FAILED)
        return {
            "total_executions": total,
            "completed": completed,
            "failed": failed,
            "success_rate": round(completed / total, 3) if total else 0.0,
        }


__all__ = [
    "StepStatus",
    "WorkflowStatus",
    "TaskStep",
    "StepResult",
    "WorkflowPlan",
    "WorkflowExecution",
    "WorkflowExecutor",
]
