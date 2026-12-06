"""Tests for memory subsystem (store, routines, snippets, knowledge, recall)."""

import unittest
import tempfile
import os
from datetime import datetime, timedelta

from cairo.memory.store import MemoryStore
from cairo.memory.routines import RoutineStore
from cairo.memory.snippets import SnippetStore
from cairo.memory.knowledge import KnowledgeGraph
from cairo.memory.rag import RAGIndex
from cairo.memory.recall import MemoryRecall, RecallResult
from cairo.memory.workspace_index import WorkspaceIndex
from cairo.core.config import Config


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.config = Config()
        self.config.data_dir = self.tmpdir
        self.config.db_path = os.path.join(self.tmpdir, "cairo.db")
        self.config.rag_db_path = os.path.join(self.tmpdir, "cairo_rag.db")
        self.config.cache_dir = os.path.join(self.tmpdir, "cache")
        self.config.workspace_sandbox = os.path.join(self.tmpdir, "workspace")
        os.makedirs(self.config.workspace_sandbox, exist_ok=True)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # -------------------------------------------------------------------
    # MemoryStore
    # -------------------------------------------------------------------
    def test_store_conversations(self):
        store = MemoryStore(config=self.config)
        cid = store.start_conversation("Test")
        store.add_message(cid, "user", "Hello", "local", "PUBLIC")
        store.add_message(cid, "assistant", "Hi there", "local", "PUBLIC")
        msgs = store.recent_messages(cid)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[1]["role"], "assistant")
        store.close()

    def test_store_memories(self):
        store = MemoryStore(config=self.config)
        mid = store.remember("Fact: sky is blue", "fact", 1.0)
        recalled = store.recall("sky")
        self.assertEqual(len(recalled), 1)
        self.assertEqual(recalled[0]["content"], "Fact: sky is blue")
        store.close()

    def test_offline_queue(self):
        store = MemoryStore(config=self.config)
        qid = store.queue_offline("test input", "ollama down")
        pending = store.offline_pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], qid)
        store.offline_mark_resolved(qid)
        self.assertEqual(store.offline_count(), 0)
        store.close()

    # -------------------------------------------------------------------
    # RoutineStore
    # -------------------------------------------------------------------
    def test_routine_crud(self):
        store = RoutineStore(config=self.config)
        res = store.create_routine("Walk", "daily", "health")
        rid = res["id"]
        routine = store.get_routine(rid)
        self.assertEqual(routine["title"], "Walk")
        self.assertEqual(routine["frequency"], "daily")

        routines = store.list_routines()
        self.assertEqual(len(routines), 1)

        store.complete_routine(rid, rating=5, note="Great")
        routine = store.get_routine(rid)
        self.assertEqual(routine["current_streak"], 1)
        store.close()

    def test_routine_completion(self):
        store = RoutineStore(config=self.config)
        res = store.create_routine("Daily", "daily")
        rid = res["id"]
        today = datetime.now().date()
        for days_ago in (2, 1, 0):
            completed = datetime.combine(
                today - timedelta(days=days_ago), datetime.min.time()
            ).timestamp() + 3600
            store.log_completion(rid, completed_at=completed)
        routine = store.get_routine(rid)
        self.assertEqual(routine["current_streak"], 3)
        store.close()

    # -------------------------------------------------------------------
    # SnippetStore
    # -------------------------------------------------------------------
    def test_snippet_crud(self):
        store = SnippetStore(config=self.config)
        sid = store.create("Test", "print(1)", "python")
        snip = store.get(sid)
        self.assertEqual(snip["title"], "Test")
        self.assertEqual(snip["language"], "python")

        snippets = store.list_snippets(language="python")
        self.assertEqual(len(snippets), 1)
        store.close()

    def test_snippet_search(self):
        store = SnippetStore(config=self.config)
        store.create("A", "def foo(): pass", "python")
        store.create("B", "function bar() {}", "javascript")
        results = store.search("foo")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "A")
        store.close()

    # -------------------------------------------------------------------
    # KnowledgeGraph
    # -------------------------------------------------------------------
    def test_knowledge_crud(self):
        store = KnowledgeGraph(config=self.config)
        nid = store.create_node("person", "Alice", {"age": 30})
        node = store.get_node(nid)
        self.assertEqual(node["label"], "Alice")
        self.assertEqual(node["type"], "person")

        nid2 = store.create_node("person", "Bob", {})
        eid = store.create_edge(nid, nid2, "related_to", {})
        edges = store.list_edges(nid)
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["type"], "related_to")
        store.close()

    def test_knowledge_stats(self):
        store = KnowledgeGraph(config=self.config)
        store.create_node("concept", "Node1", {})
        store.create_node("concept", "Node2", {})
        stats = store.stats()
        self.assertEqual(stats["nodes"], 2)
        store.close()

    # -------------------------------------------------------------------
    # RAGIndex
    # -------------------------------------------------------------------
    def test_rag_index(self):
        with tempfile.TemporaryDirectory() as d:
            idx = RAGIndex(db_path=os.path.join(d, "rag.db"))
            test_file = os.path.join(d, "test.txt")
            with open(test_file, "w") as f:
                f.write("This is a test document about Cairo and memory systems.")
            count = idx.index_file(test_file)
            self.assertGreater(count, 0)

            results = idx.search("Cairo")
            self.assertEqual(len(results), 1)
            self.assertIn("Cairo", results[0]["chunk"])

            ctx = idx.context_block("memory")
            self.assertIn("memory", ctx.lower())
            idx.close()

    # -------------------------------------------------------------------
    # WorkspaceIndex
    # -------------------------------------------------------------------
    def test_workspace_index(self):
        ws_dir = self.config.workspace_sandbox
        test_file = os.path.join(ws_dir, "hello.py")
        with open(test_file, "w") as f:
            f.write("print('hello')\n")

        idx = WorkspaceIndex(config=self.config)
        count = idx.rebuild()
        self.assertGreater(count, 0)

        results = idx.search("hello")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["ext"], ".py")

        matches = idx.grep("print")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["line_no"], 1)

        stats = idx.stats()
        self.assertEqual(stats["total_files"], 1)
        idx.close()

    # -------------------------------------------------------------------
    # MemoryRecall
    # -------------------------------------------------------------------
    def test_recall_pipeline(self):
        store = MemoryStore(config=self.config)
        store.add_message(store.start_conversation("test"), "user", "Cairo is great", "local", "PUBLIC")
        store.remember("Cairo uses local-first AI", "fact")

        routines = RoutineStore(config=self.config)
        snippets = SnippetStore(config=self.config)
        knowledge = KnowledgeGraph(config=self.config)
        rag = RAGIndex(db_path=os.path.join(self.tmpdir, "rag.db"))

        with open(os.path.join(self.tmpdir, "doc.txt"), "w") as f:
            f.write("Cairo has a privacy-first architecture.")
        rag.index_file(os.path.join(self.tmpdir, "doc.txt"))

        recall = MemoryRecall(config=self.config, snippets=snippets, knowledge=knowledge, rag=rag)
        results = recall.recall("Cairo")
        self.assertGreater(len(results), 0)

        ctx = recall.context_block("Cairo")
        self.assertIn("Cairo", ctx)

        citations = recall.citations("Cairo")
        self.assertGreater(len(citations), 0)

        store.close()
        routines.close()
        snippets.close()
        knowledge.close()
        rag.close()


if __name__ == "__main__":
    unittest.main()