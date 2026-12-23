"""Regression tests for the relocated SQLite store and migrations."""

from __future__ import annotations

import pytest

from ai_orchestrator.store.db import Database


def test_initialize_is_idempotent_and_applies_all_migrations(tmp_path):
    db = Database(tmp_path / "orchestrator.db")
    db.initialize()
    assert db.schema_version() == 4
    db.initialize()
    assert db.schema_version() == 4
    with db.reader() as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {
        "resources",
        "provider_instances",
        "provider_state",
        "plans",
        "executions",
        "attempts",
        "events",
        "verification_results",
        "outbox",
        "receipts",
        "agent_specs",
        "approvals",
        "execution_slots",
        "discussions",
        "tasks",
        "handoffs",
        "usage",
    } <= tables


def test_transaction_rolls_back_on_error(tmp_path):
    db = Database(tmp_path / "orchestrator.db")
    db.initialize()
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO resources (id, type, adapter, updated_at) VALUES (?, ?, ?, ?)",
                ("r1", "llm_api", "fake", "2026-01-01T00:00:00Z"),
            )
            raise RuntimeError("boom")
    with db.reader() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM resources").fetchone()
    assert row["n"] == 0


def test_foreign_keys_are_enforced(tmp_path):
    db = Database(tmp_path / "orchestrator.db")
    db.initialize()
    with pytest.raises(Exception):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO provider_instances (id, resource_id, updated_at) VALUES (?, ?, ?)",
                ("inst", "missing-resource", "2026-01-01T00:00:00Z"),
            )
