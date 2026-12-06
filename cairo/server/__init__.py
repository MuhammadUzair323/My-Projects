"""Cairo server layer.

Local-first, stdlib-only network surface:

* :mod:`cairo.server.websocket` — RFC 6455 WebSocket server that the
  HUD talks to (token-minted upgrades, heartbeat, rate limiting).
* :mod:`cairo.server.hud` — loopback-only static-file + JSON API
  server for the Phase 3 HUD assets (path-traversal guarded).
* :mod:`cairo.server.dispatcher` — the RPC layer: maps HUD WebSocket
  frames to local services (tasks, routines, notes, rules, metrics,
  settings, adb, chat) and replies with ``req_id``-correlated frames.
"""
from .dispatcher import (
    RPCDispatcher,
    TaskBoard,
    TaskItem,
    build_dispatcher,
    make_ws_server,
)
from .hud import HUDServer
from .websocket import (
    HandshakeError,
    RateLimiter,
    WSConnection,
    WSServer,
    accept_key,
    decode_frame,
    encode_frame,
    read_http_request,
)

__all__ = [
    "HUDServer",
    "RPCDispatcher",
    "TaskBoard",
    "TaskItem",
    "build_dispatcher",
    "make_ws_server",
    "HandshakeError",
    "RateLimiter",
    "WSConnection",
    "WSServer",
    "accept_key",
    "decode_frame",
    "encode_frame",
    "read_http_request",
]
