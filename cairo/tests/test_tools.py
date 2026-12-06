"""Focused tests for sandboxed file inspection and text utilities."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request

from cairo.core.config import Config
from cairo.core.orchestrator import ToolRegistry
from cairo.tools import adb, web
from cairo.tools import text_tools
from cairo.tools.inspector import (
    tool_file_diff,
    tool_file_hash,
    tool_file_preview,
    tool_file_tail,
)


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.config = Config(workspace_sandbox=str(self.workspace))

    def tearDown(self):
        self.tmp.cleanup()

    def test_inspector_reads_within_root_and_rejects_escape(self):
        file_path = self.workspace / "sample.txt"
        file_path.write_text("one\ntwo\nthree\n", encoding="utf-8")
        preview = tool_file_preview("sample.txt", lines=2, config=self.config)
        self.assertEqual(preview["preview"], "one\ntwo")
        self.assertEqual(tool_file_tail("sample.txt", lines=1, config=self.config)["tail"], "three")
        self.assertEqual(tool_file_hash("sample.txt", config=self.config)["hash"],
                         tool_file_hash(str(file_path), config=self.config)["hash"])

        outside = self.root / "outside.txt"
        outside.write_text("not permitted", encoding="utf-8")
        with self.assertRaises(ValueError):
            tool_file_preview(str(outside), config=self.config)
        with self.assertRaises(ValueError):
            tool_file_preview("../outside.txt", config=self.config)

    def test_file_diff_reports_changes(self):
        (self.workspace / "left.txt").write_text("same\nold\n", encoding="utf-8")
        (self.workspace / "right.txt").write_text("same\nnew\n", encoding="utf-8")
        result = tool_file_diff("left.txt", "right.txt", config=self.config)
        self.assertTrue(result["ok"])
        self.assertIn("-old", result["diff"])
        self.assertIn("+new", result["diff"])

    def test_text_tools_handle_json_csv_and_invalid_patterns(self):
        extracted = text_tools.tool_json_path(
            json.dumps({"items": [{"name": "Cairo"}]}), "$.items[0].name")
        self.assertEqual(extracted["value"], "Cairo")
        diff = text_tools.tool_json_diff('{"a":1}', '{"a":2,"b":3}')
        self.assertEqual(set(diff["changed"]), {"a"})
        self.assertEqual(set(diff["added"]), {"b"})

        csv_result = text_tools.tool_csv_transform(
            "team,hours\nA,2\nA,3\nB,5\n",
            [{"type": "aggregate", "group": "team", "sum": "hours"}],
        )
        self.assertEqual(csv_result["rows"], 2)
        self.assertIn("A,5.0", csv_result["csv"])
        self.assertFalse(text_tools.tool_regex_explore("[", "test")["ok"])

    def test_registry_registration_preserves_local_only_tools(self):
        registry = ToolRegistry()
        text_tools.register(registry)
        self.assertIn("json_path", registry.names())
        self.assertNotIn("json_path", [tool["name"] for tool in registry.schemas(cloud_turn=True)])
        self.assertIn("json_path", [tool["name"] for tool in registry.schemas()])


class WebFetchSafetyTests(unittest.TestCase):
    def test_url_validation_uses_scheme_port_and_rejects_credentials(self):
        with patch("cairo.tools.web._resolve", return_value=["8.8.8.8"]) as resolve:
            self.assertTrue(web._is_public_url("https://public.example/path"))
            resolve.assert_called_once_with("public.example", 443)
        self.assertFalse(web._is_public_url("file:///etc/passwd"))
        self.assertFalse(web._is_public_url("https://user:pass@example.com/"))

    def test_private_redirect_is_rejected_without_opening_it(self):
        handler = web._PublicRedirectHandler()
        request = Request("https://public.example/start")
        with patch("cairo.tools.web._is_public_url", return_value=False):
            with self.assertRaises(URLError):
                handler.redirect_request(
                    request, None, 302, "Found", {}, "http://127.0.0.1/admin")

    def test_private_initial_url_and_invalid_byte_limit_fail_closed(self):
        with patch("cairo.tools.web._is_public_host", return_value=False):
            with patch("cairo.tools.web._open_public_url") as open_url:
                self.assertIn("error", web.fetch("http://127.0.0.1/"))
                open_url.assert_not_called()
        with patch("cairo.tools.web._is_public_host", return_value=True):
            self.assertIn("error", web.fetch("https://example.com/", max_bytes=0))
            self.assertIn(
                "error", web.fetch("https://example.com/", max_bytes=web.MAX_BYTES + 1))


class AdbSmsSafetyTests(unittest.TestCase):
    def test_sms_requires_confirmation_and_explicit_feature_flag(self):
        enabled = Config(adb_allow_sms=True)
        with patch("cairo.tools.adb._run_adb") as run_adb:
            self.assertIn("error", adb.send_sms(
                "device-1", "+1 555 123 4567", "hello", enabled))
            run_adb.assert_not_called()
            self.assertIn("error", adb.send_sms(
                "device-1", "+1 555 123 4567", "hello",
                Config(adb_allow_sms=False), confirmed=True))
            run_adb.assert_not_called()

    def test_sms_validates_fields_and_quotes_remote_shell_arguments(self):
        config = Config(adb_allow_sms=True, android_devices=["device-1"])
        with patch("cairo.tools.adb._run_adb", return_value={"ok": True}) as run_adb:
            invalid = adb.send_sms(
                "device-1", "555; reboot", "hello", config, confirmed=True)
            self.assertIn("error", invalid)
            self.assertIn("error", adb.send_sms(
                "--help", "+15551234567", "hello", config, confirmed=True))
            self.assertIn("error", adb.send_sms(
                "device-1", 5551234567, "hello", config, confirmed=True))
            self.assertIn("error", adb.send_sms(
                "device-1", "+15551234567", "bad\x00body", config, confirmed=True))
            run_adb.assert_not_called()

            result = adb.send_sms(
                "device-1", "+1 555 123 4567", "it's safe", config,
                confirmed=True)
            self.assertEqual(result["sms"]["to"], "+1 555 123 4567")
            command = run_adb.call_args.args[1]
            self.assertEqual(command[:3], ["-s", "device-1", "shell"])
            self.assertIn("'it'\"'\"'s safe'", command[3])

    def test_sms_is_not_registered_as_an_llm_tool(self):
        registry = ToolRegistry()
        adb.register(registry, Config(adb_allow_sms=True))
        self.assertNotIn("adb.sms", registry.names())


if __name__ == "__main__":
    unittest.main()
