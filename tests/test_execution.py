from __future__ import annotations

from pathlib import Path

import pytest

from ai_orchestrator.errors import ApprovalRequiredError, ConflictError

from .helpers import build_service, fake_instance, fake_resource


def _succeed(tmp_path: Path, **endpoint):
    return build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(endpoint=endpoint or {"output": "three bullets"})],
    )


def test_execute_is_idempotent(tmp_path: Path) -> None:
    service, pool = _succeed(tmp_path)
    plan = service.plan_task("Summarize the README")
    first = service.execute_task(plan["id"], "exec-1")
    second = service.execute_task(plan["id"], "exec-1")

    assert first["execution"]["id"] == second["execution"]["id"]
    assert first["execution"]["state"] == "succeeded"
    assert pool.calls("fake-api:default") == 1


def test_reusing_key_with_different_plan_conflicts(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path)
    plan_a = service.plan_task("Summarize the README")
    plan_b = service.plan_task("Explain the LICENSE")
    service.execute_task(plan_a["id"], "exec-1")
    with pytest.raises(ConflictError):
        service.execute_task(plan_b["id"], "exec-1")


def test_plan_idempotency(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path)
    first = service.plan_task("Summarize", idempotency_key="plan-1")
    second = service.plan_task("Summarize", idempotency_key="plan-1")
    assert first["id"] == second["id"]
    with pytest.raises(ConflictError):
        service.plan_task("Different goal", idempotency_key="plan-1")


def test_durable_record_contains_plan_events_artifact_and_verification(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path, output="one\ntwo\nthree")
    plan = service.plan_task("Summarize the README")
    result = service.execute_task(plan["id"], "exec-1")
    execution_id = result["execution"]["id"]

    record = service.get_execution(execution_id)
    assert record["execution"]["plan_id"] == plan["id"]
    assert record["plan"]["id"] == plan["id"]
    assert len(record["attempts"]) == 1
    types = {event["type"] for event in record["events"]}
    assert {"execution.started", "message.completed", "verification.completed"} <= types
    assert record["artifacts"][0]["bytes"] > 0
    assert Path(record["artifacts"][0]["path"]).read_text().startswith("one")
    statuses = {item["check"]: item["status"] for item in record["verification"]}
    assert statuses["output_nonempty"] == "passed"
    assert statuses["no_secret_leak"] == "passed"
    assert statuses["provider_completed"] == "passed"


def test_secret_output_is_redacted_and_flags_review(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path, output="public answer", secret_leak=True)
    plan = service.plan_task("Summarize the README")
    result = service.execute_task(plan["id"], "exec-1")
    execution_id = result["execution"]["id"]
    record = service.get_execution(execution_id)

    assert record["execution"]["state"] == "needs_review"
    statuses = {item["check"]: item["status"] for item in record["verification"]}
    assert statuses["no_secret_leak"] == "failed"
    artifact_text = Path(record["artifacts"][0]["path"]).read_text()
    assert "[REDACTED]" in artifact_text
    assert "sk-aaaaaaaa" not in artifact_text
    persisted = service.config.db_path.read_bytes()
    assert b"sk-aaaaaaaa" not in persisted


def test_artifact_and_event_size_limits(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(endpoint={"huge_bytes": 5_000})],
        max_event_bytes=500,
        max_artifact_bytes=1_000,
    )
    plan = service.plan_task("Summarize the README")
    result = service.execute_task(plan["id"], "exec-1")
    record = service.get_execution(result["execution"]["id"])

    assert record["artifacts"][0]["bytes"] <= 1_000
    assert Path(record["artifacts"][0]["path"]).stat().st_size <= 1_000
    assert record["execution"]["result"]["output_truncated"] is True
    assert all(len(event["payload"].__repr__()) <= 2_000 for event in record["events"])


def test_health_check_is_side_effect_free(tmp_path: Path) -> None:
    service, pool = _succeed(tmp_path)
    results = service.health_check()
    assert results[0]["status"] == "healthy"
    assert pool.health_calls("fake-api:default") == 1
    assert pool.calls("fake-api:default") == 0

    resources = service.list_resources()
    state = resources[0]["instances"][0]["state"]
    assert state["status"] == "healthy"
    assert state["last_verified_at"]


def test_adapter_failure_is_recorded_durably(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(endpoint={"fail_with": "rate_limited"})],
    )
    plan = service.plan_task("Summarize the README")
    result = service.execute_task(plan["id"], "exec-1")
    record = service.get_execution(result["execution"]["id"])

    assert record["execution"]["state"] == "failed"
    assert record["execution"]["error"]["error_class"] == "rate_limited"
    assert record["outbox"]["state"] == "failed"
    state = service.list_resources()[0]["instances"][0]["state"]
    assert state["status"] == "degraded"
    assert state["last_error_class"] == "rate_limited"


def test_external_write_requires_approval_evidence(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path)
    plan = service.plan_task("Publish release notes", requirements={"external_write": True})
    with pytest.raises(ApprovalRequiredError):
        service.execute_task(plan["id"], "exec-1")
    assert service.list_executions() == []

    result = service.execute_task(
        plan["id"], "exec-2", approval_evidence={"approved_by": "operator", "ticket": "T-1"}
    )
    assert result["execution"]["state"] == "succeeded"


def test_list_resources_hides_secret_material(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path)
    resources = service.list_resources()
    instance = resources[0]["instances"][0]
    assert instance["auth"] == {"method": "none", "secret_ref_count": 0}
    assert "secret_refs" not in instance
    assert "raw" not in str(instance).lower()
