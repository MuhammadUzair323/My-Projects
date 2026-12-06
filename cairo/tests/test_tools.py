"""Focused tests for sandboxed file inspection and text utilities."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cairo.core.config import Config
from cairo.core.orchestrator import ToolRegistry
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


if __name__ == "__main__":
    unittest.main()
