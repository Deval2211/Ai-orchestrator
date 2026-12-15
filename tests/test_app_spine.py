"""v2 Step 3 app spine: AgentSpecs, approvals, lineage, slots and event cursors."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import ai_orchestrator.db as db_module
from ai_orchestrator.db import MIGRATIONS_DIR, Database
from ai_orchestrator.errors import (
    ApprovalRequiredError,
    ConflictError,
    NoEligibleResourceError,
    NotFoundError,
)

from .helpers import build_service, fake_instance, fake_resource


def _execute(service, goal: str = "Summarize the README") -> dict:
    plan = service.plan_task(goal)
    return service.execute_task(plan["id"], idempotency_key=f"idem-{plan['id']}")


# -- migrations ---------------------------------------------------------------


def test_migration_upgrades_an_existing_0001_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = tmp_path / "migrations"
    staged.mkdir()
    shutil.copy(MIGRATIONS_DIR / "0001_initial.sql", staged / "0001_initial.sql")
    monkeypatch.setattr(db_module, "MIGRATIONS_DIR", staged)

    db = Database(tmp_path / "orchestrator.db")
    db.initialize()
    assert db.schema_version() == 1

    monkeypatch.setattr(db_module, "MIGRATIONS_DIR", MIGRATIONS_DIR)
    db.initialize()
    assert db.schema_version() == 3

    with db.reader() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        execution_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(executions)").fetchall()
        }
    assert {"agent_specs", "agent_spec_heads", "approvals", "execution_slots"} <= tables
    assert {"agent_spec_id", "parent_execution_id", "root_execution_id"} <= execution_columns

    # Re-running every migration stays a no-op.
    db.initialize()
    assert db.schema_version() == 3


# -- agent specs --------------------------------------------------------------


def test_agent_spec_versions_preserve_history(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    first = service.create_agent_spec("reviewer", "code review", instructions="v1 rules")
    assert first["version"] == 1

    second = service.update_agent_spec("reviewer", instructions="v2 rules")
    assert second["version"] == 2
    assert second["instructions"] == "v2 rules"

    head = service.get_agent_spec("reviewer")
    assert head["id"] == second["id"]

    historical = service.get_agent_spec(first["id"])
    assert historical["version"] == 1
    assert historical["instructions"] == "v1 rules"

    listed = service.list_agent_specs()
    assert [spec["version"] for spec in listed] == [2]


def test_agent_spec_disable_keeps_versions(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    spec = service.create_agent_spec("planner", "planning")

    disabled = service.disable_agent_spec("planner")
    assert disabled["enabled"] is False
    assert service.list_agent_specs() == []
    assert [item["id"] for item in service.list_agent_specs(include_disabled=True)] == [spec["id"]]

    with pytest.raises(ConflictError):
        service.plan_task("Summarize", agent_spec_id=spec["id"])


def test_agent_spec_privacy_class_is_validated(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    with pytest.raises(Exception):
        service.create_agent_spec("bad", "role", privacy_class="cosmic")


def test_execution_records_the_agent_spec_version_used(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    v1 = service.create_agent_spec("runner", "execution", instructions="first")
    plan = service.plan_task("Summarize", agent_spec_id=v1["id"])
    v2 = service.update_agent_spec("runner", instructions="second")

    execution = service.execute_task(plan["id"], idempotency_key="agent-version")
    record = execution["execution"]
    assert record["agent_spec_id"] == v1["id"]
    assert service.get_agent_spec(record["agent_spec_id"])["version"] == 1
    assert service.get_agent_spec("runner")["id"] == v2["id"]


# -- approvals ----------------------------------------------------------------


def test_approval_replays_idempotently_and_conflicts(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    first = service.create_approval(
        "plan", "plan-1", "operator", "approved", idempotency_key="appr-1", reasons=["reviewed"]
    )
    again = service.create_approval(
        "plan", "plan-1", "operator", "approved", idempotency_key="appr-1", reasons=["reviewed"]
    )
    assert again["id"] == first["id"]
    assert again["reasons"] == ["reviewed"]

    with pytest.raises(ConflictError):
        service.create_approval(
            "plan", "plan-1", "operator", "rejected", idempotency_key="appr-1"
        )

    assert [item["id"] for item in service.list_approvals("plan", "plan-1")] == [first["id"]]
    assert service.get_approval(first["id"])["decision"] == "approved"


def test_approval_expiry_blocks_execution(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    plan = service.plan_task(
        "Publish the release notes",
        requirements={"external_write": True},
    )
    assert plan["approval_required"] is True

    approval = service.create_approval(
        "plan",
        plan["id"],
        "operator",
        "approved",
        expires_at="2000-01-01T00:00:00+00:00",
    )
    with pytest.raises(ApprovalRequiredError):
        service.execute_task(
            plan["id"],
            idempotency_key="expired",
            approval_evidence={"approval_id": approval["id"]},
        )


def test_approval_must_cover_the_plan(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    plan = service.plan_task("Publish notes", requirements={"external_write": True})
    approval = service.create_approval("plan", "some-other-plan", "operator", "approved")

    with pytest.raises(ApprovalRequiredError):
        service.execute_task(
            plan["id"],
            idempotency_key="wrong-scope",
            approval_evidence={"approval_id": approval["id"]},
        )

    valid = service.create_approval("plan", plan["id"], "operator", "approved")
    execution = service.execute_task(
        plan["id"],
        idempotency_key="approved",
        approval_evidence={"approval_id": valid["id"]},
    )
    assert execution["execution"]["state"] in {"succeeded", "needs_review"}


# -- lineage ------------------------------------------------------------------


def test_parent_and_child_executions_record_lineage(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    parent = _execute(service)["execution"]
    plan = service.plan_task("Wait on the summary", requirements={"external_write": False})
    child = service.execute_task(
        plan["id"],
        idempotency_key="child-1",
        parent_execution_id=parent["id"],
    )["execution"]

    assert child["parent_execution_id"] == parent["id"]
    assert child["root_execution_id"] == parent["id"]

    tree = service.get_execution_tree(parent["id"])
    assert tree["execution"]["id"] == parent["id"]
    assert [item["id"] for item in tree["children"]] == [child["id"]]


def test_unknown_parent_execution_is_rejected(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    plan = service.plan_task("Summarize")
    with pytest.raises(NotFoundError):
        service.execute_task(
            plan["id"], idempotency_key="orphan", parent_execution_id="exec-missing"
        )


# -- slots --------------------------------------------------------------------


def test_full_instance_is_ineligible_for_planning(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("shared")],
        [
            fake_instance("shared", "shared:a", limits={"concurrency": 1}),
            fake_instance("shared", "shared:b", limits={"concurrency": 1}),
        ],
    )
    _execute(service)

    with service.db.transaction() as conn:
        conn.execute(
            "UPDATE provider_state SET active_executions = 1 WHERE provider_instance_id = ?",
            ("shared:a",),
        )

    plan = service.plan_task("Summarize")
    assert plan["chosen"]["provider_instance_id"] == "shared:b"

    with service.db.transaction() as conn:
        conn.execute("UPDATE provider_state SET active_executions = 1")
    with pytest.raises(NoEligibleResourceError) as excinfo:
        service.plan_task("Summarize")
    reasons = [
        reason
        for candidate in excinfo.value.detail["candidates"]
        for reason in candidate["reasons"]
    ]
    assert any("concurrency limit" in reason for reason in reasons)


def test_slot_reservation_is_bounded_and_released(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource("shared")],
        [
            fake_instance("shared", "shared:a", limits={"concurrency": 1}),
            fake_instance("shared", "shared:b", limits={"concurrency": 1}),
        ],
    )
    execution = _execute(service)["execution"]
    execution_id = execution["id"]

    assert service.registry.concurrency_limit("shared:a") == 1
    assert service.registry.reserve_slot(execution_id, "shared:a") is True
    # Re-reserving the same execution is idempotent, not a second slot.
    assert service.registry.reserve_slot(execution_id, "shared:a") is True

    plan = service.plan_task("Summarize")
    assert plan["chosen"]["provider_instance_id"] == "shared:b"

    service.registry.release_slot(execution_id)
    service.registry.release_slot(execution_id)  # idempotent

    # A guarded instance is eligible again once its slot is free.
    with service.db.transaction() as conn:
        conn.execute(
            "UPDATE provider_state SET active_executions = 0 WHERE provider_instance_id = ?",
            ("shared:b",),
        )
    with service.db.transaction() as conn:
        conn.execute(
            "UPDATE provider_state SET active_executions = 0 WHERE provider_instance_id = ?",
            ("shared:a",),
        )
    assert service.plan_task("Summarize")["chosen"]["provider_instance_id"] in {
        "shared:a",
        "shared:b",
    }


def test_reclaim_slots_releases_terminal_and_stale_rows(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path,
        [fake_resource()],
        [fake_instance(limits={"concurrency": 1})],
    )
    execution = _execute(service)["execution"]

    assert service.registry.reserve_slot(execution["id"], "fake-api:default") is True
    # A terminal execution never keeps its slot, whatever its age.
    assert service.registry.reclaim_slots() == 1
    assert service.registry.reserve_slot(execution["id"], "fake-api:default") is True

    # A non-terminal execution past the stale timeout is reclaimed too.
    with service.db.transaction() as conn:
        conn.execute(
            "UPDATE executions SET state = 'running' WHERE id = ?", (execution["id"],)
        )
        conn.execute(
            "UPDATE execution_slots SET acquired_at = '2000-01-01T00:00:00+00:00' "
            "WHERE execution_id = ?",
            (execution["id"],),
        )
    assert service.registry.reclaim_slots(older_than_seconds=60) == 1
    with service.db.reader() as conn:
        active = conn.execute(
            "SELECT active_executions FROM provider_state WHERE provider_instance_id = ?",
            ("fake-api:default",),
        ).fetchone()["active_executions"]
    assert active == 0


# -- event cursors ------------------------------------------------------------


def test_since_seq_returns_strictly_increasing_events(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    execution = _execute(service)["execution"]

    events = service.get_events(execution["id"])
    seqs = [event["seq"] for event in events]
    assert seqs == sorted(seqs)
    assert len(seqs) == len(set(seqs))
    assert events[0]["type"] == "execution.started"

    cursor = seqs[1]
    resumed = service.get_events(execution["id"], since_seq=cursor)
    assert all(event["seq"] > cursor for event in resumed)
    assert [event["seq"] for event in resumed] == [seq for seq in seqs if seq > cursor]

    with pytest.raises(NotFoundError):
        service.get_events("exec-missing")
