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


# -- configurable dashboard / task runner -------------------------------------


def _global_settings_form(service: Service, **overrides: str) -> dict[str, str]:
    config = service.config
    data = {
        "db_path": str(config.db_path),
        "artifact_dir": str(config.artifact_dir),
        "adapter_timeout_seconds": str(config.adapter_timeout_seconds),
        "max_event_bytes": str(config.max_event_bytes),
        "max_artifact_bytes": str(config.max_artifact_bytes),
        "max_attempts": str(config.limits.max_attempts),
        "hard_ceiling": str(config.limits.hard_ceiling),
        "slot_reclaim_seconds": str(config.limits.slot_reclaim_seconds),
        "cooldown_seconds": ", ".join(str(v) for v in config.failure_policy.cooldown_seconds),
        "jitter_max": str(config.failure_policy.jitter_max),
        "ranking_source": config.routing.ranking_source,
        "web_host": config.web.host,
        "web_port": str(config.web.port),
        "tunnel_agent_port": str(config.tunnel.agent_port),
        "tunnel_restart_delay": str(config.tunnel.restart_delay),
        "tunnel_max_delay": str(config.tunnel.max_delay),
        "tunnel_command": "\n".join(config.tunnel.command),
    }
    if config.failure_policy.quota_disables_account:
        data["quota_disables_account"] = "1"
    for name, value in overrides.items():
        data[name] = value
    return data


def test_home_has_task_form_and_runs_task(client: TestClient) -> None:
    home = client.get("/")
    assert 'action="/tasks"' in home.text
    assert "Run a task" in home.text

    planned = client.post(
        "/tasks",
        data={"goal": "Summarize the README", "action": "plan"},
        follow_redirects=False,
    )
    assert planned.status_code == 303
    assert planned.headers["location"].startswith("/plans/")

    ran = client.post(
        "/tasks",
        data={"goal": "Summarize the README", "action": "run"},
        follow_redirects=False,
    )
    assert ran.status_code == 303
    assert ran.headers["location"].startswith("/executions/")

    detail = client.get(ran.headers["location"])
    assert detail.status_code == 200
    assert "succeeded" in detail.text


def test_settings_page_saves_and_hot_reloads(
    client: TestClient, service: Service
) -> None:
    page = client.get("/settings")
    assert page.status_code == 200
    assert "Global configuration" in page.text
    assert "Add a resource / provider" in page.text
    assert "fake-api:default" in page.text

    response = client.post(
        "/settings",
        data=_global_settings_form(
            service,
            max_attempts="2",
            hard_ceiling="4",
            cooldown_seconds="10, 20, 30",
            ranking_source="julia",
        ),
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/settings?saved=1"

    assert service.config.limits.max_attempts == 2
    assert service.config.limits.hard_ceiling == 4
    assert service.config.failure_policy.cooldown_seconds == (10.0, 20.0, 30.0)
    assert service.config.routing.ranking_source == "julia"

    plan = service.plan_task("Summarize")
    assert plan["limits"]["max_attempts"] == 2
    assert plan["ranking"]["configured_source"] == "julia"

    saved = client.get("/settings?saved=1")
    assert "Configuration saved and reloaded." in saved.text


def test_settings_validation_error_does_not_overwrite_config(
    client: TestClient, service: Service
) -> None:
    before = service.config.source_path.read_text(encoding="utf-8")
    response = client.post(
        "/settings",
        data=_global_settings_form(service, max_attempts="0"),
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert "max_attempts" in response.text
    assert service.config.source_path.read_text(encoding="utf-8") == before
    assert service.config.limits.max_attempts == 3


def test_settings_add_update_and_delete_resource(
    client: TestClient, service: Service
) -> None:
    added = client.post(
        "/settings/resources/add",
        data={
            "resource_id": "groq-main",
            "type": "llm_api",
            "adapter": "openai_compatible",
            "enabled": "1",
            "domains": "general, code",
            "features": "streaming",
            "strength_tier": "3",
            "cost_tier": "free_or_byok",
            "confidentiality": "review_required",
            "instance_id": "groq-main:default",
            "secret_ref": "GROQ_API_KEY",
            "base_url": "https://api.groq.com/openai/v1",
            "model": "openai/gpt-oss-20b",
            "temperature": "0",
            "max_tokens": "512",
            "concurrency": "1",
            "process_command": "",
            "process_args": "",
            "process_input_mode": "auto",
        },
        follow_redirects=False,
    )
    assert added.status_code == 303
    instance = service.config.instance("groq-main:default")
    assert instance is not None
    assert instance.auth["secret_refs"] == ["env:GROQ_API_KEY"]
    assert instance.endpoint["model"] == "openai/gpt-oss-20b"

    updated = client.post(
        "/settings/instances/groq-main:default",
        data={
            "enabled": "1",
            "auth_method": "api_key_env",
            "secret_refs": "env:GROQ_API_KEY",
            "base_url": "https://api.groq.com/openai/v1",
            "model": "openai/gpt-oss-20b",
            "temperature": "0",
            "max_tokens": "256",
            "concurrency": "2",
        },
        follow_redirects=False,
    )
    assert updated.status_code == 303
    assert service.config.instance("groq-main:default").endpoint["max_tokens"] == 256
    assert service.config.instance("groq-main:default").limits["concurrency"] == 2

    # New plans immediately see the added provider (hot reload).
    plan = service.plan_task("Summarize the README")
    assert "groq-main:default" in [item["provider_instance_id"] for item in plan["ranked_candidates"]]

    deleted = client.post(
        "/settings/resources/groq-main/delete", follow_redirects=False
    )
    assert deleted.status_code == 303
    assert service.config.resource("groq-main") is None
    assert service.config.instance("groq-main:default") is None


def test_settings_rejects_raw_secret_and_invalid_toml(
    client: TestClient, service: Service
) -> None:
    before = service.config.source_path.read_text(encoding="utf-8")
    bad = client.post(
        "/settings/raw",
        data={"toml_text": "[orchestrator\nbroken"},
        follow_redirects=False,
    )
    assert bad.status_code == 400
    assert "invalid TOML" in bad.text
    assert service.config.source_path.read_text(encoding="utf-8") == before

    raw_secret = client.post(
        "/settings/resources/add",
        data={
            "resource_id": "leaky",
            "type": "llm_api",
            "adapter": "openai_compatible",
            "enabled": "1",
            "secret_ref": "sk-" + "a" * 32,
            "base_url": "https://example.test/v1",
            "model": "m",
        },
        follow_redirects=False,
    )
    assert raw_secret.status_code == 400
    assert "raw credential" in raw_secret.text
    assert service.config.resource("leaky") is None
    # A raw secret in the advanced editor is rejected instead of being persisted.
    toml_text = service.config.source_path.read_text(encoding="utf-8").replace(
        'adapter = "fake"', 'adapter = "fake"\nraw_key = "sk-' + "b" * 32 + '"'
    )
    rejected = client.post(
        "/settings/raw", data={"toml_text": toml_text}, follow_redirects=False
    )
    assert rejected.status_code == 400
    assert "raw secret" in rejected.text


def test_agents_page_create_and_disable(client: TestClient, service: Service) -> None:
    page = client.get("/agents")
    assert page.status_code == 200
    assert "Create or update agent" in page.text

    created = client.post(
        "/agents",
        data={
            "name": "reviewer",
            "role": "code review",
            "instructions": "Check the diff.",
            "privacy_class": "public",
            "resource_selector": "auto",
            "tools": "read, test",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    specs = service.list_agent_specs()
    assert [spec["name"] for spec in specs] == ["reviewer"]
    assert specs[0]["tools"] == ["read", "test"]

    listed = client.get("/agents")
    assert "reviewer" in listed.text
    assert "Disable" in listed.text

    disabled = client.post("/agents/reviewer/disable", follow_redirects=False)
    assert disabled.status_code == 303
    assert service.list_agent_specs() == []


def test_approvals_page_and_plan_approval_flow(
    client: TestClient, service: Service
) -> None:
    page = client.get("/approvals")
    assert page.status_code == 200
    assert "Record an approval decision" in page.text

    plan = service.plan_task(
        "Publish the release notes", requirements={"external_write": True}
    )
    assert plan["approval_required"] is True
    plan_page = client.get(f"/plans/{plan['id']}")
    assert "Approval required" in plan_page.text
    assert "Approve plan" in plan_page.text

    approved = client.post(
        f"/plans/{plan['id']}/approve",
        data={"actor": "operator", "reasons": "reviewed"},
        follow_redirects=False,
    )
    assert approved.status_code == 303

    after = client.get(f"/plans/{plan['id']}")
    assert "Execute approved plan" in after.text

    executed = client.post(f"/plans/{plan['id']}/execute", follow_redirects=False)
    assert executed.status_code == 303
    assert executed.headers["location"].startswith("/executions/")

    listed = client.get("/approvals")
    assert plan["id"] in listed.text
    assert "approved" in listed.text
