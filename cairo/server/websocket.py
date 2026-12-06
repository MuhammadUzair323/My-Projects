"""Custom RFC 6455 WebSocket server (stdlib socket layer, no deps).

Implements the handshake, frame parsing/serialization, ping/pong
heartbeat, per-connection rate limiting, and the JSON frame schema
the HUD speaks:

    {"type": "<str>", "payload": {...}, "id": "<uuid>", "req_id": "<uuid>"}

Security model (local-first):
  * the listener binds to 127.0.0.1 only (validated by Config),
  * the upgrade request must carry our per-session token,
  * the ``Origin`` header (browsers include it on WS upgrades) must
    match the configured CORS origin,
  * text frames are capped at ``ws_max_message_bytes`` and rate
    limited per connection.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import struct
import threading
import time
import urllib.parse
from typing import Any, Callable, Dict, Optional, Set

from ..core.config import Config, get_config

log = logging.getLogger("cairo.server.ws")

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_OP_CONT, _OP_TEXT, _OP_BINARY, _OP_CLOSE = 0, 1, 2, 8
_OP_PING, _OP_PONG = 9, 10


def accept_key(sec_websocket_key: str) -> str:
    """Compute the Sec-WebSocket-Accept response value."""
    digest = hashlib.sha1(
        (sec_websocket_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


class RateLimiter:
    """Simple per-connection token bucket."""

    def __init__(self, per_minute: int):
        self.capacity = max(1, int(per_minute))
        self._tokens = float(self.capacity)
        self._refill_per_s = self.capacity / 60.0
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._tokens = min(
                self.capacity, self._tokens + (now - self._last) * self._refill_per_s)
            self._last = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return True
            return False


def encode_frame(payload: bytes, opcode: int = _OP_TEXT,
                 fin: bool = True) -> bytes:
    """Server frames are unmasked (RFC 6455 5.1)."""
    # Byte 0 is a single byte: FIN bit OR opcode.
    header = bytearray([(0x80 if fin else 0x00) | opcode])
    n = len(payload)
    if n < 128:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header += struct.pack(">H", n)
    else:
        header.append(127)
        header += struct.pack(">Q", n)
    return bytes(header) + payload


def read_exact(sock: Any, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed")
        buf += chunk
    return buf


def decode_frame(sock: Any, max_bytes: int) -> tuple:
    """Read one client frame; returns (fin, opcode, payload, masked).

    Unmasked client frames are a protocol violation (RFC 6455 5.3);
    the caller is expected to close the connection when ``masked`` is
    False.
    """
    b0, b1 = read_exact(sock, 2)
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        length = struct.unpack(">H", read_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", read_exact(sock, 8))[0]
    if length > max_bytes:
        raise ValueError(f"frame too large: {length} > {max_bytes}")
    if masked:
        key = read_exact(sock, 4)
    payload = read_exact(sock, length) if length else b""
    if masked:
        # Unmask in place; RFC 6455 5.3.
        out = bytearray(payload)
        for i in range(len(out)):
            out[i] ^= key[i % 4]
        payload = bytes(out)
    return fin, opcode, payload, masked


class HandshakeError(Exception):
    pass


def read_http_request(sock: Any) -> Dict[str, Any]:
    """Read the first HTTP request; return parsed headers + path."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(1)
        if not chunk:
            raise ConnectionError("client closed during handshake")
        data += chunk
        if len(data) > 64 * 1024:
            raise HandshakeError("handshake too large")
    text = data.decode("latin-1")
    head, _, _ = text.partition("\r\n\r\n")
    lines = head.split("\r\n")
    parts = lines[0].split(" ")
    method = parts[0] if parts else ""
    path = parts[1] if len(parts) > 1 else ""
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        key, _, val = line.partition(":")
        headers[key.strip().lower()] = val.strip()
    return {"method": method, "path": path, "headers": headers,
            "raw": text}


class WSConnection:
    """One authenticated WebSocket session, with rate limiting and a
    JSON frame schema. Inbound frames dispatch to ``on_message``; the
    server pushes via ``send``."""

    def __init__(self, sock: Any, peer: str, config: Config,
                 session_id: str,
                 on_message: Optional[
                     Callable[["WSConnection", Dict[str, Any]], None]] = None):
        self.sock = sock
        self.peer = peer
        self.config = config
        self.session_id = session_id
        self.on_message = on_message
        self.limiter = RateLimiter(config.rate_limit_per_minute)
        self.max_frame = config.ws_max_message_bytes
        self._send_lock = threading.Lock()
        self.alive = True
        self._last_pong = time.monotonic()
        self._closed = False

    # -- outgoing -------------------------------------------------------------
    def send(self, obj: Dict[str, Any], raw: Optional[bytes] = None) -> None:
        """Send one JSON frame (or a pre-encoded payload)."""
        if self._closed:
            return
        payload = raw if raw is not None else \
            json.dumps(obj, separators=(",", ":")).encode("utf-8")
        frame = encode_frame(payload, _OP_TEXT)
        with self._send_lock:
            try:
                self.sock.sendall(frame)
            except OSError as exc:
                log.debug("ws send failed (%s): %s", self.session_id, exc)
                self.alive = False

    def send_event(self, kind: str, payload: Optional[Dict[str, Any]] = None,
                   req_id: str = "") -> None:
        obj: Dict[str, Any] = {"type": kind, "payload": payload or {}}
        if req_id:
            obj["req_id"] = req_id
        self.send(obj)

    def send_pong(self, payload: bytes) -> None:
        with self._send_lock:
            try:
                self.sock.sendall(encode_frame(payload, _OP_PONG))
            except OSError:
                self.alive = False

    def send_control(self, opcode: int, payload: bytes = b"") -> None:
        """Send a raw control frame (PING/PONG/CLOSE) to the client."""
        with self._send_lock:
            try:
                self.sock.sendall(encode_frame(payload, opcode))
            except OSError:
                self.alive = False

    def close(self, code: int = 1000) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.sock.sendall(encode_frame(struct.pack(">H", code), _OP_CLOSE))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        self.alive = False

    # -- incoming ---------------------------------------------------------------
    def handle_frame(self, fin: bool, opcode: int, payload: bytes,
                     masked: bool) -> None:
        """Feed one decoded frame into the session state machine."""
        if not masked:
            log.warning("unmasked client frame from %s; closing", self.peer)
            self.close(1002)
            return
        if opcode == _OP_PING:
            self.send_pong(payload)
        elif opcode == _OP_PONG:
            self._last_pong = time.monotonic()
        elif opcode == _OP_CLOSE:
            self.close()
        elif opcode in (_OP_TEXT, _OP_BINARY):
            if not fin:
                # Fragmented data frames are not part of the HUD
                # protocol; refuse rather than reassemble.
                log.warning("ws %s sent fragmented data frame; closing",
                            self.session_id)
                self.close(1002)
                return
            if not self.limiter.allow():
                self.send_event("error", {"message": "rate limit exceeded"})
                return
            self._dispatch(payload, opcode == _OP_TEXT)

    def _dispatch(self, payload: bytes, is_text: bool) -> None:
        if is_text:
            try:
                obj = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_event("error", {"message": "frame is not JSON"})
                return
            if not isinstance(obj, dict) or "type" not in obj:
                self.send_event("error", {"message": "frame missing 'type'"})
                return
            if self.on_message:
                self.on_message(self, obj)
        elif self.on_message:
            self.on_message(self,
                            {"type": "binary", "payload": payload.hex()})


class WSServer:
    """Accept loop + one thread per session, on a single loopback port."""

    def __init__(self, config: Optional[Config] = None,
                 on_message: Optional[
                     Callable[[WSConnection, Dict[str, Any]], None]] = None):
        cfg = config or get_config()
        self.config = cfg
        self.on_message = on_message
        self._server_sock: Optional[Any] = None
        self._thread: Optional[threading.Thread] = None
        self._conns: Set[WSConnection] = set()
        self._conns_lock = threading.Lock()
        self._stop = threading.Event()
        self._tokens: Set[str] = set()
        self._token_expiry: Dict[str, float] = {}
        self._token_lock = threading.Lock()

    # -- session tokens -------------------------------------------------------
    def issue_token(self, ttl_s: float = 300.0) -> str:
        """Mint a one-time upgrade token. The HUD fetches it over the
        local HTTP API and presents it on the WS handshake query string."""
        import secrets
        tok = secrets.token_hex(16)
        with self._token_lock:
            self._tokens.add(tok)
            self._token_expiry[tok] = time.monotonic() + ttl_s
        return tok

    def _invalidate_token(self, tok: str) -> None:
        with self._token_lock:
            self._tokens.discard(tok)
            self._token_expiry.pop(tok, None)

    def _consume_token(self, tok: str) -> bool:
        """Atomically validate and consume a one-time upgrade token."""
        with self._token_lock:
            if not tok or tok not in self._tokens:
                return False
            exp = self._token_expiry.get(tok)
            if exp is not None and exp < time.monotonic():
                self._tokens.discard(tok)
                self._token_expiry.pop(tok, None)
                return False
            self._tokens.discard(tok)
            self._token_expiry.pop(tok, None)
            return True

    # -- handshake + session ----------------------------------------------------
    def _handle_client(self, sock: Any, peer: str) -> None:
        try:
            req = read_http_request(sock)
        except (ConnectionError, HandshakeError) as exc:
            log.debug("handshake read failed: %s", exc)
            try:
                sock.close()
            except OSError:
                pass
            return
        hdrs = req["headers"]
        origin = hdrs.get("origin", "")
        host = hdrs.get("host", "").split(":")[0]
        host_ok = host in ("127.0.0.1", "localhost")
        origin_ok = origin == self.config.cors_allowed_origin
        qs = urllib.parse.urlparse(req["path"]).query
        token = urllib.parse.parse_qs(qs).get("token", [""])[0]
        if not (origin_ok and host_ok and self._consume_token(token)):
            sock.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 9\r\n"
                         b"\r\nforbidden")
            sock.close()
            log.warning("ws upgrade rejected from %s (origin=%s host=%s)",
                        peer, origin or "-", host or "-")
            return
        key = hdrs.get("sec-websocket-key", "")
        if not key or "upgrade" not in hdrs:
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n"
                         b"\r\n")
            sock.close()
            return
        accept = accept_key(key)
        sock.sendall(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Upgrade: websocket\r\n"
            b"Connection: Upgrade\r\n"
            + b"Sec-WebSocket-Accept: " + accept.encode("ascii") + b"\r\n\r\n")
        conn = WSConnection(sock, peer, self.config,
                            session_id=token[:8],
                            on_message=self._on_frame)
        with self._conns_lock:
            self._conns.add(conn)
        self._run_session(conn)
        with self._conns_lock:
            self._conns.discard(conn)

    def _on_frame(self, conn: WSConnection, obj: Dict[str, Any]) -> None:
        if self.on_message:
            self.on_message(conn, obj)

    def _run_session(self, conn: WSConnection) -> None:
        stop_hb = threading.Event()
        hb = threading.Thread(target=self._heartbeat,
                              args=(conn, stop_hb), daemon=True,
                              name=f"ws-hb-{conn.session_id}")
        hb.start()
        try:
            while conn.alive and not stop_hb.is_set():
                fin, opcode, payload, masked = decode_frame(
                    conn.sock, conn.max_frame)
                if opcode == _OP_CLOSE:
                    conn.close()
                    break
                conn.handle_frame(fin, opcode, payload, masked)
                if not masked:
                    break
        except (ConnectionError, ValueError, OSError) as exc:
            log.debug("ws %s ended: %s", conn.session_id, exc)
        finally:
            stop_hb.set()
            conn.close()

    def _heartbeat(self, conn: WSConnection,
                   stop: threading.Event) -> None:
        """Periodically PING the client; drop the session after three
        missed PONGs so dead connections are reaped even when the
        client sends no frames at all."""
        interval = max(5.0, self.config.ws_heartbeat_interval)
        while not stop.is_set():
            stop.wait(interval)
            if stop.is_set() or not conn.alive:
                return
            if time.monotonic() - conn._last_pong > 3 * interval:
                log.warning("ws %s missed %d heartbeat(s); closing",
                            conn.session_id, 3)
                conn.close(1008)
                stop.set()
                return
            conn.send_control(_OP_PING, b"hb")

    # -- lifecycle ---------------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        import socket
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(
            socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind((self.config.host, self.config.ws_port))
        self._server_sock.listen(16)
        self._server_sock.setblocking(False)
        self._thread = threading.Thread(
            target=self._accept_loop, name="cairo-ws", daemon=True)
        self._thread.start()
        log.info("websocket server on ws://%s:%d",
                 self.config.host, self.config.ws_port)

    def _accept_loop(self) -> None:
        import time as _t
        server_sock = self._server_sock
        if server_sock is None:
            return
        while not self._stop.is_set():
            try:
                sock, peer = server_sock.accept()
            except (BlockingIOError, OSError):
                _t.sleep(0.1)
                continue
            sock.setblocking(True)
            threading.Thread(target=self._handle_client,
                             args=(sock, str(peer)), daemon=True,
                             name=f"ws-{peer}").start()

    def stop(self) -> None:
        self._stop.set()
        with self._conns_lock:
            conns = list(self._conns)
        for c in conns:
            c.close(1001)
        server_sock = self._server_sock
        if server_sock:
            try:
                server_sock.close()
            except OSError:
                pass
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._server_sock = None
        self._thread = None

    def broadcast(self, kind: str,
                  payload: Optional[Dict[str, Any]] = None) -> int:
        with self._conns_lock:
            conns = list(self._conns)
        for c in conns:
            c.send_event(kind, payload)
        return len(conns)

    def connection_count(self) -> int:
        with self._conns_lock:
            return len(self._conns)
