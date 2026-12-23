"""Service wiring tests for approvals, discussions, settings reload and CLI env."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_orchestrator.adapters.cli import CLIAdapter
from ai_orchestrator.adapters.base import AdapterRequest
from ai_orchestrator.adapters.fake import FakePool
from ai_orchestrator.config.schema import load_config
from ai_orchestrator.errors import ApprovalRequiredError
from ai_orchestrator.server.agent_api import create_app as create_agent_app
from ai_orchestrator.server.dashboard import create_app
from ai_orchestrator.service import Service
from ai_orchestrator.usage.ledger import totals_by_instance


CONFIG = """
[orchestrator]
db_path = "{db_path}"
artifact_dir = "{artifact_dir}"

[limits]
max_attempts = 3
hard_ceiling = 5

[failure_policy]
cooldown_seconds = [60, 300, 1800]
jitter_max = 0.0
quota_disables_account = true

[routing]
ranking_source = "deterministic"

[[resources]]
id = "fake-a"
type = "llm_api"
adapter = "fake"
enabled = true

[resources.capabilities]
domains = ["general"]

[resources.selection]
strength_tier = 1
cost_tier = "free"

[resources.privacy]
confidentiality = "suitable"

[[provider_instances]]
id = "fake-a:one"
resource_id = "fake-a"
enabled = true

[provider_instances.auth]
secret_refs = []

[provider_instances.limits]
concurrency = 1
{extra}
"""


def write_config(tmp_path: Path, extra: str = "") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        CONFIG.format(
            db_path=tmp_path / "db.sqlite",
            artifact_dir=tmp_path / "artifacts",
            extra=extra,
        ),
        encoding="utf-8",
    )
    return path


def test_approval_unlocks_external_write_plan_and_is_idempotent(tmp_path):
    svc = Service(load_config(write_config(tmp_path)), adapter_factory=FakePool().factory)
    plan = svc.plan_task("send the report", {"domains": ["general"], "external_write": True})
    assert plan["approval_required"] is True
    with pytest.raises(ApprovalRequiredError):
        svc.execute_task(plan["id"], "exec-without-approval")

    first = svc.create_approval(
        scope_type="plan",
        scope_id=plan["id"],
        actor="operator",
        decision="approved",
        reasons=["reviewed"],
    )
    second = svc.create_approval(
        scope_type="plan",
        scope_id=plan["id"],
        actor="operator",
        decision="approved",
        reasons=["reviewed"],
    )
    assert first["id"] == second["id"]
    listed = svc.list_approvals("plan", plan["id"])
    assert [item["id"] for item in listed] == [first["id"]]

    result = svc.execute_task(
        plan["id"], "exec-approved", approval_evidence={"approval_id": first["id"]}
    )
    assert result["execution"]["state"] == "succeeded"
    totals = totals_by_instance(svc.db)
    assert totals["fake-a:one"]["prompt_tokens"] == 3
    assert totals["fake-a:one"]["completion_tokens"] == 5
    assert totals["fake-a:one"]["cost_usd"] is None


def test_discussion_create_run_and_read_through_service(tmp_path):
    pool = FakePool()
    svc = Service(load_config(write_config(tmp_path)), adapter_factory=pool.factory)
    seats = [
        {"role": "architect", "provider_instance_id": "fake-a:one", "required": True},
        {"role": "chair", "provider_instance_id": "fake-a:one", "required": True},
    ]
    created = svc.create_discussion("Pick a deployment shape", seats, phase="step-2")
    assert created["status"] == "pending"
    assert [item["role"] for item in created["seats"]] == ["architect", "chair"]

    finished = svc.run_discussion(created["id"])
    assert finished["status"] == "completed"
    assert finished["proposal"] is not None
    assert [item["role"] for item in finished["messages"]] == [
        "seat",
        "seat",
        "chair",
    ]
    assert svc.list_discussions()[0]["id"] == created["id"]
    assert svc.get_discussion(created["id"])["status"] == "completed"


def test_reload_config_replaces_runtime_components(tmp_path):
    path = write_config(tmp_path)
    svc = Service(load_config(path))
    assert svc.config.resources[0].id == "fake-a"

    path.write_text(
        path.read_text(encoding="utf-8") + """
[[resources]]
id = "fake-b"
type = "llm_api"
adapter = "fake"
enabled = true

[resources.capabilities]
domains = ["general"]

[resources.selection]
strength_tier = 1
cost_tier = "free"

[resources.privacy]
confidentiality = "suitable"

[[provider_instances]]
id = "fake-b:one"
resource_id = "fake-b"
enabled = true

[provider_instances.auth]
secret_refs = []

[provider_instances.limits]
concurrency = 1
""",
        encoding="utf-8",
    )
    svc.reload_config(load_config(path))
    assert {item["id"] for item in svc.list_resources()} == {"fake-a", "fake-b"}
    assert svc.config.resource("fake-b") is not None


def test_dashboard_pages_render_for_wired_service(tmp_path):
    pool = FakePool()
    svc = Service(load_config(write_config(tmp_path)), adapter_factory=pool.factory)
    client = TestClient(create_app(svc))
    for route in ("/", "/settings", "/agents", "/approvals", "/executions", "/resources", "/discussions"):
        response = client.get(route)
        assert response.status_code == 200, route
        assert "<html" in response.text.lower()

    plan = svc.plan_task("draft a note")
    page = client.get(f"/plans/{plan['id']}")
    assert page.status_code == 200
    assert "Execute plan" in page.text

    discussions = client.get("/discussions")
    assert "Create with fake seats" in discussions.text
    assert "not available in this build" not in discussions.text


def test_dashboard_approval_plan_execute_and_settings_raw_reload(tmp_path):
    pool = FakePool()
    path = write_config(tmp_path)
    svc = Service(load_config(path), adapter_factory=pool.factory)
    client = TestClient(create_app(svc))
    plan = svc.plan_task(
        "send the report", {"domains": ["general"], "external_write": True}
    )

    approved = client.post(
        f"/plans/{plan['id']}/approve",
        data={"actor": "ops", "reasons": "checked"},
        follow_redirects=False,
    )
    assert approved.status_code == 303
    detail = client.get(f"/plans/{plan['id']}")
    assert "Execute approved plan" in detail.text

    executed = client.post(
        f"/plans/{plan['id']}/execute", follow_redirects=False
    )
    assert executed.status_code == 303
    execution_id = executed.headers["location"].rsplit("/", 1)[-1]
    assert svc.get_execution(execution_id)["execution"]["state"] == "succeeded"

    raw = path.read_text(encoding="utf-8") + """
[[resources]]
id = "fake-b"
type = "llm_api"
adapter = "fake"
enabled = true

[resources.capabilities]
domains = ["general"]

[resources.selection]
strength_tier = 1
cost_tier = "free"

[resources.privacy]
confidentiality = "suitable"
"""
    saved = client.post(
        "/settings/raw", data={"toml_text": raw}, follow_redirects=False
    )
    assert saved.status_code == 303
    assert {item["id"] for item in svc.list_resources()} == {"fake-a", "fake-b"}
    assert "fake-b" in client.get("/settings").text

    spec = svc.create_agent_spec(name="reviewer", role="reviewer", instructions="Check work")
    versioned = svc.create_agent_spec(name="reviewer", role="reviewer", instructions="Check work twice")
    assert (spec["version"], versioned["version"]) == (1, 2)
    assert [item["version"] for item in svc.list_agent_specs()] == [2]
    svc.disable_agent_spec("reviewer")
    assert svc.list_agent_specs() == []
    assert [item["version"] for item in svc.list_agent_specs(True)] == [2, 1]


def test_agent_api_requires_bearer_and_runs_approved_task(tmp_path):
    pool = FakePool()
    svc = Service(load_config(write_config(tmp_path)), adapter_factory=pool.factory)
    app = create_agent_app(svc, token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}

    assert client.get("/healthz").status_code == 200
    assert client.get("/v1/resources").status_code == 401
    assert client.get("/v1/resources", headers={"Authorization": "Bearer wrong"}).status_code == 401

    plan_response = client.post(
        "/v1/plans",
        json={
            "goal": "send the report",
            "requirements": {"domains": ["general"], "external_write": True},
        },
        headers=headers,
    )
    assert plan_response.status_code == 200
    plan = plan_response.json()
    assert plan["approval_required"] is True

    denied = client.post(
        "/v1/executions",
        json={"plan_id": plan["id"], "idempotency_key": "api-denied"},
        headers=headers,
    )
    assert denied.status_code == 400

    approval = client.post(
        "/v1/approvals",
        json={"scope_type": "plan", "scope_id": plan["id"], "reasons": ["api smoke"]},
        headers=headers,
    )
    assert approval.status_code == 200
    duplicate = client.post(
        "/v1/approvals",
        json={"scope_type": "plan", "scope_id": plan["id"], "reasons": ["api smoke"]},
        headers=headers,
    )
    assert duplicate.json()["id"] == approval.json()["id"]

    listed = client.get(
        f"/v1/approvals?scope_type=plan&scope_id={plan['id']}", headers=headers
    )
    assert len(listed.json()) == 1

    execution = client.post(
        "/v1/executions",
        json={
            "plan_id": plan["id"],
            "idempotency_key": "api-approved",
            "approval_evidence": {"approval_id": approval.json()["id"]},
        },
        headers=headers,
    )
    assert execution.status_code == 200
    assert execution.json()["execution"]["state"] == "succeeded"


def test_cli_adapter_uses_process_config_and_isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AMBIENT_API_KEY", "ambient-secret-value")
    monkeypatch.setenv("DECLARED_API_KEY", "declared-secret-value")
    resource = {"id": "cli", "adapter": "cli_subprocess", "type": "coding_cli"}
    script = (
        "import os, sys; "
        "print('PROMPT=' + sys.stdin.read().strip()); "
        "print('DECLARED=' + os.environ.get('DECLARED_API_KEY', 'missing')); "
        "print('AMBIENT=' + os.environ.get('AMBIENT_API_KEY', 'missing'))"
    )
    instance = {
        "id": "cli:one",
        "endpoint": {},
        "auth": {"secret_refs": ["env:DECLARED_API_KEY"]},
        "environment": {},
        "process": {
            "command": sys.executable,
            "args": ["-c", script],
            "input_mode": "stdin",
        },
        "limits": {},
    }
    adapter = CLIAdapter(resource, instance)
    result = adapter.execute(
        AdapterRequest(prompt="hello cli", workspace=str(tmp_path), timeout_seconds=10),
        lambda *_: None,
    )
    assert "PROMPT=hello cli" in result.output
    assert "DECLARED=[redacted]" in result.output
    assert "AMBIENT=missing" in result.output
    assert "declared-secret-value" not in result.output
    assert "declared-secret-value" not in result.metadata["raw_ref"]
