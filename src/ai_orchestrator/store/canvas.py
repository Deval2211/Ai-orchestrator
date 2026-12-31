"""Durable storage for the operator flow canvas (migration 0005)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..errors import ConfigError
from ..util import utc_now
from .db import Database

MAIN_WORKFLOW_ID = "main"
NODE_TYPES = frozenset({"goal", "api", "cli", "browser"})
MAX_NODES = 100
MAX_EDGES = 200


def empty_graph() -> dict[str, Any]:
    return {"nodes": [], "edges": []}


def validate_graph(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("canvas graph must be an object")
    nodes = raw.get("nodes", [])
    edges = raw.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ConfigError("canvas graph requires nodes and edges lists")
    if len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
        raise ConfigError(f"canvas limits: at most {MAX_NODES} nodes and {MAX_EDGES} edges")
    clean_nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(nodes):
        if not isinstance(item, dict):
            raise ConfigError(f"canvas node {index} must be an object")
        node_id = str(item.get("id") or "").strip()
        node_type = str(item.get("type") or "").strip()
        if not node_id or node_id in seen:
            raise ConfigError(f"canvas node {index} needs a unique id")
        if node_type not in NODE_TYPES:
            raise ConfigError(f"canvas node {node_id!r} has unsupported type {node_type!r}")
        seen.add(node_id)
        try:
            x = float(item.get("x", 0))
            y = float(item.get("y", 0))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"canvas node {node_id!r} has invalid coordinates") from exc
        config = item.get("config") or {}
        if not isinstance(config, dict):
            raise ConfigError(f"canvas node {node_id!r} config must be an object")
        clean_nodes.append(
            {
                "id": node_id,
                "type": node_type,
                "x": x,
                "y": y,
                "label": str(item.get("label") or node_type)[:80],
                "role": str(item.get("role") or "executor")[:40],
                "instance_id": str(item.get("instance_id") or "").strip() or None,
                "resource_id": str(item.get("resource_id") or "").strip() or None,
                "enabled": bool(item.get("enabled", True)),
                "config": config,
            }
        )
    clean_edges: list[dict[str, Any]] = []
    edge_ids: set[str] = set()
    for index, item in enumerate(edges):
        if not isinstance(item, dict):
            raise ConfigError(f"canvas edge {index} must be an object")
        edge_id = str(item.get("id") or "").strip() or f"e{index}"
        source = str(item.get("source") or "").strip()
        target = str(item.get("target") or "").strip()
        if edge_id in edge_ids:
            raise ConfigError(f"canvas edge {edge_id!r} is duplicated")
        if source not in seen or target not in seen:
            raise ConfigError(f"canvas edge {edge_id!r} references a missing node")
        if source == target:
            raise ConfigError(f"canvas edge {edge_id!r} cannot connect a node to itself")
        edge_ids.add(edge_id)
        clean_edges.append({"id": edge_id, "source": source, "target": target})
    return {"nodes": clean_nodes, "edges": clean_edges}


def load_canvas_graph(db_path: str | Path) -> dict[str, Any]:
    db = Database(db_path)
    db.initialize()
    with db.reader() as conn:
        row = conn.execute(
            "SELECT graph_json FROM canvas_workflows WHERE id = ?", (MAIN_WORKFLOW_ID,)
        ).fetchone()
    if row is None:
        return empty_graph()
    try:
        return validate_graph(json.loads(row["graph_json"]))
    except (json.JSONDecodeError, ConfigError):
        return empty_graph()


def ordered_chain(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return nodes in visual flow order (topological, goal-first, left-to-right)."""
    nodes = {node["id"]: node for node in graph.get("nodes", [])}
    inbound: dict[str, set[str]] = {node_id: set() for node_id in nodes}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in nodes}
    for edge in graph.get("edges", []):
        source, target = edge.get("source"), edge.get("target")
        if source in nodes and target in nodes:
            inbound[target].add(source)
            outgoing[source].append(target)
    ready = [node_id for node_id, deps in inbound.items() if not deps]
    starts = sorted(ready, key=lambda nid: (0 if nodes[nid]["type"] == "goal" else 1, nodes[nid]["x"], nodes[nid]["y"]))
    ordered: list[str] = []
    seen: set[str] = set()
    queue = list(starts)
    while queue:
        queue.sort(key=lambda nid: (0 if nodes[nid]["type"] == "goal" else 1, nodes[nid]["x"], nodes[nid]["y"]))
        node_id = queue.pop(0)
        if node_id in seen:
            continue
        seen.add(node_id)
        ordered.append(node_id)
        for target in outgoing[node_id]:
            if target not in seen:
                queue.append(target)
    # Include any disconnected nodes at the end so nothing configured is ignored.
    for node in sorted(graph.get("nodes", []), key=lambda n: (n["x"], n["y"])):
        if node["id"] not in seen:
            ordered.append(node["id"])
    return [nodes[node_id] for node_id in ordered]


def save_canvas_graph(db_path: str | Path, graph: Any) -> dict[str, Any]:
    clean = validate_graph(graph)
    now = utc_now()
    db = Database(db_path)
    db.initialize()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO canvas_workflows (id, name, graph_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET graph_json = excluded.graph_json,
                                         updated_at = excluded.updated_at
            """,
            (MAIN_WORKFLOW_ID, "Main flow", json.dumps(clean, ensure_ascii=False), now, now),
        )
    return clean
