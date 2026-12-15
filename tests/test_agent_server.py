from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_orchestrator.agent_server import create_agent_app
from ai_orchestrator.service import Service

from .helpers import build_service, fake_instance, fake_resource

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def service(tmp_path: Path) -> Service:
    instance, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    return instance


@pytest.fixture()
def client(service: Service) -> TestClient:
    return TestClient(create_agent_app(service, TOKEN))


def test_every_v1_route_requires_bearer_token(client: TestClient) -> None:
    no_header = client.get("/v1/health")
    assert no_header.status_code == 401
    assert no_header.json() == {"error": "unauthorized"}

    wrong = client.get("/v1/health", headers={"Authorization": "Bearer wrong-token"})
    assert wrong.status_code == 401
    assert wrong.json() == {"error": "unauthorized"}

    bad_scheme = client.get("/v1/health", headers={"Authorization": f"Basic {TOKEN}"})
    assert bad_scheme.status_code == 401

    unauthenticated_dispatch = client.post(
        "/v1/executions", json={"plan_id": "plan_x", "idempotency_key": "k1"}
    )
    assert unauthenticated_dispatch.status_code == 401


def test_health_reports_ok_and_schema_version(
    client: TestClient, service: Service
) -> None:
    response = client.get("/v1/health", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["schema_version"] == service.db.schema_version()


def test_execute_returns_execution_and_streams_first_event(
    client: TestClient, service: Service
) -> None:
    plan = service.plan_task(goal="Summarize the README")

    response = client.post(
        "/v1/executions",
        headers=AUTH,
        json={"plan_id": plan["id"], "idempotency_key": "agent-1"},
    )
    assert response.status_code == 200
    payload = response.json()
    execution_id = payload["execution"]["id"]
    assert payload["execution"]["state"] == "succeeded"

    url = f"/v1/executions/{execution_id}/events"
    with client.stream("GET", url, headers=AUTH) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        lines = stream.iter_lines()
        assert next(lines) == "id: 1"
        assert next(lines) == "event: execution.started"
        data = next(lines)
        assert data.startswith("data: ")
        event: dict[str, Any] = json.loads(data[len("data: ") :])
        assert event["type"] == "execution.started"


def test_event_stream_stops_when_terminal_and_caught_up(
    client: TestClient, service: Service
) -> None:
    plan = service.plan_task(goal="Summarize the README")
    execution_id = service.execute_task(plan["id"], "agent-terminal")["execution"]["id"]

    url = f"/v1/executions/{execution_id}/events?since_seq=100000"
    with client.stream("GET", url, headers=AUTH) as stream:
        assert stream.status_code == 200
        assert "".join(stream.iter_lines()) == ""


def test_cancel_unknown_execution_is_404(client: TestClient) -> None:
    response = client.post("/v1/executions/exec_does_not_exist/cancel", headers=AUTH)
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_execute_unknown_plan_is_404(client: TestClient) -> None:
    response = client.post(
        "/v1/executions",
        headers=AUTH,
        json={"plan_id": "plan_missing", "idempotency_key": "agent-missing"},
    )
    assert response.status_code == 404
    body = response.json()
    assert body["error"] == "not_found"
    assert "plan_missing" in body["message"]


def test_cancel_of_finished_execution_is_accepted_or_conflict(
    client: TestClient, service: Service
) -> None:
    plan = service.plan_task(goal="Summarize the README")
    execution_id = service.execute_task(plan["id"], "agent-cancel")["execution"]["id"]

    response = client.post(f"/v1/executions/{execution_id}/cancel", headers=AUTH)
    assert response.status_code in (200, 409)
    body = response.json()
    if response.status_code == 200:
        assert body["execution"]["state"] in {"cancelled", "succeeded"}
    else:
        assert body["error"] == "conflict"


def test_event_stream_unknown_execution_is_404(client: TestClient) -> None:
    response = client.get(
        "/v1/executions/exec_does_not_exist/events?since_seq=0", headers=AUTH
    )
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


def test_blank_token_is_rejected_at_construction(service: Service) -> None:
    with pytest.raises(ValueError):
        create_agent_app(service, "")
