"""Persistence and health-probe regression tests."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cairo.core.audit import AuditLedger, AuditLogger, AuditSeverity
from cairo.core.config import Config
from cairo.core.diagnostics import (
    _db_integrity,
    probe_data_writable,
    probe_loopback_only,
    probe_secrets_scan,
)


class AuditPersistenceTests(unittest.TestCase):
    def test_hash_chain_survives_retention_and_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "audit.db")
            ledger = AuditLedger(path, max_events=3)
            for index in range(5):
                ledger.record(
                    (AuditSeverity.WARNING if index == 3 else AuditSeverity.INFO),
                    "tests", "tester",
                    f"event-{index}", {"index": index})
            self.assertEqual([event.seq for event in ledger.query(limit=10)],
                             [5, 4, 3])
            self.assertTrue(ledger.verify_chain()["intact"])
            ledger.close()

            reopened = AuditLedger(path, max_events=3)
            self.assertEqual(reopened.last().seq, 5)
            self.assertEqual(len(reopened), 3)
            self.assertEqual(
                next(event for event in reopened.query(limit=10)
                     if event.seq == 4).severity,
                AuditSeverity.WARNING,
            )
            self.assertTrue(reopened.verify_chain()["intact"])
            reopened.close()

    def test_database_payload_tampering_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "audit.db")
            ledger = AuditLedger(path)
            ledger.record(AuditSeverity.WARNING, "tests", "tester", "original")
            ledger.close()

            conn = sqlite3.connect(path)
            try:
                row = conn.execute(
                    "SELECT seq, payload FROM cairo_audit_events").fetchone()
                payload = json.loads(row[1])
                payload["action"] = "modified"
                conn.execute(
                    "UPDATE cairo_audit_events SET payload=? WHERE seq=?",
                    (json.dumps(payload), row[0]))
                conn.commit()
            finally:
                conn.close()

            reopened = AuditLedger(path)
            self.assertFalse(reopened.verify_chain()["intact"])
            reopened.close()

    def test_bounded_in_memory_logger_keeps_a_verifiable_anchor(self):
        logger = AuditLogger(max_events=2)
        for index in range(4):
            logger.record(AuditSeverity.INFO, "tests", "tester", str(index))
        self.assertEqual(len(logger), 2)
        self.assertTrue(logger.verify_chain()["intact"])
        self.assertEqual([event.seq for event in logger.get(2)], [4, 3])


class DiagnosticsProbeTests(unittest.TestCase):
    def test_database_integrity_checks_the_reported_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            valid = Path(tmp) / "valid.db"
            conn = sqlite3.connect(valid)
            try:
                conn.execute("CREATE TABLE sample (value TEXT)")
                conn.commit()
            finally:
                conn.close()
            invalid = Path(tmp) / "invalid.db"
            invalid.write_bytes(b"not a sqlite database")
            self.assertTrue(_db_integrity(str(valid)))
            self.assertFalse(_db_integrity(str(invalid)))

    def test_loopback_and_secret_probes_reflect_safe_config(self):
        cfg = Config(host="127.0.0.1", groq_api_key="not-printed")
        self.assertTrue(probe_loopback_only(cfg).ok)
        self.assertTrue(probe_secrets_scan(cfg).ok)
        self.assertNotIn("not-printed", probe_secrets_scan(cfg).detail)
        self.assertFalse(probe_loopback_only(Config(host="0.0.0.0")).ok)

    def test_writability_probe_preserves_existing_marker_named_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "data"
            directory.mkdir()
            marker = directory / ".write_test"
            marker.write_text("keep", encoding="utf-8")
            result = probe_data_writable(Config(data_dir=str(directory)))
            self.assertTrue(result.ok)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            self.assertEqual(list(directory.glob(".cairo-write-test-*")), [])


if __name__ == "__main__":
    unittest.main()
