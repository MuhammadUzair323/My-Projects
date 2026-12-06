"""Local knowledge graph — concepts, notes, projects, people & tools.

Nodes are typed records (concept, note, project, person, tool, decision)
linked by typed edges (depends_on, references, created_by, related_to,
contradicts, part_of). The store is SQLite-backed, supports BFS shortest
paths, sub-graph extraction, back-link lookups and Mermaid/JSON export so
the HUD can render an interactive relationship view without a database
server.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.config import Config, get_config

NODE_TYPES = frozenset({
    "concept", "note", "project", "person", "tool", "decision", "question",
})
EDGE_RELATIONS = frozenset({
    "depends_on", "references", "created_by", "related_to",
    "contradicts", "part_of", "evolves_from", "resolves",
})


def _sanitize_title(title: str) -> str:
    t = re.sub(r"[^\w\s\-+]", "", (title or "").strip())
    return re.sub(r"\s+", " ", t).strip()


class KnowledgeGraph:
    """SQLite node/edge store with graph traversal helpers."""

    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS kg_nodes (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        type TEXT NOT NULL DEFAULT 'concept',
        summary TEXT DEFAULT '',
        tags TEXT DEFAULT '',
        content TEXT DEFAULT '',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS kg_edges (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        target TEXT NOT NULL,
        relation TEXT NOT NULL DEFAULT 'related_to',
        note TEXT DEFAULT '',
        created_at REAL NOT NULL,
        UNIQUE(source, target, relation),
        FOREIGN KEY (source) REFERENCES kg_nodes(id) ON DELETE CASCADE,
        FOREIGN KEY (target) REFERENCES kg_nodes(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_kg_edges_src ON kg_edges(source, relation);
    CREATE INDEX IF NOT EXISTS idx_kg_edges_tgt ON kg_edges(target, relation);
    """

    def __init__(self, db_path: Optional[str] = None,
                 config: Optional[Config] = None):
        cfg = config or get_config()
        path = db_path or getattr(cfg, "knowledge_db_path", None) or str(Path(cfg.db_path).parent / "knowledge.db")
        self.db_path = Path(path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(self._SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- node CRUD ------------------------------------------------------------
    def add_node(self, title: str, type: str = "concept", summary: str = "",
                 tags: Optional[List[str]] = None, content: str = "") -> Dict[str, Any]:
        if not _sanitize_title(title):
            raise ValueError("node title must not be empty")
        node_type = (type or "concept").lower()
        if node_type not in NODE_TYPES:
            raise ValueError(f"unknown node type: {node_type}")
        nid = f"kg_{uuid.uuid4().hex[:12]}"
        now = time.time()
        clean_tags = [t.strip().lower() for t in (tags or []) if t.strip()]
        with self._lock:
            self._conn.execute(
                "INSERT INTO kg_nodes(id, title, type, summary, tags, content, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (nid, _sanitize_title(title), node_type, summary,
                 ",".join(clean_tags), content, now, now))
            self._conn.commit()
        return self.get_node(nid) or {}

    def create_node(self, type: str, title: str, attrs: Optional[Dict[str, Any]] = None) -> str:
        attrs = attrs or {}
        return self.add_node(
            title=title,
            type=type,
            summary=attrs.get("summary", ""),
            tags=attrs.get("tags"),
            content=attrs.get("content", "")
        )["id"]

    def get_node(self, node_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, type, summary, tags, content, created_at, updated_at "
                "FROM kg_nodes WHERE id=?", (node_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_node(row)

    def find_node(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Fuzzy match on title / summary / tags / content."""
        q = f"%{query[:64]}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, type, summary, tags, content, created_at, updated_at "
                "FROM kg_nodes WHERE title LIKE ? OR summary LIKE ? OR tags LIKE ? "
                "OR content LIKE ? ORDER BY updated_at DESC LIMIT ?",
                (q, q, q, q, limit)).fetchall()
        return [self._row_to_node(r) for r in rows]

    def update_node(self, node_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {"title", "type", "summary", "tags", "content"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_node(node_id)
        if "title" in updates:
            updates["title"] = _sanitize_title(updates["title"])
        if "type" in updates:
            if updates["type"] not in NODE_TYPES:
                raise ValueError(f"unknown node type: {updates['type']}")
        if "tags" in updates:
            updates["tags"] = ",".join(
                t.strip().lower() for t in (updates["tags"] or []) if t.strip())
        updates["updated_at"] = time.time()
        set_clause = ", ".join(f"{k}=?" for k in updates)
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE kg_nodes SET {set_clause} WHERE id=?",
                list(updates.values()) + [node_id])
            self._conn.commit()
            if cur.rowcount == 0:
                return None
        return self.get_node(node_id)

    def delete_node(self, node_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM kg_nodes WHERE id=?", (node_id,))
            self._conn.commit()
            return cur.rowcount > 0


    # -- edge CRUD ------------------------------------------------------------
    def add_edge(self, source: str, target: str, relation: str = "related_to",
                  note: str = "") -> Dict[str, Any]:
        if relation not in EDGE_RELATIONS:
            raise ValueError(f"unknown relation: {relation}")
        for nid in (source, target):
            if self.get_node(nid) is None:
                raise KeyError(f"unknown node: {nid}")
        now = time.time()
        with self._lock:
            try:
                cur = self._conn.execute(
                    "INSERT INTO kg_edges(source, target, relation, note, created_at) "
                    "VALUES (?,?,?,?,?)",
                    (source, target, relation, note, now))
                self._conn.commit()
                eid = cur.lastrowid
            except sqlite3.IntegrityError:
                row = self._conn.execute(
                    "SELECT id, source, target, relation, note, created_at "
                    "FROM kg_edges WHERE source=? AND target=? AND relation=?",
                    (source, target, relation)).fetchone()
                if row is None:
                    raise KeyError("edge could not be created")
                return self._row_to_edge(row)
        return self.get_edge(eid) or {}

    def create_edge(self, source: str, target: str, relation: str = "related_to", attrs: Optional[Dict[str, Any]] = None) -> int:
        return self.add_edge(source, target, relation, note=attrs.get("note", "") if attrs else "")["id"]

    def get_edge(self, edge_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, source, target, relation, note, created_at "
                "FROM kg_edges WHERE id=?", (edge_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_edge(row)

    def list_edges(self, node_id: Optional[str] = None,
                   relation: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT id, source, target, relation, note, created_at FROM kg_edges"
        where: List[str] = []
        params: List[Any] = []
        if node_id:
            where.append("(source=? OR target=?)")
            params.extend([node_id, node_id])
        if relation:
            where.append("relation=?")
            params.append(relation)
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_edge(r) for r in rows]

    def remove_edge(self, edge_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM kg_edges WHERE id=?", (edge_id,))
            self._conn.commit()
            return cur.rowcount > 0


    # -- graph ops --------------------------------------------------------------
    def neighbors(self, node_id: str, relation: Optional[str] = None,
                  direction: str = "both") -> List[Dict[str, Any]]:
        if direction not in ("out", "in", "both"):
            raise ValueError("direction must be 'out', 'in' or 'both'")
        rows: List[Any] = []
        if direction in ("out", "both"):
            sql = ("SELECT e.id, e.source, e.target, e.relation, e.note, e.created_at, "
                   "n.title FROM kg_edges e JOIN kg_nodes n ON n.id=e.target "
                   "WHERE e.source=?")
            params: List[Any] = [node_id]
            if relation:
                sql += " AND e.relation=?"
                params.append(relation)
            with self._lock:
                rows.extend(self._conn.execute(sql, params).fetchall())
        if direction in ("in", "both"):
            sql = ("SELECT e.id, e.source, e.target, e.relation, e.note, e.created_at, "
                   "n.title FROM kg_edges e JOIN kg_nodes n ON n.id=e.source "
                   "WHERE e.target=?")
            params = [node_id]
            if relation:
                sql += " AND e.relation=?"
                params.append(relation)
            with self._lock:
                rows.extend(self._conn.execute(sql, params).fetchall())
        seen = set()
        out: List[Dict[str, Any]] = []
        for r in rows:
            edge = {
                "id": r[0], "source": r[1], "target": r[2], "relation": r[3],
                "note": r[4], "created_at": r[5],
                "neighbor_title": r[6] if len(r) > 6 else "",
            }
            if edge["id"] not in seen:
                seen.add(edge["id"])
                out.append(edge)
        return out

    def backlinks(self, node_id: str, relation: Optional[str] = None) -> List[Dict[str, Any]]:
        """Nodes that link *to* node_id (incoming edges)."""
        return self.neighbors(node_id, relation=relation, direction="in")

    def shortest_path(self, start: str, end: str,
                      max_depth: int = 6) -> Optional[List[Dict[str, Any]]]:
        """BFS over the undirected edge set. Returns node dicts or None."""
        if start == end:
            node = self.get_node(start)
            return [node] if node else None
        if self.get_node(start) is None or self.get_node(end) is None:
            raise KeyError("unknown node in shortest_path")

        with self._lock:
            rows = self._conn.execute("SELECT source, target FROM kg_edges").fetchall()
        adj: Dict[str, set] = {}
        for s, t in rows:
            adj.setdefault(s, set()).add(t)
            adj.setdefault(t, set()).add(s)

        queue = deque([(start, [start])])
        visited = {start}
        while queue:
            node, path = queue.popleft()
            if len(path) - 1 > max_depth:
                continue
            for nb in adj.get(node, ()):
                if nb in visited:
                    continue
                new_path = path + [nb]
                if nb == end:
                    return [self.get_node(nid) for nid in new_path]
                visited.add(nb)
                queue.append((nb, new_path))
        return None


    def subgraph(self, node_id: str, depth: int = 1) -> Dict[str, Any]:
        """Breadth-first expansion of node_id up to depth levels."""
        if depth < 0:
            raise ValueError("depth must be >= 0")
        if self.get_node(node_id) is None:
            raise KeyError(f"unknown node: {node_id}")
        seen = {node_id}
        frontier = {node_id}
        edges: List[Dict[str, Any]] = []
        seen_ids = set()
        for _ in range(depth + 1):
            next_frontier: set = set()
            for nid in frontier:
                for e in self.neighbors(nid):
                    if e["id"] not in seen_ids:
                        edges.append(e)
                        seen_ids.add(e["id"])
                    for other in (e["source"], e["target"]):
                        if other not in seen:
                            seen.add(other)
                            next_frontier.add(other)
            frontier = next_frontier
            if not frontier:
                break
        return {
            "nodes": [self.get_node(nid) for nid in seen],
            "edges": edges,
            "root": node_id,
            "depth": depth,
        }

    # -- export / stats -----------------------------------------------------------
    def export_json(self) -> str:
        with self._lock:
            node_rows = self._conn.execute(
                "SELECT id, title, type, summary, tags, content, created_at, updated_at "
                "FROM kg_nodes").fetchall()
            edge_rows = self._conn.execute(
                "SELECT id, source, target, relation, note, created_at FROM kg_edges").fetchall()
        return json.dumps({
            "nodes": [self._row_to_node(r) for r in node_rows],
            "edges": [self._row_to_edge(r) for r in edge_rows],
        }, indent=2)

    def export_mermaid(self, node_id: Optional[str] = None,
                       depth: int = 2) -> str:
        """Render the graph (or sub-graph) as a Mermaid flowchart."""
        if node_id:
            data = self.subgraph(node_id, depth)
        else:
            data = {"nodes": self.list_nodes(), "edges": self.list_edges()}
        lines = ["graph LR"]
        for n in data.get("nodes", []):
            label = str(n.get("title", n.get("id", "")))[:40].replace('"', "'")
            shape = "{%s}" if n.get("type") == "decision" else "[%s]"
            lines.append(f"    {n['id']} {shape % label}")
        for e in data.get("edges", []):
            rel = e.get("relation", "").replace("_", " ")
            lines.append(f"    {e['source']} -- {rel} --> {e['target']}")
        return "\n".join(lines)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            nodes = self._conn.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0]
            edges = self._conn.execute("SELECT COUNT(*) FROM kg_edges").fetchone()[0]
        return {"nodes": int(nodes), "edges": int(edges)}

    def list_nodes(self, type: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = ("SELECT id, title, type, summary, tags, content, created_at, updated_at "
               "FROM kg_nodes")
        params: List[Any] = []
        if type:
            sql += " WHERE type=?"
            params.append(type)
        sql += " ORDER BY updated_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_node(r) for r in rows]

    @staticmethod
    def _row_to_node(row) -> Dict[str, Any]:
        return {
            "id": row[0], "title": row[1], "label": row[1], "type": row[2], "summary": row[3],
            "tags": [t for t in (row[4] or "").split(",") if t],
            "content": row[5], "created_at": row[6], "updated_at": row[7],
        }

    @staticmethod
    def _row_to_edge(row) -> Dict[str, Any]:
        return {
            "id": row[0], "source": row[1], "target": row[2],
            "relation": row[3], "type": row[3], "note": row[4], "created_at": row[5],
        }


__all__ = ["KnowledgeGraph", "NODE_TYPES", "EDGE_RELATIONS"]
