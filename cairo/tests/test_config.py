"""Tests for configuration and environment loading."""

import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cairo.core.config import Config, ConfigError, load_env_file, parse_env_file


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = Config.defaults()
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertEqual(cfg.http_port, 8080)
        self.assertEqual(cfg.ws_port, 8765)
        self.assertEqual(cfg.groq_api_key, "")

    def test_validation_loopback(self):
        cfg = Config(host="127.0.0.1", http_port=8080, ws_port=8765)
        cfg.validate()  # should not raise

    def test_validation_rejects_non_loopback(self):
        cfg = Config(host="192.168.1.1", http_port=8080, ws_port=8765)
        with self.assertRaises(Exception):
            cfg.validate()

    def test_validation_rejects_wildcard_bind(self):
        cfg = Config(host="0.0.0.0")
        with self.assertRaises(Exception):
            cfg.validate()

    def test_validation_rejects_invalid_runtime_limits_and_remote_cors(self):
        with self.assertRaises(ConfigError):
            Config(ws_max_message_bytes=100).validate()
        with self.assertRaises(ConfigError):
            Config(cors_allowed_origin="https://example.com").validate()

    def test_invalid_boolean_environment_value_is_not_silently_false(self):
        with self.assertRaises(ConfigError):
            Config.load(
                env={"CAIRO_PREFER_LOCAL_FOR_PUBLIC": "sometimes"},
                use_config_module=False)

    def test_environment_values_override_legacy_config_module(self):
        module = SimpleNamespace(LOCAL_MODEL="module-model")
        with patch.dict(sys.modules, {"config": module}):
            cfg = Config.load(
                env={"CAIRO_LOCAL_MODEL": "env-model"},
                use_config_module=True)
        self.assertEqual(cfg.local_model, "env-model")

    def test_port_conflict(self):
        cfg = Config(http_port=8080, ws_port=8080)
        with self.assertRaises(Exception):
            cfg.validate()

    def test_env_override(self):
        with patch.dict(os.environ, {"CAIRO_HTTP_PORT": "9090", "CAIRO_WS_PORT": "9091"}):
            cfg = Config.load()
            self.assertEqual(cfg.http_port, 9090)
            self.assertEqual(cfg.ws_port, 9091)
            self.assertEqual(cfg.cors_allowed_origin, "http://127.0.0.1:9090")

    def test_env_override_parses_boolean_and_lists(self):
        cfg = Config.load(env={
            "CAIRO_PREFER_LOCAL_FOR_PUBLIC": "false",
            "CAIRO_USER_NAMES": "Alice,Bob",
            "CAIRO_PET_NAMES": "Milo",
        }, use_config_module=False)
        self.assertFalse(cfg.prefer_local_for_public)
        self.assertEqual(cfg.user_display_names, ["Alice", "Bob"])
        self.assertEqual(cfg.pet_names, ["Milo"])

    def test_env_override_keeps_loopback_origin_in_sync(self):
        cfg = Config.load(env={
            "CAIRO_HOST": "localhost",
            "CAIRO_HTTP_PORT": "9090",
            "CAIRO_WS_PORT": "9091",
            "CAIRO_CORS_ALLOWED_ORIGIN": "http://127.0.0.1:8080",
        }, use_config_module=False)
        self.assertEqual(cfg.cors_allowed_origin, "http://localhost:9090")

    def test_env_file_parsing(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".env", delete=False) as f:
            f.write("CAIRO_HOST=127.0.0.1\n")
            f.write("CAIRO_HTTP_PORT=9999\n")
            f.write("# comment\n")
            f.write('GROQ_API_KEY="test-key"\n')
            f.write("ANDROID_DEVICES=emu1,emu2\n")
            f.write("WORKSPACE_DIRS=/a,/b\n")
            path = f.name
        try:
            cfg = Config.load(env={"CAIRO_HOST": "127.0.0.1"}, use_config_module=False)
            # The file won't be loaded because we pass env explicitly; test parse_env_file directly
            parsed = parse_env_file(path)
            self.assertEqual(parsed["CAIRO_HTTP_PORT"], "9999")
            self.assertEqual(parsed["GROQ_API_KEY"], "test-key")
            self.assertEqual(parsed["ANDROID_DEVICES"], "emu1,emu2")
            self.assertEqual(parsed["WORKSPACE_DIRS"], "/a,/b")
        finally:
            os.unlink(path)

    def test_copy_safe_blanks_secrets(self):
        cfg = Config(groq_api_key="secret123")
        safe = cfg.copy_safe()
        self.assertEqual(safe.groq_api_key, "***")

    def test_to_dict(self):
        cfg = Config()
        d = cfg.to_dict()
        self.assertIn("host", d)
        self.assertIn("groq_api_key", d)

    def test_ensure_dirs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            cfg = Config(data_dir=d + "/data", cache_dir=d + "/cache")
            cfg.ensure_dirs()
            self.assertTrue(os.path.exists(d + "/data"))
            self.assertTrue(os.path.exists(d + "/cache"))

    def test_source_fingerprint(self):
        cfg = Config()
        fp = cfg.source_fingerprint()
        self.assertIsInstance(fp, dict)


if __name__ == "__main__":
    unittest.main()