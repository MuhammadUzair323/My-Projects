"""Lightweight job scheduler — interval & one-shot tasks on a daemon thread.

``JobScheduler`` runs a single background thread that wakes every
``tick_seconds`` and executes any jobs whose ``next_run`` is due. Jobs
can be recurring (interval) or one-shot (``run_once``). Misfires
(jobs overdue because the thread was asleep) are run immediately on
the next tick rather than skipped — desirable for housekeeping tasks
like idle-session sweep, metrics snapshot, or telemetry flush.

Thread safety: all public methods acquire a reentrant lock; the tick
loop holds the lock only while inspecting/copying the job list, then
releases before executing the job so slow jobs don't block scheduling.

Typical usage::

    sched = JobScheduler()
    sched.schedule("session-sweep", session_manager.sweep_idle, interval_s=300)
    sched.schedule("metrics-snapshot", metrics.snapshot, interval_s=60)
    sched.start()
    # ... later ...
    sched.stop()

"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("cairo.core.scheduler")


@dataclass
class Job:
    """One scheduled unit of work."""

    name: str
    fn: Callable[[], Any]
    interval_s: float = 0.0  # 0 = one-shot
    next_run: float = field(default_factory=time.time)
    enabled: bool = True
    last_run: float = 0.0
    last_duration_ms: float = 0.0
    last_error: Optional[str] = None
    run_count: int = 0
    meta: Dict[str, Any] = field(default_factory=dict)

    def is_due(self, now: float) -> bool:
        return self.enabled and self.next_run <= now


class JobScheduler:
    """Daemon-thread scheduler with interval/one-shot jobs."""

    def __init__(self, tick_seconds: float = 10.0):
        self._tick = float(tick_seconds)
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._started = False

    # -- job management --------------------------------------------------------
    def schedule(self, name: str, fn: Callable[[], Any],
                 interval_s: float = 0.0, *,
                 start_after_s: float = 0.0,
                 meta: Optional[Dict[str, Any]] = None) -> Job:
        """Add or replace a job. ``interval_s=0`` means run once."""
        with self._lock:
            if interval_s < 0:
                raise ValueError("interval_s must be >= 0")
            job = Job(
                name=name,
                fn=fn,
                interval_s=float(interval_s),
                next_run=time.time() + start_after_s,
                meta=meta or {},
            )
            self._jobs[name] = job
            return job

    def unschedule(self, name: str) -> bool:
        with self._lock:
            if name in self._jobs:
                del self._jobs[name]
                return True
            return False

    def get(self, name: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(name)

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._job_to_dict(j) for j in self._jobs.values()]

    def _job_to_dict(self, job: Job) -> Dict[str, Any]:
        return {
            "name": job.name,
            "interval_s": job.interval_s,
            "enabled": job.enabled,
            "next_run": job.next_run,
            "last_run": job.last_run,
            "last_duration_ms": job.last_duration_ms,
            "last_error": job.last_error,
            "run_count": job.run_count,
            "meta": job.meta,
        }

    def enable(self, name: str, enabled: bool = True) -> bool:
        with self._lock:
            job = self._jobs.get(name)
            if job is None:
                return False
            job.enabled = enabled
            if enabled and job.next_run <= time.time():
                job.next_run = time.time() + 0.001
            return True

    # -- lifecycle -------------------------------------------------------------
    def start(self) -> "JobScheduler":
        if self._started and self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="cairo-scheduler",
                                        daemon=True)
        self._thread.start()
        self._started = True
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)
            self._thread = None
        self._started = False

    # -- tick loop -------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.wait(self._tick):
            now = time.time()
            due: List[Job] = []
            with self._lock:
                for job in self._jobs.values():
                    if job.is_due(now):
                        due.append(job)
            if not due:
                continue
            for job in due:
                self._execute(job, now)

    def _execute(self, job: Job, now: float) -> None:
        start = time.perf_counter()
        try:
            result = job.fn()
            if hasattr(result, "__await__"):
                # If the job returns a coroutine, we can't run it here.
                # Log and skip — async jobs should use a dedicated loop.
                log.warning("job %s returned a coroutine; not awaited", job.name)
            job.last_error = None
        except Exception as exc:
            job.last_error = str(exc)
            log.exception("job %s failed", job.name)
        duration = (time.perf_counter() - start) * 1000.0
        job.last_duration_ms = duration
        job.last_run = now
        job.run_count += 1
        if job.interval_s > 0:
            # Schedule next run from *now* (not from due time) to avoid drift
            job.next_run = now + job.interval_s
        else:
            # One-shot: disable after run
            job.enabled = False

    # -- introspection ---------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "tick_seconds": self._tick,
                "jobs_total": len(self._jobs),
                "jobs_enabled": sum(1 for j in self._jobs.values() if j.enabled),
                "jobs_due_now": sum(1 for j in self._jobs.values() if j.is_due(time.time())),
                "jobs": [self._job_to_dict(j) for j in self._jobs.values()],
            }


__all__ = ["Job", "JobScheduler"]