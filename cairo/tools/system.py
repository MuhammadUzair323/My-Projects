"""System monitoring tools — CPU, memory, disk, uptime, top processes.

Stdlib only. On Windows we read the performance counters through
``ctypes`` (GlobalMemoryStatusEx, GetTickCount64); elsewhere we fall
back to ``/proc``. Everything is read-only telemetry: reading a gauge
grants no capability, so the plain status tool is usable even in
cloud-routed turns, while process inspection stays local_only.
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from ..core.orchestrator import ToolRegistry, ToolSpec


def _windows_memory() -> Dict[str, Any]:
    import ctypes
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    total, avail = stat.ullTotalPhys, stat.ullAvailPhys
    used = total - avail
    return {"total_bytes": total, "used_bytes": used,
            "available_bytes": avail,
            "used_percent": round(used / total * 100, 1) if total else 0.0}


def _linux_memory() -> Dict[str, Any]:
    info: Dict[str, int] = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            key, _, val = line.partition(":")
            info[key.strip()] = int(val.split()[0]) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    used = total - avail
    return {"total_bytes": total, "used_bytes": used,
            "available_bytes": avail,
            "used_percent": round(used / total * 100, 1) if total else 0.0}


def memory_status() -> Dict[str, Any]:
    if os.name == "nt":
        return _windows_memory()
    try:
        return _linux_memory()
    except OSError:
        return {"error": "memory info unavailable"}


def cpu_snapshot(prev: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """One-shot CPU sample. Pass the previous ``_state`` back in for a
    delta-based reading; a first call returns 0.0 with a fresh state."""
    if os.name == "nt":
        import ctypes
        idle, kernel, user = (ctypes.c_ulonglong(0) for _ in range(3))
        ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        # kernel time already includes idle; total = kernel + user.
        total_all = kernel.value + user.value
        idle_pct = (idle.value / total_all * 100) if total_all else 100.0
        return {"percent": round(max(0.0, min(100.0, 100.0 - idle_pct)), 1),
                "idle_percent": round(idle_pct, 1),
                "note": "lifetime-average (Windows)"}
    with open("/proc/stat") as fh:
        parts = fh.readline().split()[1:]
    vals = [int(p) for p in parts]
    idle = vals[3] + vals[4]
    total = sum(vals)
    if prev is None:
        return {"percent": 0.0,
                "_state": {"total": total, "idle": idle}}
    dtotal, didle = total - prev.get("total", 0), idle - prev.get("idle", 0)
    pct = 100.0 * (1 - didle / dtotal) if dtotal else 0.0
    return {"percent": round(max(0.0, min(100.0, pct)), 1),
            "_state": {"total": total, "idle": idle}}


def disk_status() -> Dict[str, Any]:
    import shutil
    total, used, free = shutil.disk_usage(os.path.expanduser("~"))
    return {"total_bytes": total, "used_bytes": used,
            "free_bytes": free,
            "used_percent": round(used / total * 100, 1) if total else 0.0}


def uptime() -> Dict[str, Any]:
    if os.name == "nt":
        import ctypes
        try:
            secs = ctypes.windll.kernel32.GetTickCount64() // 1000
            return {"seconds": secs, "human": _human(secs)}
        except Exception:
            return {"seconds": 0, "human": "unknown"}
    try:
        with open("/proc/uptime") as fh:
            return {"seconds": int(float(fh.read().split()[0])), "human": ""}
    except OSError:
        return {"seconds": 0, "human": "unknown"}


def _human(secs: int) -> str:
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h:
        parts.append(f"{h}h")
    if m:
        parts.append(f"{m}m")
    parts.append(f"{s}s")
    return "".join(parts[:2]) if len(parts) > 1 else parts[0]


def top_processes(limit: int = 10) -> List[Dict[str, Any]]:
    """Best-effort top-memory processes. On Windows we shell out to
    ``wmic`` when present; on POSIX we parse ``ps``. Pure inspection —
    no control is ever granted. Returns an empty list with a note when
    the tooling is unavailable."""
    import subprocess
    rows: List[Dict[str, Any]] = []
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["wmic", "process", "get", "Name,WorkingSetSize,ProcessID",
                 "/format:csv"],
                capture_output=True, text=True, timeout=10.0)
            for line in out.stdout.splitlines()[1:]:
                cols = [c.strip() for c in line.split(",") if c.strip() != ""]
                if len(cols) >= 3:
                    name, ws, pid = cols[-3], cols[-2], cols[-1]
                    rows.append({"name": name, "pid": pid,
                                 "memory_bytes": int(ws) if ws.isdigit() else 0})
        except (OSError, subprocess.SubprocessError):
            return []
    else:
        try:
            out = subprocess.run(
                ["ps", "-eo", "rss,comm,pid", "--sort=-rss",
                 f"-n", str(limit)],
                capture_output=True, text=True, timeout=10.0)
            for line in out.stdout.splitlines()[1:]:
                cols = line.split()
                if len(cols) >= 3:
                    rows.append({"memory_bytes": int(cols[0]) * 1024,
                                 "name": " ".join(cols[1:-1]), "pid": cols[-1]})
        except (OSError, subprocess.SubprocessError):
            return []
    rows.sort(key=lambda r: r.get("memory_bytes", 0), reverse=True)
    return rows[:limit]


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="system.status",
        description="Current CPU %, memory usage, disk usage and uptime "
                    "on this machine.",
        parameters={},
        fn=lambda: {"cpu": cpu_snapshot(), "memory": memory_status(),
                    "disk": disk_status(), "uptime": uptime()},
        local_only=False, timeout_s=10.0))
    registry.register(ToolSpec(
        name="system.top_processes",
        description="List the top processes by memory on this machine. "
                    "Read-only; cannot start or kill anything.",
        parameters={"limit": "int"},
        fn=lambda limit=10: {"processes": top_processes(int(limit))},
        local_only=True, timeout_s=15.0))
