"""Local-only HTTP server for the Cairo HUD.

Serves the Phase 3 ``cairo/web/`` static assets from the loopback
address and exposes a tiny JSON API the HUD needs to reach the
WebSocket layer:

* ``GET /api/health``   — liveness + server metadata.
* ``GET /api/ws-token`` — mint a one-time WebSocket upgrade token from
  the :class:`WSServer` the HUD talks to.

Security model:
  * binds to ``Config.host`` (127.0.0.1) only — the validator in
    :mod:`cairo.core.config` rejects any non-loopback host,
  * static paths are resolved with ``os.path.realpath`` and must stay
    inside the web root (``..`` segments and absolute paths are
    refused),
  * every response carries the configured CORS origin so the HUD can
    live in a different tab/port of the same machine.

Stdlib only: ``http.server.ThreadingHTTPServer`` + a
``SimpleHTTPRequestHandler`` subclass.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.server.hud")

# Default web root: cairo/web (created in Phase 3).
_DEFAULT_WEB_ROOT = Path(__file__).resolve().parent.parent / "web"


class _PathEscape(Exception):
    """Internal marker raised when a path would escape the web root."""


class _HUDHandler(SimpleHTTPRequestHandler):
    """Static files + a small JSON API, loopback-only."""

    # Set by HUDServer on the class before serving.
    _web_root: str = ""
    _cors_origin: str = ""
    _hud_server: Optional["HUDServer"] = None

    # -- path safety -----------------------------------------------------------
    def translate_path(self, path: str) -> str:
        """Override the stdlib resolver: refuse anything that escapes
        the web root. Handles ``..`` traversal, backslashes, and
        absolute-path injection, including percent-encoded forms."""
        from urllib.parse import unquote
        clean = unquote(path.split("?", 1)[0].split("#", 1)[0])
        clean = clean.replace("\\", "/")
        rel = clean.lstrip("/")
        root_real = os.path.realpath(self._web_root)
        candidate = os.path.realpath(os.path.join(root_real, rel))
        try:
            inside_root = os.path.commonpath(
                (os.path.normcase(root_real), os.path.normcase(candidate))
            ) == os.path.normcase(root_real)
        except ValueError:
            inside_root = False
        if not inside_root:
            log.warning("hud path-traversal attempt refused: %r", path)
            raise _PathEscape()
        return candidate

    # -- routing -----------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        parsed = self.path.split("?", 1)[0]
        if parsed.startswith("/api/"):
            self._serve_api(parsed)
            return
        try:
            super().do_GET()
        except _PathEscape:
            self.send_error(403, "Forbidden path")

    def _serve_api(self, path: str) -> None:
        if path == "/api/health":
            body: dict[str, Any] = {"status": "ok", "service": "cairo"}
        elif path == "/api/config":
            # Non-sensitive operational values only; lets the HUD
            # bootstrap the WS URL. No keys / user data here.
            cfg = self._hud_server.config if self._hud_server else None
            if cfg is None:
                self.send_json(503, {"error": "server not ready"})
                return
            body = {"service": "cairo", "host": cfg.host,
                    "http_port": cfg.http_port, "ws_port": cfg.ws_port,
                    "ws_heartbeat_interval": cfg.ws_heartbeat_interval,
                    "cors_allowed_origin": cfg.cors_allowed_origin}
        elif path == "/api/ws-token":
            ws = self._hud_server._ws_server if self._hud_server else None
            if ws is None:
                self.send_json(503, {"error": "websocket server not running"})
                return
            try:
                token = ws.issue_token()
            except Exception as exc:  # never leak internals to the HUD
                log.exception("ws token mint failed")
                self.send_json(500, {"error": "token mint failed"})
                return
            body = {"token": token}
        else:
            self.send_json(404, {"error": "no such endpoint"})
            return
        self.send_json(200, body)

    # -- response helpers ----------------------------------------------------------
    def send_json(self, code: int, obj: dict) -> None:
        payload = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()   # injects CORS
        self.wfile.write(payload)

    def end_headers(self) -> None:  # type: ignore[override]
        """Attach CORS headers to *every* response, including the
        stdlib static-file ones."""
        self.send_header("Cache-Control", "no-store")
        if self._cors_origin:
            self.send_header("Access-Control-Allow-Origin",
                            self._cors_origin)
            self.send_header("Access-Control-Expose-Headers",
                             "Content-Type")
        super().end_headers()

    # -- logging ---------------------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug("hud: " + fmt, *args)

    def version_string(self) -> str:
        return "cairo/1.0"


class HUDServer:
    """Loopback static + API server for the HUD assets.

    Usage::

        hud = HUDServer()            # defaults from get_config()
        hud.attach_ws_server(ws)     # enables /api/ws-token
        hud.start()
    """

    def __init__(self, config: Optional[Config] = None,
                 web_root: Optional[str] = None):
        self.config = config or get_config()
        self._web_root = str(web_root or _DEFAULT_WEB_ROOT)
        self._ws_server: Optional[Any] = None
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def attach_ws_server(self, ws_server: Any) -> None:
        """Wire the /api/ws-token endpoint to a live WSServer. May be
        called before or after :meth:`start`."""
        self._ws_server = ws_server

    def start(self) -> None:
        if self._httpd is not None:
            return
        # Configure the handler class before serving.
        _HUDHandler._web_root = self._web_root
        _HUDHandler._cors_origin = self.config.cors_allowed_origin
        _HUDHandler._hud_server = self

        self._httpd = ThreadingHTTPServer(
            (self.config.host, self.config.http_port), _HUDHandler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="cairo-hud", daemon=True)
        self._thread.start()
        log.info("HUD server on http://%s:%d (web root: %s)",
                 self.config.host, self.config.http_port, self._web_root)

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None


__all__ = ["HUDServer"]