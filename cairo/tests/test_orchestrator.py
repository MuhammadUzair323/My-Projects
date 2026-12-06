"""Privacy and offline-queue orchestration contracts."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from cairo.core.config import Config
from cairo.core.event_bus import EventBus
from cairo.core.orchestrator import Orchestrator, ToolRegistry
from cairo.memory.store import MemoryStore
from cairo.server.dispatcher import RPCDispatcher


class OrchestratorTests(unittest.TestCase):
    def test_offline_turn_is_persisted_and_can_be_resolved_locally(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(
                data_dir=tmp,
                db_path=str(Path(tmp) / "cairo.db"),
                rag_db_path=str(Path(tmp) / "rag.db"),
                cache_dir=str(Path(tmp) / "cache"),
                workspace_sandbox=tmp,
            )
            store = MemoryStore(config=config)
            bus = EventBus()
            request = "summarize the offline deployment plan"
            orchestrator = Orchestrator(
                lambda messages, tools=None: "unused",
                ToolRegistry(), config=config, memory_store=store, bus=bus)
            result = asyncio.run(orchestrator.run_turn(request))

            self.assertTrue(result.queued_offline)
            pending = store.offline_pending()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["input"], request)
            events = json.dumps([event.as_dict() for event in bus.recent()])
            self.assertNotIn(request, events)

            dispatcher = RPCDispatcher(config, memory_store=store)
            listed = dispatcher.dispatch("offline.pending")
            self.assertTrue(listed["ok"])
            self.assertEqual(listed["result"]["count"], 1)
            resolved = dispatcher.dispatch("offline.resolve", {
                "id": pending[0]["id"],
            })
            self.assertTrue(resolved["ok"])
            self.assertEqual(store.offline_count(), 0)
            dispatcher.close()
            store.close()


if __name__ == "__main__":
    unittest.main()
