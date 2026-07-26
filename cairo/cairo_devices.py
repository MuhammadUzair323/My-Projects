"""
cairo_devices.py — Android device-fleet control over local Wi-Fi ADB.
=======================================================================
Local-first, same as everything else in Cairo: every call here talks
directly, over your LAN, to `adb` (Android platform-tools) connected to
each phone via `adb connect <ip>:<port>`. Nothing goes over the
internet and nothing is proxied through a third party.

IMPORTANT — what this module can and can't do
-----------------------------------------------
ADB over Wi-Fi only works against a device that has *already* been
paired once: Developer Options + Wireless debugging turned on, and the
device's on-screen RSA key prompt accepted (or `adb pair` completed on
Android 11+). That one-time physical step is what authorizes your
laptop — this module has no way around it, and isn't trying to.

`unlock_all_devices()` below wakes the screen and swipes up. That's it.
It dismisses a bare "swipe to unlock" screen — the kind you'd
deliberately set on a dedicated automation/kiosk phone. It does **not**
attempt to enter a PIN, pattern, password, or defeat biometric lock —
there's no ADB shell command that does that on a secured device, and
this module doesn't try to fake one. If you want `unlock_all_devices`
to work, turn off the lock screen (Settings → Security → Screen lock →
None/Swipe) on the phones you're dedicating to this.

Setup
-----
1. Install Android platform-tools and make sure `adb` is on PATH.
2. One-time per device: enable Developer Options → Wireless debugging,
   then `adb pair <ip>:<port>` (Android 11+) or `adb tcpip 5555` over a
   USB cable once (older versions).
3. Add your fleet's LAN addresses to config.py:

       ANDROID_DEVICES = ["192.168.1.23:5555", "192.168.1.31:5555"]

   (find each phone's IP under Settings → About phone → Status, or
   Settings → Wi-Fi → your network → IP address)
"""
import asyncio
import shlex
from dataclasses import dataclass
from typing import List, Optional, Tuple


def _load_device_list() -> List[str]:
    """Reads ANDROID_DEVICES from config.py — same optional-config
    pattern main.py already uses for PROJECT_DIRS/TODAY_SCHEDULE."""
    try:
        import config
        return list(getattr(config, "ANDROID_DEVICES", []))
    except ImportError:
        return []


@dataclass
class DeviceResult:
    device: str
    ok: bool
    detail: str = ""


async def _run_adb(*args: str, timeout: float = 12.0) -> Tuple[int, str, str]:
    """
    Runs a single adb command via asyncio subprocess — never blocks the
    WebSocket event loop CairoBridge runs on, unlike subprocess.run().
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            "adb", *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return -1, "", "adb not found on PATH — install Android platform-tools"

    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return -1, "", "timed out"

    return proc.returncode, stdout.decode(errors="ignore").strip(), stderr.decode(errors="ignore").strip()


async def connect_device(addr: str) -> bool:
    """adb connect is idempotent — safe to call even if already connected."""
    code, out, err = await _run_adb("connect", addr)
    low = out.lower()
    return "connected to" in low or "already connected" in low


async def connect_all(devices: Optional[List[str]] = None) -> List[DeviceResult]:
    devices = devices or _load_device_list()
    results = []
    for addr in devices:
        ok = await connect_device(addr)
        results.append(DeviceResult(addr, ok, "connected" if ok else "unreachable"))
    return results


async def wake_and_swipe(addr: str) -> DeviceResult:
    """Wakes the screen and swipes up — only dismisses a lock-free
    ('swipe to unlock') screen. See module docstring for what this
    intentionally does not do."""
    await _run_adb("-s", addr, "shell", "input", "keyevent", "KEYCODE_WAKEUP")
    await asyncio.sleep(0.3)
    code, out, err = await _run_adb(
        "-s", addr, "shell", "input", "swipe", "540", "1600", "540", "800", "200"
    )
    return DeviceResult(addr, code == 0, err if code != 0 else "woken")


async def unlock_all_devices(devices: Optional[List[str]] = None) -> List[DeviceResult]:
    """Connects to and wakes every configured device in parallel."""
    devices = devices or _load_device_list()
    if not devices:
        return []
    await connect_all(devices)
    return list(await asyncio.gather(*(wake_and_swipe(d) for d in devices)))


async def launch_and_search_youtube(
    search_query: str, devices: Optional[List[str]] = None
) -> List[DeviceResult]:
    """Launches the YouTube app on every configured device via an Android
    VIEW intent pointed at a search-results URL."""
    devices = devices or _load_device_list()
    if not devices:
        return []
    await connect_all(devices)

    async def _one(addr: str) -> DeviceResult:
        url = f"https://www.youtube.com/results?search_query={shlex.quote(search_query)}"
        code, out, err = await _run_adb(
            "-s", addr, "shell", "am", "start",
            "-a", "android.intent.action.VIEW",
            "-d", url,
            "com.google.android.youtube",
        )
        return DeviceResult(addr, code == 0, err if code != 0 else "launched")

    return list(await asyncio.gather(*(_one(d) for d in devices)))


def summarize(results: List[DeviceResult]) -> str:
    """Turns a batch of DeviceResults into one Cairo-voice line."""
    if not results:
        return "No devices configured — add ANDROID_DEVICES to config.py."
    ok = [r.device for r in results if r.ok]
    bad = [r.device for r in results if not r.ok]
    parts = []
    if ok:
        parts.append(f"{len(ok)} device{'s' if len(ok) != 1 else ''} responding")
    if bad:
        parts.append(f"{len(bad)} unreachable ({', '.join(bad)})")
    return ", ".join(parts) + "."
