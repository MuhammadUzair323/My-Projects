"""Contract and loopback integration tests for the Cairo HUD server."""
from __future__ import annotations

import base64
import json
import os
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path

from cairo.core.audit import AuditLogger
from cairo.core.config import Config
from cairo.core.event_bus import EventBus
from cairo.core.rules import AutomationEngine
from cairo.server.dispatcher import RPCDispatcher
from cairo.tools.adb import MockFleet


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _masked_frame(payload: bytes) -> bytes:
    import os
    mask = os.urandom(4)
    length = len(payload)
    if length < 126:
        header = bytes((0x81, 0x80 | length))
    elif length <= 65535:
        header = bytes((0x81, 0x80 | 126)) + length.to_bytes(2, "big")
    else:
        header = bytes((0x81, 0x80 | 127)) + length.to_bytes(8, "big")
    return header + mask + bytes(value ^ mask[i % 4] for i, value in enumerate(payload))


def _read_ws_frame(sock: socket.socket) -> dict:
    first, second = sock.recv(2)
    length = second & 0x7F
    if length == 126:
        length = int.from_bytes(sock.recv(2), "big")
    elif length == 127:
        length = int.from_bytes(sock.recv(8), "big")
    data = bytearray()
    while len(data) < length:
        part = sock.recv(length - len(data))
        if not part:
            raise ConnectionError("WebSocket closed before response")
        data.extend(part)
    if first & 0x0F != 1:
        raise AssertionError("expected a text frame")
    return json.loads(data.decode("utf-8"))


class DispatcherContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = Config(
            data_dir=str(root / "data"),
            db_path=str(root / "data" / "cairo.db"),
            rag_db_path=str(root / "data" / "rag.db"),
            cache_dir=str(root / "cache"),
            workspace_sandbox=str(root),
            groq_api_key="must-not-leak",
        )
        self.audit = AuditLogger()
        self.rules = AutomationEngine(bus=EventBus())
        self.dispatcher = RPCDispatcher(
            self.config, audit=self.audit, rules_engine=self.rules, fleet=MockFleet())

    def tearDown(self):
        self.rules.shutdown()
        self.dispatcher.close()
        self.tmp.cleanup()

    def call(self, endpoint, payload=None):
        response = self.dispatcher.dispatch(endpoint, payload or {})
        self.assertTrue(response["ok"], response["error"])
        return response["result"]

    def test_chat_hud_endpoints_match_rpc_contract(self):
        hello = self.call("hud.hello")
        self.assertIn("tasks.list", hello["endpoints"])
        task = self.call("tasks.create", {"title": "Check HUD", "priority": 3})
        self.assertEqual(self.call("tasks.get", {"id": task["id"]})["title"], "Check HUD")
        self.call("tasks.update", {"id": task["id"], "status": "doing"})
        self.assertEqual(self.call("tasks.list", {"status": "doing"})[0]["id"], task["id"])
        self.assertTrue(self.call("tasks.delete", {"id": task["id"]})["removed"])

    def test_routine_note_settings_and_diagnostics_contracts(self):
        routine = self.call("routines.create", {"title": "Walk", "frequency": "daily"})
        self.assertEqual(self.call("routines.get", {"id": routine["id"]})["title"], "Walk")
        self.call("routines.update", {"id": routine["id"], "active": False})
        self.assertFalse(self.call("routines.get", {"id": routine["id"]})["active"])
        self.assertTrue(self.call("routines.delete", {"id": routine["id"]})["removed"])

        note_id = self.call("notes.create", {"title": "Local", "content": "private note"})
        self.assertEqual(self.call("notes.get", {"id": note_id})["content"], "private note")
        self.assertEqual(len(self.call("notes.list")), 1)

        safe = self.call("settings.get")
        self.assertNotIn("must-not-leak", json.dumps(safe))
        self.assertEqual(safe["ws_port"], self.config.ws_port)
        self.assertIn("checks", self.call("diagnostics.run"))

    def test_unknown_method_is_an_explicit_contract_error(self):
        response = self.dispatcher.dispatch("unknown.action")
        self.assertFalse(response["ok"])
        self.assertIn("tasks.list", response["known"])

    def test_workspace_index_search_and_refresh_contract(self):
        file_path = Path(self.tmp.name) / "workspace-note.md"
        file_path.write_text("Cairo keeps workspace content local.", encoding="utf-8")
        status = self.call("workspace.refresh")
        self.assertEqual(status["stats"]["total_files"], 1)
        result = self.call("workspace.search", {"query": "workspace", "mode": "both"})
        self.assertEqual(result["mode"], "both")
        self.assertEqual(result["content"][0]["rel_path"], file_path.name)
        self.assertEqual(result["files"][0]["rel_path"], file_path.name)
        invalid = self.dispatcher.dispatch("workspace.search", {
            "query": "workspace", "mode": "remote",
        })
        self.assertFalse(invalid["ok"])


class HUDIntegrationTests(unittest.TestCase):
    def test_http_token_and_authenticated_websocket_rpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_port, ws_port = _free_port(), _free_port()
            while ws_port == http_port:
                ws_port = _free_port()
            origin = f"http://127.0.0.1:{http_port}"
            root = Path(tmp)
            config = Config(
                host="127.0.0.1",
                http_port=http_port,
                ws_port=ws_port,
                cors_allowed_origin=origin,
                data_dir=str(root / "data"),
                db_path=str(root / "data" / "cairo.db"),
                rag_db_path=str(root / "data" / "rag.db"),
                cache_dir=str(root / "cache"),
                workspace_sandbox=tmp,
            )
            from cairo.main import create_application
            app = create_application(config)
            app.start()
            client = None
            try:
                with urllib.request.urlopen(f"{origin}/api/health", timeout=3) as response:
                    self.assertEqual(json.loads(response.read())["status"], "ok")
                    self.assertEqual(response.headers.get("Cache-Control"), "no-store")
                with urllib.request.urlopen(f"{origin}/api/ws-token", timeout=3) as response:
                    token = json.loads(response.read())["token"]
                client = socket.create_connection(("127.0.0.1", ws_port), timeout=3)
                key = base64.b64encode(os.urandom(16)).decode("ascii")
                request = (
                    f"GET /?token={token} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{ws_port}\r\n"
                    "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Origin: {origin}\r\n"
                    f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
                )
                client.sendall(request.encode("ascii"))
                handshake = bytearray()
                while b"\r\n\r\n" not in handshake:
                    handshake.extend(client.recv(1024))
                self.assertIn(b"101 Switching Protocols", handshake)
                client.sendall(_masked_frame(json.dumps({
                    "type": "hud.hello", "payload": {}, "req_id": "integration-1",
                }).encode("utf-8")))
                frame = _read_ws_frame(client)
                self.assertEqual(frame["type"], "rpc.response")
                self.assertEqual(frame["req_id"], "integration-1")
                self.assertTrue(frame["payload"]["ok"])
                self.assertIn("tasks.list", frame["payload"]["result"]["endpoints"])
            finally:
                if client is not None:
                    client.close()
                app.stop()


if __name__ == "__main__":
    unittest.main()
