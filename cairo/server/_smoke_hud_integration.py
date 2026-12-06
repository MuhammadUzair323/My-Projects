"""Integration test: serve the real cairo/web assets and drive the full
browser flow the HUD performs -- /api/config -> /api/ws-token -> WS upgrade
with the minted token and a matching Origin header.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import urllib.request
import urllib.error
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
WEB = _HERE.parent / "web"
os.environ["CAIRO_HOST"] = "127.0.0.1"
os.environ["CAIRO_HTTP_PORT"] = "18092"
os.environ["CAIRO_WS_PORT"] = "18767"
sys.path.insert(0, str(_ROOT))

from cairo.core.config import Config  # noqa: E402
from cairo.server.hud import HUDServer  # noqa: E402
from cairo.server.websocket import WSServer  # noqa: E402

HTTP = 18092
WS = 18767
PASS: list = []
FAIL: list = []


def check(name: str, cond: bool) -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}")


def get(port: int, path: str):
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def ws_upgrade(token: str, origin: str):
    """Perform the RFC 6455 client handshake over a raw socket; return the
    HTTP status line of the response (101 on success)."""
    import base64
    import secrets
    sock = socket.create_connection(("127.0.0.1", WS), timeout=5)
    key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    req = (
        f"GET /?token={token} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{WS}\r\n"
        f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Origin: {origin}\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(req.encode("latin-1"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(1024)
        if not chunk:
            break
        buf += chunk
    status = buf.split(b"\r\n", 1)[0].decode("latin-1", "replace")
    sock.close()
    return status


def main() -> int:
    print("Cairo HUD integration test (real web root)")
    cfg = Config.load(overrides={"host": "127.0.0.1", "http_port": HTTP,
                                 "ws_port": WS,
                                 "cors_allowed_origin": f"http://127.0.0.1:{HTTP}"},
                      use_config_module=False)

    ws = WSServer(cfg)
    ws.start()
    hud = HUDServer(cfg, web_root=str(WEB))
    hud.attach_ws_server(ws)
    hud.start()

    try:
        # 1. real assets serve with the right content types
        for path, needle in [
            ("/index.html", b"cairo"),
            ("/js/main.js", b"WsClient"),
            ("/js/core/ws.js", b"WebSocket"),
            ("/css/base.css", b"--bg"),
        ]:
            code, body, hdrs = get(HTTP, path)
            check(f"GET {path} -> 200 + body",
                  code == 200 and needle in body)

        # 2. config endpoint reports the real WS port
        code, body, _ = get(HTTP, "/api/config")
        check("/api/config -> ws_port matches",
              code == 200 and json.loads(body)["ws_port"] == WS)

        # 3. full browser flow: token -> WS upgrade with matching Origin
        code, body, _ = get(HTTP, "/api/ws-token")
        tok = json.loads(body)["token"]
        status = ws_upgrade(tok, f"http://127.0.0.1:{HTTP}")
        check("WS upgrade (valid token + matching origin) -> 101",
              "101" in status)

        # 4. wrong Origin must be refused even with a fresh token
        code, body, _ = get(HTTP, "/api/ws-token")
        tok2 = json.loads(body)["token"]
        status = ws_upgrade(tok2, "http://evil.example")
        check("WS upgrade (wrong origin) -> 403", "403" in status)

    finally:
        hud.stop()
        ws.stop()

    print(f"\n  {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("  FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())