"""Local telemetry validation, export, and lifecycle tests."""
from __future__ import annotations

import csv
import io
import math
import os
import tempfile
import time
import unittest
from pathlib import Path

from cairo.core.config import Config
from cairo.core.telemetry import Aggregate, TelemetryCollector


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(cache_dir=str(Path(self.tmp.name) / "cache"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_aggregate_statistics_and_percentile_boundaries(self):
        aggregate = Aggregate("rpc.test")
        for duration in (10, 20, 30, 40):
            aggregate.record(duration)
        snapshot = aggregate.snapshot()
        self.assertEqual(snapshot["count"], 4)
        self.assertEqual(snapshot["mean_ms"], 25)
        self.assertEqual(snapshot["p50_ms"], 20)
        self.assertEqual(snapshot["p95_ms"], 40)
        with self.assertRaises(ValueError):
            aggregate.percentile(1.1)
        with self.assertRaises(ValueError):
            aggregate.record(math.inf)

    def test_collector_rejects_unsafe_names_and_invalid_durations(self):
        collector = TelemetryCollector(self.config, persist_interval_s=3600)
        for name in ("", "../escape", "bad name", "x" * 129):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    collector.record(name, 1)
        for duration in (-1, float("nan"), True):
            with self.subTest(duration=duration):
                with self.assertRaises(ValueError):
                    collector.record("rpc.test", duration)
        self.assertEqual(collector.snapshot()["total_events"], 0)

    def test_csv_export_and_atomic_persistence_stay_in_telemetry_directory(self):
        collector = TelemetryCollector(self.config, persist_interval_s=3600)
        collector.record("rpc.chat.send", 12.5)
        collector.record("rpc.chat.send", 27.5)
        rows = list(csv.DictReader(io.StringIO(collector.export_csv())))
        self.assertEqual(rows[0]["name"], "rpc.chat.send")
        self.assertEqual(rows[0]["count"], "2")

        paths = [Path(path) for path in collector.persist()]
        telemetry_dir = Path(self.config.cache_dir) / "telemetry"
        self.assertTrue(paths)
        self.assertTrue(all(path.parent == telemetry_dir for path in paths))
        self.assertTrue(all(path.is_file() for path in paths))
        self.assertEqual(list(telemetry_dir.glob(".telemetry-*")), [])

    def test_persist_prunes_only_expired_telemetry_exports(self):
        config = Config(
            cache_dir=str(Path(self.tmp.name) / "retained"),
            metrics_retention_hours=1,
        )
        collector = TelemetryCollector(config, persist_interval_s=3600)
        directory = Path(config.cache_dir) / "telemetry"
        directory.mkdir(parents=True)
        expired = directory / "telemetry-20200101-000000.json"
        expired.write_text("{}", encoding="utf-8")
        unrelated = directory / "notes.txt"
        unrelated.write_text("keep", encoding="utf-8")
        old_time = time.time() - 7200
        os.utime(expired, (old_time, old_time))
        os.utime(unrelated, (old_time, old_time))

        collector.record("rpc.test", 1.0)
        collector.persist()

        self.assertFalse(expired.exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(any(directory.glob("telemetry-*.json")))

    def test_stop_flushes_and_joins_periodic_writer(self):
        collector = TelemetryCollector(self.config, persist_interval_s=3600)
        collector.record("rpc.test", 1)
        collector.start()
        thread = collector._thread
        collector.stop()
        self.assertIsNotNone(thread)
        self.assertFalse(thread.is_alive())
        self.assertTrue((Path(self.config.cache_dir) / "telemetry").is_dir())


if __name__ == "__main__":
    unittest.main()
