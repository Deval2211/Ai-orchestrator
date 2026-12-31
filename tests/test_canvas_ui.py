"""Flow canvas persistence, node config and run endpoint tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ai_orchestrator.config.schema import load_config
from ai_orchestrator.errors import ConfigError
from ai_orchestrator.server.dashboard import create_app
from ai_orchestrator.service import Service
from ai_orchestrator.store.canvas import load_canvas_graph, ordered_chain, save_canvas_graph, validate_graph
from tests.test_surfaces_service import FakePool, write_config


def _service(tmp_path):
    path = write_config(tmp_path)
    return Service(load_config(path), adapter_factory=FakePool().factory), path


def test_graph_validation_and_order():
    graph = {
        "nodes": [
            {"id": "cli", "type": "cli", "x": 300, "y": 0, "label": "CLI", "role": "executor"},
            {"id": "goal", "type": "goal", "x": 0, "y": 0, "label": "Goal", "role": "planner"},
            {"id": "api", "type": "api", "x": 150, "y": 0, "label": "API", "role": "verifier"},
        ],
        "edges": [
            {"id": "e1", "source": "goal", "target": "api"},
            {"id": "e2", "source": "api", "target": "cli"},
        ],
    }
    clean = validate_graph(graph)
    assert [node["id"] for node in ordered_chain(clean)] == ["goal", "api", "cli"]
    for bad in (
        {"nodes": [{"id": "a", "type": "unknown"}], "edges": []},
        {"nodes": [{"id": "a", "type": "goal"}, {"id": "a", "type": "api"}], "edges": []},
        {"nodes": [{"id": "a", "type": "goal"}], "edges": [{"id": "e", "source": "a", "target": "missing"}]},
    ):
        try:
            validate_graph(bad)
        except ConfigError:
            pass
        else:
            raise AssertionError(f"expected ConfigError for {bad}")


def test_canvas_api_persists_configures_and_runs(tmp_path):
    service, path = _service(tmp_path)
    client = TestClient(create_app(service))

    home = client.get("/")
    assert home.status_code == 200
    assert 'id="canvas-stage"' in home.text
    assert "data-palette" in home.text

    assert client.get("/api/canvas").json()["graph"] == {"nodes": [], "edges": []}
    graph = {
        "nodes": [
            {"id": "n1", "type": "goal", "x": 10, "y": 20, "label": "Goal", "role": "planner",
             "config": {"domains": ["general"]}},
            {"id": "n2", "type": "api", "x": 220, "y": 20, "label": "Worker", "role": "executor",
             "instance_id": "fake-a:one", "resource_id": "fake-a",
             "config": {"domains": ["general"]}},
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    saved = client.post("/api/canvas", json=graph)
    assert saved.status_code == 200
    assert load_canvas_graph(service.config.db_path)["edges"] == graph["edges"]

    configured = client.post(
        "/api/canvas/node-config",
        json={
            "node": {"id": "n3", "type": "api", "x": 440, "y": 20, "label": "Groq", "role": "verifier"},
            "form": {
                "resource_id": "groq-node", "type": "llm_api", "adapter": "openai_compatible",
                "base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile",
                "secret_ref": "GROQ_API_KEY", "domains": "general", "strength_tier": "3", "enabled": "1",
            },
        },
    )
    assert configured.status_code == 200
    body = configured.json()
    assert body["node"]["instance_id"] == "groq-node:default"
    assert 'secret_refs = ["env:GROQ_API_KEY"]' in path.read_text(encoding="utf-8")
    assert any(inst["id"] == "groq-node:default" for inst in body["instances"])

    # Raw secret values are rejected by config validation.
    rejected = client.post(
        "/api/canvas/node-config",
        json={
            "node": {"id": "n4", "type": "api", "x": 660, "y": 20, "label": "Bad", "role": "executor"},
            "form": {
                "resource_id": "bad-node", "type": "llm_api", "adapter": "openai_compatible",
                "base_url": "https://api.example.com/v1", "secret_ref": "sk-1234567890abcdefghijklmnop",
            },
        },
    )
    assert rejected.status_code == 400

    run = client.post("/canvas/run", json={"goal": "draft a note", "graph": graph})
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["ok"] is True
    assert result["instance_id"] == "fake-a:one"
    assert service.get_execution(result["execution_id"])["execution"]["state"] == "succeeded"
