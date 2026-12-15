from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ai_orchestrator.adapters.fake import FakeAdapter
from ai_orchestrator.errors import ApprovalRequiredError, ConflictError, NoEligibleResourceError

from .helpers import build_service, fake_instance, fake_resource


def _succeed(tmp_path: Path, **endpoint):
    return build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(endpoint=endpoint or {"output": "three bullets"})],
    )


def _states(service) -> dict[str, dict]:
    return {
        instance["id"]: instance["state"]
        for resource in service.list_resources()
        for instance in resource["instances"]
    }


def _seconds_until(timestamp: str) -> float:
    until = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return (until - datetime.now(timezone.utc)).total_seconds()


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
    state = _states(service)["fake-api:default"]
    assert state["status"] == "cooldown"
    assert state["last_error_class"] == "rate_limited"
    assert state["consecutive_failures"] == 1
    assert state["cooldown_until"]


def test_safe_event_redacts_and_bounds_without_import_error(tmp_path: Path) -> None:
    adapter = FakeAdapter(fake_resource(), fake_instance(endpoint={}))
    _, encoded = adapter.safe_event(
        "test.event", {"secret": f"sk-{'a' * 32}", "note": "ok"}, 65_536
    )
    assert "sk-aaaaaaaa" not in encoded
    assert "[REDACTED]" in encoded

    _, bounded = adapter.safe_event("test.event", {"blob": "x" * 2_000}, 200)
    assert len(bounded.encode("utf-8")) <= 200
    assert "truncated" in bounded


def test_empty_output_is_never_succeeded(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path, output="   ")
    plan = service.plan_task("Summarize the README")
    record = service.get_execution(service.execute_task(plan["id"], "exec-1")["execution"]["id"])

    assert record["execution"]["state"] == "needs_review"
    statuses = {item["check"]: item["status"] for item in record["verification"]}
    assert statuses["output_nonempty"] == "failed"
    assert record["attempts"][0]["state"] == "needs_review"


def test_missing_finish_reason_is_never_succeeded(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path, output="plausible answer", finish_reason_missing=True)
    plan = service.plan_task("Summarize the README")
    record = service.get_execution(service.execute_task(plan["id"], "exec-1")["execution"]["id"])

    assert record["execution"]["state"] == "needs_review"
    statuses = {item["check"]: item["status"] for item in record["verification"]}
    assert statuses["provider_completed"] == "failed"


def test_rate_limited_account_rotates_to_next_ranked_instance(tmp_path: Path) -> None:
    service, pool = build_service(
        tmp_path,
        [fake_resource("a"), fake_resource("b")],
        [
            fake_instance("a", endpoint={"fail_with": "rate_limited"}),
            fake_instance("b", endpoint={"output": "fallback answer"}),
        ],
    )
    plan = service.plan_task("Summarize the README")
    assert plan["chosen"]["provider_instance_id"] == "a:default"

    record = service.get_execution(service.execute_task(plan["id"], "exec-1")["execution"]["id"])

    assert record["execution"]["state"] == "succeeded"
    assert record["execution"]["provider_instance_id"] == "b:default"
    assert [attempt["state"] for attempt in record["attempts"]] == ["failed", "succeeded"]
    assert pool.calls("a:default") == 1
    assert pool.calls("b:default") == 1
    states = _states(service)
    assert states["a:default"]["status"] == "cooldown"
    assert states["a:default"]["last_error_class"] == "rate_limited"
    assert states["b:default"]["status"] == "healthy"


def test_retry_after_controls_cooldown_window(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path)
    status, until = service.registry.failure_policy(
        "fake-api:default", "rate_limited", {"retry_after": "30"}
    )
    assert status == "cooldown"
    assert until is not None
    assert 25 <= _seconds_until(until) <= 35


def test_missing_retry_after_backs_off_exponentially(tmp_path: Path) -> None:
    service, _ = _succeed(tmp_path)
    instance_id = "fake-api:default"
    for base in (60, 300, 1800):
        status, until = service.registry.failure_policy(instance_id, "rate_limited", {})
        assert status == "cooldown"
        assert until is not None
        assert base * 0.95 <= _seconds_until(until) <= base * 1.25
        service.registry.record_health(
            instance_id, status, error_class="rate_limited", cooldown_until=until
        )


def test_quota_exhausted_disables_account_and_excludes_next_plan(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(endpoint={"fail_with": "quota_exhausted"})],
    )
    plan = service.plan_task("Summarize the README")
    record = service.get_execution(service.execute_task(plan["id"], "exec-1")["execution"]["id"])

    assert record["execution"]["state"] == "failed"
    assert record["execution"]["error"]["error_class"] == "quota_exhausted"
    assert _states(service)["fake-api:default"]["status"] == "disabled"
    with pytest.raises(NoEligibleResourceError):
        service.plan_task("Try again")


def test_expired_cooldown_is_eligible_again(tmp_path: Path) -> None:
    service, pool = _succeed(tmp_path)
    past = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    service.registry.record_health(
        "fake-api:default", "cooldown", error_class="rate_limited", cooldown_until=past
    )

    plan = service.plan_task("Summarize the README")
    result = service.execute_task(plan["id"], "exec-1")

    assert result["execution"]["state"] == "succeeded"
    assert pool.calls("fake-api:default") == 1


def test_all_candidates_failing_stops_at_global_attempt_bound(tmp_path: Path) -> None:
    resources = [fake_resource(name) for name in ("a", "b", "c", "d")]
    instances = [
        fake_instance(resource["id"], endpoint={"fail_with": "rate_limited"})
        for resource in resources
    ]
    service, pool = build_service(tmp_path, resources, instances)
    plan = service.plan_task("Summarize the README")
    record = service.get_execution(service.execute_task(plan["id"], "exec-1")["execution"]["id"])

    assert record["execution"]["state"] == "failed"
    assert len(record["attempts"]) == plan["limits"]["max_attempts"] == 3
    assert record["outbox"]["attempts"] == 3
    assert [pool.calls(f"{name}:default") for name in ("a", "b", "c", "d")] == [1, 1, 1, 0]


def test_plan_exposes_ranked_fallbacks_and_attempt_limits(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("a", tier=1), fake_resource("b", tier=2), fake_resource("c", tier=3)],
        [fake_instance("a"), fake_instance("b"), fake_instance("c")],
    )
    plan = service.plan_task("Summarize the README")

    assert [item["provider_instance_id"] for item in plan["ranked_candidates"]] == [
        "a:default",
        "b:default",
        "c:default",
    ]
    assert plan["fallback_candidates"] == ["b:default", "c:default"]
    assert plan["limits"] == {"max_attempts": 3, "hard_ceiling": 5}


def test_configured_attempt_bound_is_used(tmp_path: Path) -> None:
    resources = [fake_resource(name) for name in ("a", "b", "c")]
    instances = [
        fake_instance(resource["id"], endpoint={"fail_with": "rate_limited"})
        for resource in resources
    ]
    service, pool = build_service(
        tmp_path,
        resources,
        instances,
        extra="[limits]\nmax_attempts = 2\nhard_ceiling = 5\n",
    )
    plan = service.plan_task("Summarize the README")
    record = service.get_execution(service.execute_task(plan["id"], "exec-1")["execution"]["id"])

    assert plan["limits"] == {"max_attempts": 2, "hard_ceiling": 5}
    assert len(record["attempts"]) == 2
    assert [pool.calls(f"{name}:default") for name in ("a", "b", "c")] == [1, 1, 0]


def test_configured_cooldown_steps_are_used(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance()],
        extra="[failure_policy]\ncooldown_seconds = [5, 10]\njitter_max = 0.0\n",
    )
    status, until = service.registry.failure_policy("fake-api:default", "rate_limited", {})

    assert status == "cooldown"
    assert until is not None
    assert 4 <= _seconds_until(until) <= 6


def test_julia_ranking_source_falls_back_without_julia_installed(tmp_path: Path) -> None:
    service, pool = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance()],
        extra='[routing]\nranking_source = "julia"\n',
    )
    plan = service.plan_task("Summarize the README")
    result = service.execute_task(plan["id"], "exec-1")

    assert plan["ranking"] == {
        "configured_source": "julia",
        "used_source": "deterministic",
        "fallback": True,
    }
    assert result["execution"]["state"] == "succeeded"
    assert pool.calls("fake-api:default") == 1


def test_quota_can_be_configured_not_to_disable_account(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(endpoint={"fail_with": "quota_exhausted"})],
        extra="[failure_policy]\nquota_disables_account = false\n",
    )
    plan = service.plan_task("Summarize the README")
    service.execute_task(plan["id"], "exec-1")

    assert _states(service)["fake-api:default"]["status"] == "degraded"
    # A degraded account stays eligible, so a new plan is still possible.
    assert service.plan_task("Try again")["chosen"]["provider_instance_id"] == "fake-api:default"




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
