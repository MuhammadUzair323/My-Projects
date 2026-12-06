"""End-to-end smoke test for the Cairo WebSocket layer.

Spawns a real :class:`WSServer` on a port, then speaks the RFC 6455
protocol to it with a raw-socket client:

1. ``GET /ws?token=<minted>`` with the right Origin completes the
   handshake (``101``).
2. A client JSON text frame reaches the server handler; the server's
   reply is readable by the client.
3. A client PING elicits a PONG.
4. A replayed (consumed) token is rejected with ``403``.
5. A wrong Origin is rejected with ``403``; a missing token is too.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import threading
import time
import uuid
from pathlib import Path

# Never collide with a running Cairo instance.
_HERE = Path(__file__).resolve().parent          # .../cairo/server
_ROOT = _HERE.parent.parent                       # .../My-Projects
os.environ["CAIRO_HOST"] = "127.0.0.1"
os.environ["CAIRO_HTTP_PORT"] = "18090"
os.environ["CAIRO_WS_PORT"] = "18765"

import sys  # noqa: E402
sys.path.insert(0, str(_ROOT))

from cairo.core.config import Config  # noqa: E402
from cairo.server.websocket import RateLimiter, WSServer  # noqa: E402

PASS: list = []
FAIL: list = []


def check(name: str, cond: bool) -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}")


class _WSClient:
    """Minimal RFC 6455 client over raw stdlib sockets."""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock = socket.create_connection((host, port), timeout=5)
        self._buf = b""

    def handshake(self, path: str, origin: str = "") -> int:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
        )
        if origin:
            req += f"Origin: {origin}\r\n"
        req += "\r\n"
        self.sock.sendall(req.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(1024)
            if not chunk:
                break
            data += chunk
        first_line = data.split(b"\r\n", 1)[0].decode("latin-1")
        return int(first_line.split(" ", 2)[1])

    def send_masked(self, payload: bytes, opcode: int = 0x1) -> None:
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        n = len(payload)
        header = bytearray([0x80 | opcode])
        if n < 128:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        self.sock.sendall(bytes(header) + masked)

    def read_frame(self) -> tuple:
        b0, b1 = self._recv_exact(2)
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._recv_exact(8))[0]
        key = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(length) if length else b""
        if masked:
            payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def _recv_exact(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("client closed")
            buf += chunk
        return buf

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def main() -> int:
    print("Cairo WebSocket smoke test")
    cfg = Config.load(
        overrides={"host": "127.0.0.1", "http_port": 18090,
                   "ws_port": 18765,
                   "cors_allowed_origin": "http://127.0.0.1:18090"},
        use_config_module=False)

    seen: list = []
    ready = threading.Event()

    def on_message(conn, obj):
        seen.append(obj)
        if obj.get("type") == "echo":
            conn.send_event("echo.reply",
                            {"text": obj["payload"].get("text")},
                            req_id=obj.get("req_id", ""))
            ready.set()

    server = WSServer(cfg, on_message=on_message)
    server.start()
    time.sleep(0.3)
    print(f"  server started on ws://{cfg.host}:{cfg.ws_port}")
    origin = cfg.cors_allowed_origin

    # --- 1. happy path ------------------------------------------------------
    token = server.issue_token()
    client = _WSClient(cfg.host, cfg.ws_port)
    code = client.handshake(f"/ws?token={token}", origin=origin)
    check("handshake accepted (valid token + matching origin)", code == 101)

    ready.clear()
    req_id = str(uuid.uuid4())
    payload = json.dumps(
        {"type": "echo", "payload": {"text": "hello cairo"},
         "req_id": req_id}).encode("utf-8")
    client.send_masked(payload, opcode=0x1)
    got_reply = ready.wait(timeout=3.0)
    check("server received client JSON frame",
          any(s.get("type") == "echo" and
              s["payload"].get("text") == "hello cairo" for s in seen))
    if got_reply:
        _fin, _op, pl = client.read_frame()
        # Skip control frames (PING/PONG) until the TEXT reply arrives.
        while _op in (0x8, 0x9, 0xA):
            _fin, _op, pl = client.read_frame()
        obj = json.loads(pl.decode("utf-8"))
        check("server-pushed echo.reply with correlated req_id",
              obj.get("type") == "echo.reply" and
              obj.get("req_id") == req_id)

    # --- 2. PING -> PONG ---------------------------------------------------
    client.send_masked(b"ping", opcode=0x9)
    _fin, op, pl = client.read_frame()
    check("client PING elicits PONG echoing payload",
          op == 0xA and pl == b"ping")
    client.close()

    # --- 3. replayed token -------------------------------------------------
    client2 = _WSClient(cfg.host, cfg.ws_port)
    code2 = client2.handshake(f"/ws?token={token}", origin=origin)
    check("replayed (consumed) token rejected with 403", code2 == 403)
    client2.close()

    # --- 4. wrong origin ----------------------------------------------------
    client3 = _WSClient(cfg.host, cfg.ws_port)
    tok3 = server.issue_token()
    code3 = client3.handshake(f"/ws?token={tok3}",
                              origin="http://evil.example")
    check("wrong Origin rejected with 403", code3 == 403)
    client3.close()

    # --- 5. missing token ----------------------------------------------------
    client4 = _WSClient(cfg.host, cfg.ws_port)
    code4 = client4.handshake("/ws", origin=origin)
    check("missing token rejected with 403", code4 == 403)
    client4.close()

    # --- 6. rate limiter -----------------------------------------------------
    rl = RateLimiter(2)
    allow = [rl.allow() for _ in range(3)]
    check("RateLimiter enforces capacity", allow == [True, True, False])

    server.stop()
    print(f"\n  {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("  FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())