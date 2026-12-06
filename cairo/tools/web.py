"""Web fetch tool: stdlib urllib, GET-only, size-capped.

The tool reads a public URL and returns the body as text. It is NOT
marked local_only (a cloud turn may legitimately fetch public pages)
but it refuses loopback/private targets by default to avoid probing
the local network — the assistant's own server is never in scope.
"""
from __future__ import annotations

import ipaddress
import urllib.request
from typing import Any, Dict, Optional

from ..core.orchestrator import ToolRegistry, ToolSpec

MAX_BYTES = 256 * 1024
TIMEOUT_S = 15.0
USER_AGENT = "CairoLocalAgent/0.1"


def _is_public_host(host: str) -> bool:
    addrs = _resolve(host)
    if not addrs:
        return False
    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return False
    return True


def _resolve(host: str):
    import socket
    if host in ("localhost", "127.0.0.1", "::1"):
        return [host]
    try:
        infos = socket.getaddrinfo(host, 80)
        return [a[4][0] for a in infos] or [host]
    except (OSError, socket.gaierror):
        return [host]


def fetch(url: str, config: Optional[Any] = None,
          max_bytes: int = MAX_BYTES) -> Dict[str, Any]:
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {"error": f"unsupported scheme: {parsed.scheme or 'none'}"}
    host = parsed.hostname or ""
    if not _is_public_host(host):
        return {"error": "refusing to fetch a private/loopback host"}
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read(max_bytes + 1)
    except (OSError, urllib.error.URLError) as exc:
        return {"error": f"fetch failed: {exc}"}
    truncated = len(raw) > max_bytes
    return {"url": url, "status": status, "truncated": truncated,
            "content": raw[:max_bytes].decode("utf-8", "replace")}


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="web.fetch",
        description="Fetch a public http(s) page and return its text "
                    "(first 256 KB). Private and loopback hosts are "
                    "refused.",
        parameters={"url": "str"},
        fn=lambda url: fetch(url),
        local_only=False, timeout_s=TIMEOUT_S + 5))
