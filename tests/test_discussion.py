from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai_orchestrator.adapters.fake import FakePool
from ai_orchestrator.config import load_config
from ai_orchestrator.db import Database
from ai_orchestrator.discussion import DiscussionTable
from ai_orchestrator.errors import NotFoundError
from ai_orchestrator.registry import Registry

from .helpers import fake_instance, fake_resource, write_config


def _table(tmp_path: Path, resources, instances, **kwargs) -> tuple[DiscussionTable, FakePool]:
    pool = FakePool()
    config_path = write_config(tmp_path / "config.toml", resources, instances, **kwargs)
    config = load_config(config_path)
    db = Database(config.db_path)
    db.initialize()
    registry = Registry(db, config)
    registry.sync_declared()
    return DiscussionTable(db, config, registry, adapter_factory=pool.factory), pool


def _two_instance_table(
    tmp_path: Path,
    first_output: str = "position A",
    second_output: str = "position B",
) -> tuple[DiscussionTable, FakePool]:
    return _table(
        tmp_path,
        [fake_resource("fake-api")],
        [
            fake_instance("fake-api", "fake-api:a", endpoint={"output": first_output}),
            fake_instance("fake-api", "fake-api:b", endpoint={"output": second_output}),
        ],
    )


def test_create_get_and_list(tmp_path: Path) -> None:
    table, _ = _two_instance_table(tmp_path)

    created = table.create(
        "Choose the storage layer",
        [
            {"role": "architect", "provider_instance_id": "fake-api:a"},
            {
                "role": "cost analyst",
                "provider_instance_id": "fake-api:b",
                "required": False,
                "agent_spec_id": None,
            },
        ],
        phase="step-4",
    )

    assert created["status"] == "pending"
    assert created["topic"] == "Choose the storage layer"
    assert created["phase"] == "step-4"
    assert created["chair_agent_spec_id"] is None
    assert created["proposal"] is None
    assert created["error"] is None
    assert [seat["role"] for seat in created["seats"]] == ["architect", "cost analyst"]
    assert [seat["required"] for seat in created["seats"]] == [True, False]
    assert all(seat["status"] == "pending" for seat in created["seats"])
    assert all(seat["response"] is None and seat["error"] is None for seat in created["seats"])
    assert created["messages"] == []
    assert set(created["seats"][0]) == {
        "id",
        "role",
        "provider_instance_id",
        "required",
        "status",
        "response",
        "error",
    }

    fetched = table.get(created["id"])
    assert fetched == created

    listed = table.list()
    assert [item["id"] for item in listed] == [created["id"]]
    assert listed[0]["status"] == "pending"
    assert listed[0]["topic"] == "Choose the storage layer"


def test_two_seat_run_records_messages_and_chair_proposal(tmp_path: Path) -> None:
    table, pool = _two_instance_table(tmp_path)
    created = table.create(
        "Choose the storage layer",
        [
            {"role": "architect", "provider_instance_id": "fake-api:a"},
            {"role": "security reviewer", "provider_instance_id": "fake-api:b"},
        ],
    )

    result = table.run(created["id"])

    assert result["status"] == "completed"
    assert result["error"] is None
    assert [seat["status"] for seat in result["seats"]] == ["completed", "completed"]
    assert [seat["response"]["output"] for seat in result["seats"]] == [
        "position A",
        "position B",
    ]
    # The chair is the last successful seat when no role names one.
    roles = [message["role"] for message in result["messages"]]
    assert roles == ["seat", "seat", "chair"]
    chair_message = result["messages"][-1]
    assert chair_message["seat_id"] == result["seats"][-1]["id"]
    assert chair_message["content"] == "position B"
    assert chair_message["evidence"]["provider_instance_id"] == "fake-api:b"

    # Non-JSON chair output falls back to the structured shell.
    assert result["proposal"]["summary"] == "position B"
    assert result["proposal"]["claims"] == []
    assert result["proposal"]["dissent"] == []
    assert result["proposal"]["evidence"] == []
    assert len(result["proposal"]["seat_responses"]) == 2
    assert result["proposal"]["seat_responses"][0]["response"] == "position A"

    # Each seat answered once; the chair seat answered a second time for synthesis.
    assert pool.calls("fake-api:a") == 1
    assert pool.calls("fake-api:b") == 2


def test_role_named_chair_is_preferred_for_synthesis(tmp_path: Path) -> None:
    table, pool = _two_instance_table(tmp_path)
    created = table.create(
        "Choose the storage layer",
        [
            {"role": "chair/synthesizer", "provider_instance_id": "fake-api:a"},
            {"role": "security reviewer", "provider_instance_id": "fake-api:b"},
        ],
    )

    result = table.run(created["id"])

    assert result["status"] == "completed"
    assert result["messages"][-1]["role"] == "chair"
    assert result["messages"][-1]["seat_id"] == result["seats"][0]["id"]
    assert result["messages"][-1]["content"] == "position A"
    assert pool.calls("fake-api:a") == 2
    assert pool.calls("fake-api:b") == 1


def test_optional_seat_failure_is_recorded_but_tolerated(tmp_path: Path) -> None:
    table, pool = _table(
        tmp_path,
        [fake_resource("fake-api")],
        [
            fake_instance("fake-api", "fake-api:ok", endpoint={"output": "ok position"}),
            fake_instance(
                "fake-api", "fake-api:bad", endpoint={"fail_with": "provider_error"}
            ),
        ],
    )
    created = table.create(
        "Choose the storage layer",
        [
            {"role": "architect", "provider_instance_id": "fake-api:ok"},
            {
                "role": "cost analyst",
                "provider_instance_id": "fake-api:bad",
                "required": False,
            },
        ],
    )

    result = table.run(created["id"])

    assert result["status"] == "completed"
    assert result["error"] is None
    assert [seat["status"] for seat in result["seats"]] == ["completed", "failed"]
    failed = result["seats"][1]
    assert failed["response"] is None
    assert failed["error"]["error_class"] == "provider_error"
    assert "fake failure" in failed["error"]["message"]

    chair_message = result["messages"][-1]
    assert chair_message["role"] == "chair"
    assert chair_message["content"] == "ok position"
    assert result["proposal"]["summary"] == "ok position"
    assert result["proposal"]["seat_responses"][1]["error"] is not None
    assert pool.calls("fake-api:bad") == 1


def test_required_seat_failure_fails_discussion_without_chair(tmp_path: Path) -> None:
    table, _ = _table(
        tmp_path,
        [fake_resource("fake-api")],
        [
            fake_instance(
                "fake-api", "fake-api:bad", endpoint={"fail_with": "provider_error"}
            ),
            fake_instance("fake-api", "fake-api:ok", endpoint={"output": "ok position"}),
        ],
    )
    created = table.create(
        "Choose the storage layer",
        [
            {"role": "architect", "provider_instance_id": "fake-api:bad"},
            {
                "role": "cost analyst",
                "provider_instance_id": "fake-api:ok",
                "required": False,
            },
        ],
    )

    result = table.run(created["id"])

    assert result["status"] == "failed"
    assert result["proposal"] is None
    assert result["error"]["error_class"] == "discussion_failed"
    assert result["seats"][0]["status"] == "failed"
    assert result["seats"][1]["status"] == "completed"
    assert [message["role"] for message in result["messages"]] == ["seat", "seat"]
    assert table.list()[0]["status"] == "failed"


def test_json_chair_output_is_parsed_into_proposal(tmp_path: Path) -> None:
    proposal = {
        "summary": "Use SQLite with WAL.",
        "claims": [{"claim": "WAL keeps reads fast", "seat": "architect"}],
        "dissent": ["Browser seats want a dedicated profile."],
        "evidence": ["specs/v2-architecture.md §1.4"],
    }
    table, _ = _table(
        tmp_path,
        [fake_resource("fake-api")],
        [fake_instance("fake-api", "fake-api:chair", endpoint={"output": json.dumps(proposal)})],
    )
    created = table.create(
        "Choose the storage layer",
        [{"role": "chair/synthesizer", "provider_instance_id": "fake-api:chair"}],
    )

    result = table.run(created["id"])

    assert result["status"] == "completed"
    assert result["proposal"] == proposal
    assert result["messages"][-1]["role"] == "chair"
    assert result["messages"][-1]["content"] == json.dumps(proposal)
    assert result["messages"][-1]["evidence"]["parsed"] is True


def test_seat_prompt_carries_role_topic_and_no_invented_evidence_rule(tmp_path: Path) -> None:
    table, _ = _table(
        tmp_path,
        [fake_resource("fake-api")],
        [fake_instance("fake-api", "fake-api:a")],
    )
    created = table.create(
        "Choose the storage layer",
        [{"role": "architect", "provider_instance_id": "fake-api:a"}],
    )

    result = table.run(created["id"])

    seat_message = result["messages"][0]
    assert seat_message["role"] == "seat"
    assert "architect" in seat_message["content"]
    assert "Choose the storage layer" in seat_message["content"]
    assert "Do not invent evidence" in seat_message["content"]


def test_secrets_in_seat_output_are_redacted_before_persistence(tmp_path: Path) -> None:
    table, _ = _table(
        tmp_path,
        [fake_resource("fake-api")],
        [
            fake_instance(
                "fake-api",
                "fake-api:a",
                endpoint={"output": "answer", "secret_leak": True},
            )
        ],
    )
    created = table.create(
        "Choose the storage layer",
        [{"role": "architect", "provider_instance_id": "fake-api:a"}],
    )

    result = table.run(created["id"])

    assert "[REDACTED]" in result["messages"][0]["content"]
    assert "[REDACTED]" in result["proposal"]["summary"]
    assert "sk-aaaaaaaa" not in result["messages"][0]["content"]
    persisted = b"".join(
        path.read_bytes() for path in table.db.path.parent.glob("orchestrator.db*")
    )
    assert b"sk-aaaaaaaa" not in persisted


def test_unknown_discussion_raises_not_found(tmp_path: Path) -> None:
    table, _ = _two_instance_table(tmp_path)

    with pytest.raises(NotFoundError):
        table.get("disc_missing")
    with pytest.raises(NotFoundError):
        table.run("disc_missing")
