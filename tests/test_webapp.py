"""Tests for the v2 dashboard web app (FastAPI + SSE, no Node build)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_orchestrator.service import Service
from ai_orchestrator.webapp import create_app
from tests.helpers import build_service, fake_instance, fake_resource

DISCUSSION_METHODS = ("create_discussion", "run_discussion", "get_discussion", "list_discussions")

needs_discussions = pytest.mark.skipif(
    not all(hasattr(Service, name) for name in DISCUSSION_METHODS),
    reason="discussion Service methods are not implemented yet (concurrent work)",
)

needs_cancel = pytest.mark.skipif(
    not hasattr(Service, "cancel_execution"),
    reason="Service.cancel_execution is not implemented yet (concurrent work)",
)


@pytest.fixture()
def service(tmp_path: Path) -> Service:
    service, _pool = build_service(
        tmp_path,
        [fake_resource("fake-api"), fake_resource("fake-cli")],
        [
            fake_instance("fake-api", "fake-api:default"),
            fake_instance("fake-api", "fake-api:second"),
            fake_instance("fake-cli", "fake-cli:default"),
        ],
    )
    return service


@pytest.fixture()
def client(service: Service) -> TestClient:
    return TestClient(create_app(service))


def _execute_one(service: Service, goal: str = "Summarize the README in three bullets.") -> str:
    plan = service.plan_task(goal, requirements={"domains": ["general"]})
    execution = service.execute_task(plan["id"], idempotency_key=f"web-{plan['id']}")
    return str(execution["execution"]["id"])


def test_home_renders_counts_and_links(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert "AI Orchestrator" in body
    assert "Dashboard" in body
    assert "Executions" in body
    assert "Discussions" in body
    assert "Resources" in body
    assert 'href="/executions"' in body
    assert 'href="/resources"' in body
    assert 'href="/discussions"' in body


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_resources_page_and_health_check(client: TestClient) -> None:
    page = client.get("/resources")
    assert page.status_code == 200
    assert "fake-api:default" in page.text
    assert "fake-cli:default" in page.text

    run = client.post("/resources/health", follow_redirects=False)
    assert run.status_code == 303
    assert run.headers["location"] == "/resources?checked=1"

    checked = client.get("/resources?checked=1")
    assert checked.status_code == 200
    assert "Health check completed" in checked.text


def test_plan_page_renders(client: TestClient, service: Service) -> None:
    plan = service.plan_task(
        "Summarize the README in three bullets.", requirements={"domains": ["general"]}
    )
    response = client.get(f"/plans/{plan['id']}")
    assert response.status_code == 200
    assert plan["id"] in response.text
    assert "Summarize the README in three bullets." in response.text


def test_execution_detail_and_event_stream(client: TestClient, service: Service) -> None:
    execution_id = _execute_one(service)

    detail = client.get(f"/executions/{execution_id}")
    assert detail.status_code == 200
    body = detail.text
    assert execution_id in body
    assert "succeeded" in body
    assert "Verification checks" in body
    assert "Artifacts" in body
    assert "Live events" in body
    assert f"/executions/{execution_id}/events?since_seq=" in body
    assert "EventSource" in body

    with client.stream(
        "GET", f"/executions/{execution_id}/events?since_seq=0"
    ) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        lines = list(stream.iter_lines())

    data_lines = [line for line in lines if line.startswith("data: ")]
    id_lines = [line for line in lines if line.startswith("id: ")]
    event_lines = [line for line in lines if line.startswith("event: ")]
    assert data_lines, f"no SSE data lines in {lines!r}"
    assert id_lines
    assert event_lines

    payload = json.loads(data_lines[0][len("data: ") :])
    assert isinstance(payload["seq"], int)
    assert payload["seq"] >= 1
    assert payload["type"]


def test_execution_events_since_seq_filters(client: TestClient, service: Service) -> None:
    execution_id = _execute_one(service)
    record = service.get_execution(execution_id)
    sequences = [int(event["seq"]) for event in record["events"]]
    assert sequences
    last = max(sequences)

    with client.stream(
        "GET", f"/executions/{execution_id}/events?since_seq={last}"
    ) as stream:
        assert stream.status_code == 200
        lines = list(stream.iter_lines())

    assert not [line for line in lines if line.startswith("data: ")]


def test_unknown_execution_is_404(client: TestClient) -> None:
    response = client.get("/executions/exec-does-not-exist")
    assert response.status_code == 404
    payload = response.json()
    detail = payload.get("detail", payload.get("error", {}))
    assert detail["error_class"] == "not_found"

    events = client.get("/executions/exec-does-not-exist/events?since_seq=0")
    assert events.status_code == 404


def test_unknown_plan_is_404(client: TestClient) -> None:
    response = client.get("/plans/plan-does-not-exist")
    assert response.status_code == 404


@needs_cancel
def test_cancel_redirects_or_conflicts(client: TestClient, service: Service) -> None:
    execution_id = _execute_one(service, goal="Cancel this public task.")

    response = client.post(
        f"/executions/{execution_id}/cancel", follow_redirects=False
    )
    # A finished execution is a conflict; an in-flight one redirects to the record.
    assert response.status_code in {303, 409}
    if response.status_code == 303:
        assert response.headers["location"] == f"/executions/{execution_id}"


@needs_cancel
def test_cancel_unknown_execution_is_404(client: TestClient) -> None:
    response = client.post(
        "/executions/exec-does-not-exist/cancel", follow_redirects=False
    )
    assert response.status_code == 404


@needs_discussions
def test_discussions_create_run_and_detail(client: TestClient) -> None:
    listing = client.get("/discussions")
    assert listing.status_code == 200
    assert "New discussion" in listing.text

    created = client.post(
        "/discussions",
        data={"topic": "Pick a verification strategy", "phase": "step-4"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    location = created.headers["location"]
    assert location.startswith("/discussions/")

    detail = client.get(location)
    assert detail.status_code == 200
    body = detail.text
    assert "Pick a verification strategy" in body
    assert "step-4" in body
    assert "Seats" in body
    assert "architect" in body
    assert "verifier" in body
    assert "chair" in body
    assert "Proposal" in body

    listed = client.get("/discussions")
    assert "Pick a verification strategy" in listed.text

    run = client.post(f"{location}/run", follow_redirects=False)
    assert run.status_code == 303
    assert run.headers["location"] == location

    after = client.get(location)
    assert after.status_code == 200
    assert "Proposal" in after.text


@needs_discussions
def test_discussions_requires_topic(client: TestClient) -> None:
    response = client.post(
        "/discussions", data={"topic": "   "}, follow_redirects=False
    )
    assert response.status_code == 400


@needs_discussions
def test_unknown_discussion_is_404(client: TestClient) -> None:
    response = client.get("/discussions/disc-does-not-exist")
    assert response.status_code == 404


def test_run_delegates_to_uvicorn(monkeypatch: pytest.MonkeyPatch, service: Service) -> None:
    import uvicorn
    from fastapi import FastAPI

    from ai_orchestrator import webapp

    captured: dict[str, object] = {}

    def fake_run(app, **kwargs):
        captured.update(kwargs, app=app)

    monkeypatch.setattr(uvicorn, "run", fake_run)
    webapp.run(service, host="127.0.0.2", port=9999)
    assert captured["host"] == "127.0.0.2"
    assert captured["port"] == 9999
    assert isinstance(captured["app"], FastAPI)


class _DiscussionStub:
    """Contract-shaped discussion methods over a real Service.

    The discussion table is implemented concurrently; this stub keeps the web
    routes honest against the documented shape in docs/V2_BUILD_CONTRACT.md.
    """

    def __init__(self, service: Service) -> None:
        self._service = service
        self._discussions: dict[str, dict] = {}

    def __getattr__(self, name: str):
        return getattr(self._service, name)

    def create_discussion(
        self,
        topic: str,
        seats: list[dict],
        phase: str | None = None,
        chair_agent_spec_id: str | None = None,
    ) -> dict:
        discussion_id = f"disc-{len(self._discussions) + 1}"
        self._discussions[discussion_id] = {
            "id": discussion_id,
            "topic": topic,
            "phase": phase,
            "status": "pending",
            "chair_agent_spec_id": chair_agent_spec_id,
            "proposal": None,
            "error": None,
            "created_at": "2026-12-15T00:00:00Z",
            "updated_at": "2026-12-15T00:00:00Z",
            "seats": [
                {
                    "id": f"seat-{index}",
                    "role": seat["role"],
                    "provider_instance_id": seat["provider_instance_id"],
                    "required": seat.get("required", True),
                    "status": "pending",
                    "response": None,
                    "error": None,
                }
                for index, seat in enumerate(seats, start=1)
            ],
            "messages": [],
        }
        return self._discussions[discussion_id]

    def get_discussion(self, discussion_id: str) -> dict:
        return self._discussions[discussion_id]

    def list_discussions(self, limit: int = 20) -> list[dict]:
        return list(self._discussions.values())[:limit]

    def run_discussion(self, discussion_id: str) -> dict:
        discussion = self._discussions[discussion_id]
        discussion["status"] = "completed"
        discussion["proposal"] = {
            "summary": "Use verification before completion.",
            "claims": [{"claim": "checks gate success", "seat": "seat-1"}],
            "dissent": ["none"],
        }
        for seat in discussion["seats"]:
            seat["status"] = "responded"
        discussion["messages"] = [
            {
                "id": 1,
                "seat_id": "seat-1",
                "role": "architect",
                "content": "Propose the verification gate.",
                "evidence": {},
                "created_at": "2026-12-15T00:00:01Z",
            }
        ]
        return discussion


def test_discussion_routes_against_contract_shape(service: Service) -> None:
    stub = _DiscussionStub(service)
    client = TestClient(create_app(stub))

    created = client.post(
        "/discussions",
        data={"topic": "Choose a triage policy", "phase": "step-4"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    location = created.headers["location"]

    detail = client.get(location)
    assert detail.status_code == 200
    body = detail.text
    assert "Choose a triage policy" in body
    for role in ("architect", "verifier", "chair"):
        assert role in body

    run = client.post(f"{location}/run", follow_redirects=False)
    assert run.status_code == 303

    after = client.get(location)
    assert after.status_code == 200
    assert "Use verification before completion." in after.text
    assert "checks gate success" in after.text

    listed = client.get("/discussions")
    assert "Choose a triage policy" in listed.text
