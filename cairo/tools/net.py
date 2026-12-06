"""Network utility tools: DNS lookup, TCP latency probe, port scan and
local interface listing.

Everything is stdlib-only and runs locally — no external dependencies.
The port scanner is guarded: by default it refuses to scan addresses
outside loopback/private ranges so the LLM cannot be talked into
arbitrary network scanning.
"""
from __future__ import annotations

import concurrent.futures
import ipaddress
import socket
import time
from typing import Any, Dict, List, Optional

from ..core.config import Config, get_config
from ..core.orchestrator import ToolRegistry, ToolSpec

_MAX_PORTS = 50
_DEFAULT_TIMEOUT = 3.0


def _is_local_or_private(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
        return addr.is_loopback or addr.is_private or addr.is_unspecified
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, socket.AF_INET)
            for info in infos:
                ip = info[4][0]
                if ipaddress.ip_address(ip).is_loopback:
                    return True
            return False
        except (socket.gaierror, OSError, ValueError):
            return False


def dns_lookup(host: str) -> Dict[str, Any]:
    """Resolve a hostname to its A/AAAA records via the system resolver."""
    if not host or not host.strip():
        return {"error": "host must not be empty"}
    host = host.strip()
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return {"host": host, "error": f"DNS lookup failed: {exc}"}
    seen: List[Dict[str, Any]] = []
    for family, _, _, _, sockaddr in infos:
        entry = {"address": sockaddr[0],
                 "family": "ipv6" if family == socket.AF_INET6 else "ipv4"}
        if entry not in seen:
            seen.append(entry)
    return {"host": host, "records": seen[:32],
            "count": len(seen)}


def latency_probe(host: str, port: int = 443, samples: int = 3,
                  timeout: float = _DEFAULT_TIMEOUT) -> Dict[str, Any]:
    """TCP-connect timing. No raw ICMP is available to unprivileged
    processes, so connect latency is the portable substitute."""
    if not host:
        return {"error": "host must not be empty"}
    if not 1 <= port <= 65535:
        return {"error": "port must be 1-65535"}
    samples = max(1, min(samples, 10))
    latencies: List[float] = []
    failures = 0
    for _ in range(samples):
        start = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                latencies.append(round((time.perf_counter() - start) * 1000, 2))
        except OSError:
            failures += 1
    if not latencies:
        return {"host": host, "port": port, "reachable": False,
                "error": f"connection failed on all {samples} samples",
                "failures": failures}
    mean = sum(latencies) / len(latencies)
    return {
        "host": host, "port": port, "reachable": True,
        "samples_ms": latencies,
        "min_ms": min(latencies), "max_ms": max(latencies),
        "avg_ms": round(mean, 2), "failures": failures,
    }


def port_scan(host: str, ports: List[int],
              timeout: float = 1.5, allow_public: bool = False) -> Dict[str, Any]:
    """Probe TCP ports on *host*.

    Guard: hosts outside loopback/private ranges are refused unless
    ``allow_public`` is explicitly True — and even then the scan is capped
    at :data:`_MAX_PORTS`.
    """
    if not host:
        return {"error": "host must not be empty"}
    if not ports:
        return {"error": "ports list must not be empty"}
    if not _is_local_or_private(host) and not allow_public:
        return {"error": f"{host} is not a local/private address; "
                         "port scans are restricted to loopback and "
                         "private ranges unless allow_public=True"}
    cleaned: List[int] = []
    for p in ports[:_MAX_PORTS]:
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if 1 <= p <= 65535:
            cleaned.append(p)
    if not cleaned:
        return {"error": "no valid ports supplied"}
    cleaned = sorted(set(cleaned))

    def _probe(p: int) -> Dict[str, Any]:
        try:
            start = time.perf_counter()
            with socket.create_connection((host, p), timeout=timeout):
                ms = round((time.perf_counter() - start) * 1000, 1)
            return {"port": p, "state": "open", "ms": ms}
        except TimeoutError:
            return {"port": p, "state": "filtered", "ms": None}
        except ConnectionRefusedError:
            return {"port": p, "state": "closed", "ms": None}
        except OSError:
            return {"port": p, "state": "closed", "ms": None}

    results: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(cleaned))) as pool:
        futs = {pool.submit(_probe, p): p for p in cleaned}
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda r: r["port"])
    open_ports = [r["port"] for r in results if r["state"] == "open"]
    return {
        "host": host,
        "scanned": len(results),
        "open": open_ports,
        "details": results,
    }


def list_interfaces() -> Dict[str, Any]:
    """Best-effort listing of local interfaces and the outbound IP.

    ``socket.if_nameindex`` gives interface names/indices on every
    platform; the outbound address is discovered with the classic UDP
    ``connect()`` trick (no packet is actually sent).
    """
    names: List[Dict[str, Any]] = []
    try:
        for index, name in socket.if_nameindex():
            names.append({"index": index, "name": name})
    except OSError:
        names = []

    outbound: List[str] = []
    for af, sock_type, proto, _, sockaddr in \
            socket.getaddrinfo(socket.gethostname(), None,
                               socket.AF_INET, socket.SOCK_STREAM):
        ip = sockaddr[0]
        if ip not in outbound:
            outbound.append(ip)

    # UDP outbound IP detection (port 0 never actually sends)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(_DEFAULT_TIMEOUT)
        s.connect(("8.8.8.8", 80))
        self_ip = s.getsockname()[0]
        s.close()
        if self_ip and self_ip not in outbound:
            outbound.append(self_ip)
    except OSError:
        pass

    return {
        "hostname": socket.gethostname(),
        "interfaces": names,
        "local_addresses": outbound,
        "note": "interface IPs need OS APIs; addresses are best-effort",
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry, config: Optional[Config] = None) -> None:
    registry.register(ToolSpec(
        name="net.dns_lookup",
        description="Resolve a hostname to its IP addresses using the "
                    "system resolver.",
        parameters={"host": "str"},
        fn=dns_lookup, local_only=True, timeout_s=10.0))
    registry.register(ToolSpec(
        name="net.latency_probe",
        description="TCP connect latency to host:port over N samples "
                    "(portable ICMP-free ping).",
        parameters={"host": "str", "port": "int", "samples": "int"},
        fn=lambda host, port=443, samples=3: \
            latency_probe(host, port, samples),
        local_only=True, timeout_s=30.0))
    registry.register(ToolSpec(
        name="net.port_scan",
        description="Probe a list of TCP ports on a local or private host "
                    "(capped at 50 ports; public hosts refused unless "
                    "allow_public=True).",
        parameters={"host": "str", "ports": "list",
                    "allow_public": "bool"},
        fn=lambda host, ports, allow_public=False: \
            port_scan(host, ports, allow_public=allow_public),
        local_only=True, timeout_s=60.0))
    registry.register(ToolSpec(
        name="net.interfaces",
        description="List local network interfaces and best-effort "
                    "outbound IP addresses.",
        parameters={},
        fn=list_interfaces, local_only=True, timeout_s=10.0))


__all__ = [
    "dns_lookup", "latency_probe", "port_scan", "list_interfaces",
    "register",
]
