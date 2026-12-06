"""Web fetch tool: stdlib urllib, GET-only, size-capped.

The tool reads a public URL and returns the body as text. It is NOT
marked local_only (a cloud turn may legitimately fetch public pages)
but it refuses loopback/private targets by default to avoid probing
the local network — the assistant's own server is never in scope.
"""
from __future__ import annotations

import ipaddress
import urllib.error
import urllib.request
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from ..core.orchestrator import ToolRegistry, ToolSpec

MAX_BYTES = 256 * 1024
TIMEOUT_S = 15.0
USER_AGENT = "CairoLocalAgent/0.1"
MAX_REDIRECTS = 5


def _resolve(host: str, port: int):
    import socket

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror):
        return []
    return list(dict.fromkeys(info[4][0] for info in infos))


def _is_public_host(host: str, port: int = 80) -> bool:
    addrs = _resolve(host, port)
    if not addrs:
        return False
    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


def _is_public_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError:
        return False
    return bool(host) and _is_public_host(host, port)


class _PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS
    max_repeats = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, new_url):
        if not _is_public_url(new_url):
            raise urllib.error.URLError(
                "refusing redirect to a non-public HTTP(S) destination")
        return super().redirect_request(req, fp, code, msg, headers, new_url)


def _open_public_url(request: urllib.request.Request, timeout: float):
    opener = urllib.request.build_opener(_PublicRedirectHandler())
    return opener.open(request, timeout=timeout)


def fetch(url: str, config: Optional[Any] = None,
          max_bytes: int = MAX_BYTES) -> Dict[str, Any]:
    if not isinstance(url, str) or not url.strip():
        return {"error": "url must be a non-empty string"}
    if not _is_public_url(url):
        return {"error": "refusing to fetch a private/loopback host"}
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
        return {"error": "max_bytes must be a positive integer"}
    if max_bytes > MAX_BYTES:
        return {"error": f"max_bytes must not exceed {MAX_BYTES}"}
    req = urllib.request.Request(
        url.strip(), headers={"User-Agent": USER_AGENT})
    try:
        with _open_public_url(req, timeout=TIMEOUT_S) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read(max_bytes + 1)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return {"error": f"fetch failed: {exc}"}
    truncated = len(raw) > max_bytes
    return {"url": url, "status": status, "truncated": truncated,
            "content": raw[:max_bytes].decode("utf-8", "replace")}


def register(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="web.fetch",
        description="Fetch a public http(s) page and return its text "
                    "(first 256 KB). Private, loopback, and redirect "
                    "destinations that are not public are refused.",
        parameters={"url": "str"},
        fn=lambda url: fetch(url),
        local_only=False, timeout_s=TIMEOUT_S + 5))
