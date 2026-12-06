"""Smoke test for the loopback HUD static/API server."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
import urllib.error
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
os.environ["CAIRO_HOST"] = "127.0.0.1"
os.environ["CAIRO_HTTP_PORT"] = "18091"
os.environ["CAIRO_WS_PORT"] = "18766"
sys.path.insert(0, str(_ROOT))

from cairo.core.config import Config  # noqa: E402
from cairo.server.hud import HUDServer  # noqa: E402
from cairo.server.websocket import WSServer  # noqa: E402

PASS: list = []
FAIL: list = []


def check(name: str, cond: bool) -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}")


def get(port: int, path: str):
    """Return (status_code, body_bytes, headers)."""
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def main() -> int:
    print("Cairo HUD server smoke test")
    tmp = Path(tempfile.mkdtemp(prefix="cairo_hud_"))
    (tmp / "index.html").write_text("<html>cairo</html>", encoding="utf-8")
    (tmp / "secret.txt").write_text("sensitive", encoding="utf-8")

    cfg = Config.load(overrides={"host": "127.0.0.1", "http_port": 18091,
                                 "ws_port": 18766,
                                 "cors_allowed_origin": "http://127.0.0.1:18091"},
                      use_config_module=False)
    hud = HUDServer(cfg, web_root=str(tmp))
    hud.start()

    # 1. health
    code, body, hdrs = get(18091, "/api/health")
    check("GET /api/health -> 200 {status:ok}",
          code == 200 and json.loads(body)["status"] == "ok")
    check("CORS origin echoed on responses",
          hdrs.get("Access-Control-Allow-Origin") == cfg.cors_allowed_origin)

    # 2. config endpoint exposes the WS port for HUD bootstrap
    code, body, _ = get(18091, "/api/config")
    cfgj = json.loads(body)
    check("GET /api/config -> 200 + ws_port",
          code == 200 and cfgj.get("ws_port") == 18766
          and "groq_api_key" not in body.decode("utf-8", "replace"))

    # 3. ws-token with no WS server attached -> 503
    code, body, _ = get(18091, "/api/ws-token")
    check("GET /api/ws-token (no ws) -> 503", code == 503)

    # 3. attach a WS server -> token mint works
    ws = WSServer(cfg)
    hud.attach_ws_server(ws)
    code, body, _ = get(18091, "/api/ws-token")
    tok = json.loads(body).get("token")
    check("GET /api/ws-token (ws attached) -> 200 + token",
          code == 200 and isinstance(tok, str) and len(tok) == 32)

    # 4. static file
    code, body, _ = get(18091, "/index.html")
    check("GET /index.html -> 200 with content",
          code == 200 and b"cairo" in body)

    # 5. path traversal must be refused
    for evil in ("/../secret.txt", "/..%2f..%2fsecret.txt",
                 "/..\\..\\secret.txt", "/%2e%2e/%2e%2e/secret.txt"):
        code, body, _ = get(18091, evil)
        check(f"traversal {evil!r} refused (not 200)", code in (403, 404))

    # 6. unknown api endpoint -> 404
    code, _, _ = get(18091, "/api/nope")
    check("GET /api/nope -> 404", code == 404)

    hud.stop()
    ws.stop()
    print(f"\n  {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("  FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())