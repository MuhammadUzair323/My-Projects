"""Android fleet tools: device list, read-only shell, screenshots, SMS.

Every live call shells out to ``adb`` (path from config) and is
therefore ``local_only`` — a cloud-routed turn can never reach the
fleet. Shell access is restricted to a read-only allowlist; SMS is
additionally gated behind the ``adb_allow_sms`` switch (default off),
matching the blueprint rule that destructive actions need explicit
confirmation.

Offline companions (no adb binary needed) round out the module:

* :func:`parse_battery_dump` / :func:`parse_meminfo_dump` — turn raw
  ``dumpsys`` output into structured data.
* :func:`filter_logcat` — severity/tag/substring filtering with counts.
* :func:`make_stub_png` — valid PNG from the stdlib, for exercising the
  screenshot pipeline offline.
* :class:`MockDevice` / :class:`MockFleet` — a simulated fleet with
  battery/memory/logcat state, exposed through ``adb.mock_status``.
"""
from __future__ import annotations

import shutil
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

# Read-only by design. Anything not on this list is refused, so the
# model cannot steer adb into a state-changing subcommand.
SHELL_ALLOWLIST = (
    "dumpsys battery",
    "dumpsys cpuinfo",
    "dumpsys window displays",
    "getprop",
    "pm list packages",
    "pm list users",
    "settings get global",
    "dumpsys meminfo",
)

ADB_TIMEOUT_S = 15.0


def _adb(config: Config) -> Optional[str]:
    """Return a usable adb binary path, or None when missing."""
    cand = config.adb_path or "adb"
    return cand if shutil.which(cand) else None


def _run_adb(config: Config, args: List[str],
              timeout: float = ADB_TIMEOUT_S) -> Dict[str, Any]:
    exe = _adb(config)
    if exe is None:
        return {"error": "adb binary not found on PATH"}
    try:
        proc = subprocess.run([exe, *args], capture_output=True,
                              text=True, timeout=timeout)
        return {"rc": proc.returncode,
                "stdout": proc.stdout.strip()[:8000],
                "stderr": proc.stderr.strip()[:2000]}
    except subprocess.TimeoutExpired:
        return {"error": "adb timed out"}
    except OSError as exc:
        return {"error": f"adb failed to start: {exc}"}


def devices(config: Optional[Config] = None) -> Dict[str, Any]:
    cfg = config or get_config()
    out = _run_adb(cfg, ["devices"])
    seen = set()
    for line in out.get("stdout", "").splitlines()[1:]:
        if "\tdevice" in line:
            seen.add(line.split("\t")[0])
    out["configured_devices"] = [d for d in cfg.android_devices
                                 if d in seen]
    return out


def shell(command: str, serial: str = "",
          config: Optional[Config] = None) -> Dict[str, Any]:
    """Run a read-only adb shell command on one device."""
    cfg = config or get_config()
    cmd = command.strip()
    if cmd not in SHELL_ALLOWLIST:
        return {"error": f"command not allowed: {cmd}",
                "allowed": list(SHELL_ALLOWLIST)}
    args: List[str] = []
    if serial:
        args += ["-s", serial]
    args += ["shell", cmd]
    out = _run_adb(cfg, args)
    out["command"] = cmd
    return out


def screenshot(serial: str, config: Optional[Config] = None,
               max_mb: int = 8) -> Dict[str, Any]:
    """Capture a device screenshot via ``exec-out screencap -p`` and
    store it under the cache dir (PNG, size-capped)."""
    import time
    cfg = config or get_config()
    if serial and cfg.android_devices and serial not in cfg.android_devices:
        return {"error": f"device {serial} is not in the configured fleet"}
    cache = Path(cfg.cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / f"adb_{serial}_{time.time_ns()}.png"
    exe = _adb(cfg)
    if exe is None:
        return {"error": "adb binary not found on PATH"}
    try:
        proc = subprocess.run(
            [exe, "-s", serial, "exec-out", "screencap", "-p"],
            capture_output=True, timeout=ADB_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"error": "screencap timed out"}
    if proc.returncode != 0:
        return {"error": "screencap failed",
                "stderr": proc.stderr[:500].decode(errors="ignore")}
    data = proc.stdout
    cap = max_mb * 1024 * 1024
    if len(data) > cap:
        return {"error": f"screenshot too large ({len(data)} bytes)"}
    dest.write_bytes(data)
    return {"path": str(dest), "bytes": len(data)}


def send_sms(serial: str, number: str, body: str,
             config: Optional[Config] = None,
             confirmed: bool = False) -> Dict[str, Any]:
    """Send an SMS only after an explicit local-user confirmation."""
    cfg = config or get_config()
    if confirmed is not True:
        return {"error": "SMS requires explicit confirmation in the local HUD"}
    if not cfg.adb_allow_sms:
        return {"error": "SMS is disabled; set CAIRO_ADB_ALLOW_SMS=true to enable"}
    if (not isinstance(serial, str)
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", serial)
            or serial.startswith("-")):
        return {"error": "device serial must contain 1-128 safe characters"}
    if serial and cfg.android_devices and serial not in cfg.android_devices:
        return {"error": f"device {serial} is not in the configured fleet"}
    if not isinstance(number, str):
        return {"error": "number must be a string"}
    normalized_number = re.sub(r"[ -]", "", number or "")
    if not re.fullmatch(r"\+?\d{7,15}", normalized_number):
        return {"error": "number must contain 7-15 digits and an optional leading +"}
    if not isinstance(body, str) or not body.strip() or "\x00" in body:
        return {"error": "SMS body must be non-empty text without NUL characters"}
    if len(body) > 1000:
        return {"error": "SMS body exceeds the 1000 character limit"}
    remote_command = (
        "service call isms transact 2 "
        f"--arg {shlex.quote(normalized_number)} "
        f"--arg_string {shlex.quote(body)}"
    )
    out = _run_adb(cfg, ["-s", serial, "shell", remote_command])
    out["sms"] = {"to": number, "chars": len(body)}
    return out



# ---------------------------------------------------------------------------
# Offline parsing helpers (no adb binary required)
# ---------------------------------------------------------------------------

def parse_battery_dump(text: str) -> Dict[str, Any]:
    """Parse ``dumpsys battery`` output into structured fields."""
    if not text or not text.strip():
        return {"error": "empty battery dump"}
    out: Dict[str, Any] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if key == "level" or key == "scale" or key == "temperature":
            try:
                out[key] = int(val)
            except ValueError:
                out[key] = val
        elif key in ("voltage", "current now"):
            try:
                out[key] = int(val)
            except ValueError:
                out[key] = val
        else:
            out[key] = val
    if "level" in out and out.get("scale"):
        out["level_pct"] = round(
            100.0 * out["level"] / out["scale"], 1)
    status = out.get("status", "").lower()
    out["charging"] = status in ("charging", "full") or \
        out.get("plugged") in (1, "1")
    health = out.get("health")
    if isinstance(health, int):
        out["health_name"] = {1: "unknown", 2: "good", 3: "overheat",
                               4: "overvoltage", 5: "failure",
                               6: "cold"}.get(health, "unknown")
    temp = out.get("temperature")
    if isinstance(temp, int):
        out["temp_c"] = round(temp / 10.0, 1)
    return out


def parse_meminfo_dump(text: str) -> Dict[str, Any]:
    """Parse ``dumpsys meminfo`` output (totals + top processes)."""
    if not text or not text.strip():
        return {"error": "empty meminfo dump"}
    out: Dict[str, Any] = {}
    top: List[Dict[str, Any]] = []
    for line in text.splitlines():
        ls = line.strip()
        m = re_mem_total.match(ls)
        if m:
            out["total_kb"] = int(m.group(1))
            out["total_mb"] = round(int(m.group(1)) / 1024, 1)
            continue
        m2 = re_mem_avail.match(ls)
        if m2:
            out["avail_kb"] = int(m2.group(1))
            out["avail_mb"] = round(int(m2.group(1)) / 1024, 1)
            continue
        m3 = re_mem_used.match(ls)
        if m3:
            out["used_kb"] = int(m3.group(1))
            out["used_mb"] = round(int(m3.group(1)) / 1024, 1)
            continue
        m_proc = _re.match(r"^Process '([^']+)'", ls)
        if m_proc:
            kb = None
            for tok in ls.split(":")[1:]:
                for w in tok.split():
                    if w.endswith("K") and w[:-1].isdigit():
                        kb = int(w[:-1])
                        break
                    if w.isdigit():
                        kb = int(w)
                        break
                if kb is not None:
                    break
            if kb is not None:
                top.append({"process": m_proc.group(1), "kb": kb})
            continue
        if ls.startswith("App ") or ls.startswith("TOTAL "):
            # e.g. "App ...: 123456 K: 20480 K: 10240 ..."
            parts = ls.split()
            if len(parts) >= 2:
                name = ls.split(":", 1)[0].strip()
                kb = None
                for tok in parts[1:]:
                    if tok.endswith("K") and tok[:-1].isdigit():
                        kb = int(tok[:-1])
                        break
                if kb is not None:
                    top.append({"process": name, "kb": kb})
    if "used_kb" in out and "total_kb" in out and out["total_kb"]:
        out["used_pct"] = round(100.0 * out["used_kb"] / out["total_kb"], 1)
    if out.get("total_kb") and out.get("avail_kb"):
        out["free_mb"] = round(out["total_mb"] - out["avail_mb"], 1)
    top.sort(key=lambda p: -p["kb"])
    out["top_processes"] = top[:10]
    if "used_kb" not in out and "total_kb" not in out:
        return {"error": "could not find memory totals in dump",
                "raw_head": text[:300]}
    return out


# Precompiled at module import time (defined here for py_compile clarity)
import re as _re
re_mem_total = _re.compile(r"^Total RAM:\s*(\d+)")
re_mem_avail = _re.compile(r"^Free:\s*(\d+)")
re_mem_used = _re.compile(r"^Used:\s*(\d+)")


def register(registry: ToolRegistry, config: Optional[Config] = None) -> None:
    cfg = config or get_config()
    registry.register(ToolSpec(
        name="adb.devices",
        description="List adb devices currently attached, and which of "
                    "them are in the configured fleet.",
        parameters={},
        fn=lambda: devices(cfg),
        local_only=True, timeout_s=ADB_TIMEOUT_S))
    registry.register(ToolSpec(
        name="adb.shell",
        description="Run a read-only adb shell command (dumpsys battery, "
                    "getprop, pm list packages, ...) on a device.",
        parameters={"command": "str", "serial": "str"},
        fn=lambda command, serial="": shell(command, serial, cfg),
        local_only=True, timeout_s=ADB_TIMEOUT_S))
    registry.register(ToolSpec(
        name="adb.screenshot",
        description="Capture a device screenshot to the local cache dir.",
        parameters={"serial": "str"},
        fn=lambda serial: screenshot(serial, cfg),
        local_only=True, timeout_s=ADB_TIMEOUT_S))
    # SMS is deliberately not exposed as an LLM tool. It is available
    # only through the HUD's explicit confirmation flow.
    _MOCK_FLEET = MockFleet()
    registry.register(ToolSpec(
        name="adb.mock_status",
        description="Offline mock fleet status: battery, memory and "
                    "logcat samples for simulated devices (no hardware "
                    "required).",
        parameters={"serial": "str"},
        fn=lambda serial="": _MOCK_FLEET.status(serial),
        local_only=True))
    registry.register(ToolSpec(
        name="adb.parse_battery",
        description="Parse a dumpsys battery dump into structured "
                    "battery fields (level %, charging, temp C, ...).",
        parameters={"text": "str"},
        fn=lambda text="": parse_battery_dump(text),
        local_only=True))
    registry.register(ToolSpec(
        name="adb.parse_meminfo",
        description="Parse a dumpsys meminfo dump into totals and top "
                    "processes.",
        parameters={"text": "str"},
        fn=lambda text="": parse_meminfo_dump(text),
        local_only=True))
    registry.register(ToolSpec(
        name="adb.filter_logcat",
        description="Filter raw logcat text by minimum level, tag or "
                    "substring; returns severity counts + lines.",
        parameters={"text": "str", "level": "str", "tag": "str",
                    "contains": "str"},
        fn=lambda text="", level="", tag="", contains="":
        filter_logcat(text, level or None, tag or None,
                      contains or None),
        local_only=True))


# ---------------------------------------------------------------------------
# Logcat filtering
# ---------------------------------------------------------------------------

_LOGCAT_LINE = _re.compile(
    r"^\s*(\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2}\.\d{3})\s+(\d+)\s+(\d+)\s+"
    r"([VDWIPE])\s+(.+?):\s*(.*)$")


def filter_logcat(text: str, level: Optional[str] = None,
                  tag: Optional[str] = None,
                  contains: Optional[str] = None,
                  limit: int = 200) -> Dict[str, Any]:
    """Filter raw logcat output by level / tag / substring.

    ``level`` accepts the minimum severity: 'V' everything, 'D' drops
    verbose, 'I' drops debug+verbose, 'W' info+debug+verbose, 'E' errors
    only, 'F' fatal only. Unparsed lines are kept in ``raw``.
    """
    order = {"V": 0, "D": 1, "I": 2, "W": 3, "E": 4, "F": 5}
    min_level = order.get((level or "V").upper(), 0)
    tag_l = (tag or "").lower()
    needle = (contains or "").lower()
    counts: Dict[str, int] = {}
    kept: List[str] = []
    raw_unparsed = 0
    for ln in (text or "").splitlines():
        if not ln.strip():
            continue
        m = _LOGCAT_LINE.match(ln)
        if m:
            _, ts, _, _, sev, t, msg = m.groups()
            counts[sev] = counts.get(sev, 0) + 1
            if order.get(sev, 0) < min_level:
                continue
            if tag_l and t.lower() != tag_l:
                continue
            if needle and needle not in (msg + " " + t).lower():
                continue
        else:
            # not a standard logcat line — keep only when no filters
            raw_unparsed += 1
            if min_level == 0 and not tag_l and not needle:
                kept.append(ln.rstrip())
            continue
        kept.append(ln.rstrip())
        if len(kept) >= limit:
            break
    return {
        "level_filter": level or "V",
        "tag_filter": tag,
        "contains": contains,
        "severity_counts": counts,
        "lines": kept,
        "total_kept": len(kept),
        "unparsed_lines": raw_unparsed,
        "truncated": len((text or "").splitlines()) > limit + raw_unparsed,
    }


# ---------------------------------------------------------------------------
# Stub screenshot (valid PNG, stdlib only)
# ---------------------------------------------------------------------------

def make_stub_png(width: int = 1080, height: int = 1920,
                  rgb=(41, 50, 68)) -> bytes:
    """Generate a solid-colour PNG entirely with the stdlib.

    Used to exercise the screenshot pipeline offline. Produces a
    valid, decodable PNG (zlib + manual CRC32 chunk framing).
    """
    import struct
    import zlib
    width = max(1, min(int(width), 4096))
    height = max(1, min(int(height), 4096))
    r, g, b = (rgb or (0, 0, 0))[:3] if isinstance(rgb, (list, tuple)) \
        else (0, 0, 0)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # Each scanline: filter byte 0 + RGB pixels
    row = b"\x00" + bytes((r, g, b)) * width
    idat = zlib.compress(row * height, level=6)
    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) +
           chunk(b"IEND", b""))
    return png




# ---------------------------------------------------------------------------
# Offline mock fleet
# ---------------------------------------------------------------------------

class MockDevice:
    """Simulated Android device: battery, memory, logcat, screencap.

    Lets the HUD / tooling exercise the full fleet pipeline with zero
    hardware — every method returns the same shapes the real adb paths
    produce.
    """

    def __init__(self, serial: str = "MOCK0001",
                 model: str = "Pixel 8 (mock)",
                 android_version: str = "14",
                 battery_level: int = 80,
                 mem_total_kb: int = 8_000_000,
                 mem_used_kb: int = 3_200_000,
                 logcat_capacity: int = 4096):
        self.serial = serial
        self.model = model
        self.android_version = android_version
        self.battery_level = battery_level
        self.battery_status = "Discharging"
        self.battery_temp = 310  # tenths of a degree C
        self.battery_voltage = 3_950
        self.mem_total_kb = mem_total_kb
        self.mem_used_kb = mem_used_kb
        self.cpu_usage = 12
        self.packages: Dict[str, str] = {
            "com.android.systemui": "14",
            "com.android.settings": "14",
            "com.example.app": "1.2.3",
        }
        self._logcat: List[str] = []
        self._logcat_cap = logcat_capacity

    # -- state mutation ------------------------------------------------------
    def drain_battery(self, pct: int = 5) -> None:
        self.battery_level = max(0, self.battery_level - pct)

    def charge_battery(self, pct: int = 10) -> None:
        self.battery_level = min(100, self.battery_level + pct)
        self.battery_status = "Charging"

    def set_memory_used(self, used_kb: int) -> None:
        self.mem_used_kb = max(0, min(used_kb, self.mem_total_kb))

    def set_cpu(self, pct: int) -> None:
        self.cpu_usage = max(0, min(pct, 100))

    def install_package(self, package: str, version: str = "1.0") -> None:
        self.packages[package] = version

    def append_logcat(self, entries: List[Dict[str, Any]]) -> None:
        import datetime as _dt
        now = _dt.datetime.now()
        for i, e in enumerate(entries):
            ts = now + _dt.timedelta(seconds=i)
            line = (f"01-01 {ts.strftime('%H:%M:%S')}.000 12345 12345 "
                    f"{e.get('level', 'I')} {e.get('tag', 'Mock')}: "
                    f"{e.get('message', '')}")
            self._logcat.append(line)
            self._logcat = self._logcat[-self._logcat_cap:]

    # -- dump generators ------------------------------------------------------
    def battery_dump(self) -> str:
        return "\n".join([
            "Current Battery Service state:",
            f"  Status: {self.battery_status}",
            "  Health: 2",
            f"  Level: {self.battery_level}",
            "  Scale: 100",
            f"  Temperature: {self.battery_temp}",
            f"  Voltage: {self.battery_voltage}",
            "  Technology: Li-ion",
            "  Plugged: 0",
            "  AC powered: false",
            "  USB powered: false",
            "  Wireless powered: false",
        ])

    def meminfo_dump(self) -> str:
        free = self.mem_total_kb - self.mem_used_kb
        return "\n".join([
            "Applications Memory Usage (in Kilobytes):",
            "App: com.example.app (pid 2001)",
            "Process 'com.android.systemui':  200000K",
            "",
            f"Total RAM: {self.mem_total_kb}",
            f"Free: {free}",
            f"Used: {self.mem_used_kb}",
        ])

    def logcat(self) -> str:
        return "\n".join(self._logcat)

    def screencap(self, width: int = 540, height: int = 960) -> bytes:
        return make_stub_png(width, height, (41, 50, 68))

    def getprop(self) -> str:
        return "\n".join([
            f"[ro.product.model]: [{self.model}]",
            f"[ro.build.version.release]: [{self.android_version}]",
            "[ro.boot.bootloader]: [mock]",
        ])

    def pm_list_packages(self) -> str:
        return "\n".join(f"package:{p}" for p in sorted(self.packages))



class MockFleet:
    """A named collection of :class:`MockDevice` instances."""

    def __init__(self, devices: Optional[List[MockDevice]] = None):
        self.devices = devices if devices is not None else [MockDevice()]

    def serials(self) -> List[str]:
        return [d.serial for d in self.devices]

    def get(self, serial: str) -> Optional[MockDevice]:
        for d in self.devices:
            if d.serial == serial:
                return d
        return None

    def devices_list(self) -> Dict[str, Any]:
        return {"devices": [
            {"serial": d.serial, "model": d.model,
             "android": d.android_version, "state": "device",
             "mock": True} for d in self.devices]}

    def status(self, serial: str = "") -> Dict[str, Any]:
        """Aggregated fleet status: battery, memory, top logcat lines."""
        targets = [self.get(serial)] if serial else self.devices
        targets = [t for t in targets if t is not None]
        out: List[Dict[str, Any]] = []
        for d in targets:
            b = parse_battery_dump(d.battery_dump())
            m = parse_meminfo_dump(d.meminfo_dump())
            lc = filter_logcat(d.logcat(), limit=10)
            out.append({
                "serial": d.serial,
                "model": d.model,
                "battery_pct": b.get("level_pct"),
                "battery_status": b.get("status"),
                "charging": b.get("charging"),
                "mem_used_mb": m.get("used_mb"),
                "mem_total_mb": m.get("total_mb"),
                "mem_used_pct": m.get("used_pct"),
                "logcat_samples": lc["lines"],
            })
        return {"fleet": out, "count": len(out)}

    def shell_mock(self, serial: str, command: str) -> Dict[str, Any]:
        """Route allowlisted shell commands to a mock device's dumps."""
        d = self.get(serial)
        if d is None:
            return {"error": f"no mock device {serial}"}
        cmd = command.strip()
        if cmd == "dumpsys battery":
            return {"rc": 0, "stdout": d.battery_dump(), "mock": True}
        if cmd == "dumpsys meminfo":
            return {"rc": 0, "stdout": d.meminfo_dump(), "mock": True}
        if cmd == "getprop":
            return {"rc": 0, "stdout": d.getprop(), "mock": True}
        if cmd == "pm list packages":
            return {"rc": 0, "stdout": d.pm_list_packages(), "mock": True}
        return {"error": f"command not allowed: {cmd}",
                "allowed": list(SHELL_ALLOWLIST)}


__all__ = ["MockDevice", "MockFleet", "parse_battery_dump",
           "parse_meminfo_dump", "filter_logcat", "make_stub_png"]
