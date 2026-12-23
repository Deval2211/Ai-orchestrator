"""Phase 5/6 leaf modules: tasks, usage, loaders, handoff, safety, env, transport."""

from __future__ import annotations

import subprocess

import pytest

from ai_orchestrator.catalog.loader import load_free_tiers, load_model_prices
from ai_orchestrator.credentials.env import build_instance_env
from ai_orchestrator.handoff.bundle import build_handoff_bundle
from ai_orchestrator.store.db import Database
from ai_orchestrator.tasks.store import STATUSES, TaskStore
from ai_orchestrator.transport.local import LocalTransport
from ai_orchestrator.usage.ledger import record_usage, totals_by_instance
from ai_orchestrator.watch.loader import load_detection_manifests
from ai_orchestrator.workspaces.safety import check_worktree_safe


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "orchestrator.db")
    database.initialize()
    with database.transaction() as conn:
        conn.execute(
            "INSERT INTO resources (id, type, adapter, updated_at) VALUES (?, ?, ?, ?)",
            ("r1", "llm_api", "fake", "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO provider_instances (id, resource_id, updated_at) VALUES (?, ?, ?)",
            ("inst1", "r1", "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO provider_instances (id, resource_id, updated_at) VALUES (?, ?, ?)",
            ("inst2", "r1", "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO plans (id, idempotency_key, request_hash, goal, plan_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("p1", "k1", "h1", "do the thing", '{}', "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO executions (id, plan_id, idempotency_key, request_hash, state, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("e1", "p1", "k1", "h1", "succeeded", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
    return database


def test_task_transitions_and_idempotency(db):
    store = TaskStore(db)
    task = store.create("ship it", assignee="alice", links={"plan": "p1"})
    assert task["status"] == "todo"
    assert task["links"] == {"plan": "p1"}
    assert store.get(task["id"]) == task

    assert store.update_status(task["id"], "in_progress")["status"] == "in_progress"
    assert store.request_review(task["id"])["status"] == "review"
    review = store.request_review(task["id"])
    assert review["status"] == "review"
    assert review["updated_at"] == store.get(task["id"])["updated_at"]

    assert store.request_changes(task["id"])["status"] == "changes_requested"
    assert store.request_review(task["id"])["status"] == "review"
    done = store.complete(task["id"])
    assert done["status"] == "done"
    assert store.complete(task["id"]) == done
    assert [t["id"] for t in store.list(status="done")] == [task["id"]]
    assert len(STATUSES) == 6

    with pytest.raises(ValueError):
        store.update_status(task["id"], "bogus")


def test_usage_totals_keep_unknowns_unknown(db):
    record_usage(db, "e1", "inst1", "m1", {"prompt_tokens": 10, "completion_tokens": 5}, cost=0.25)
    record_usage(db, "e1", "inst1", "m2", {"prompt_tokens": 20, "completion_tokens": 10}, cost=0.5)
    record_usage(db, "e1", "inst1", "m3", {})
    totals = totals_by_instance(db)["inst1"]
    assert totals["records"] == 3
    assert totals["unknown_records"] == 1
    assert totals["prompt_tokens"] == 30
    assert totals["completion_tokens"] == 15
    assert totals["total_tokens"] == 45
    assert totals["cost_usd"] == pytest.approx(0.75)

    record_usage(db, None, "inst2", None, {})
    assert totals_by_instance(db)["inst2"]["total_tokens"] is None


def test_catalog_and_watch_loaders():
    tiers = load_free_tiers()
    assert tiers["observed_at"] == "2026-11-24"
    assert tiers["source"].endswith("catalog/data/FREE_TIERS.md")
    prices = load_model_prices()
    assert prices["observed_at"] is None
    assert prices["model_count"] > 0
    assert prices["source"].endswith("usage/data/model_prices.json")

    manifests = load_detection_manifests()
    assert len(manifests) == 22
    assert all("index.toml" not in item["path"] for item in manifests)
    assert all({"name", "path", "data"} <= set(item) for item in manifests)
    assert any(item["name"] == "claude" and item["data"]["id"] == "claude" for item in manifests)


def test_handoff_redaction_and_lineage():
    record = {
        "execution": {
            "id": "e1",
            "plan_id": "p1",
            "parent_execution_id": "e0",
            "root_execution_id": "e0",
            "provider_instance_id": "inst1",
            "result": "token=sk-abcdefghijklmnopqrstuvwxyz done",
        },
        "plan": {"goal": "ship it"},
        "verification": [{"check": "no_secret_leak", "status": "passed", "evidence": {}}],
    }
    bundle = build_handoff_bundle(record, omitted={"history": "truncated"})
    assert bundle["execution_id"] == "e1"
    assert bundle["parent_execution_id"] == "e0"
    assert bundle["goal"] == "ship it"
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in bundle["result_preview"]
    assert bundle["verification"]["state"] == "succeeded"
    assert bundle["omitted_context"] == {"history": "truncated"}

    with pytest.raises(ValueError, match="secret patterns"):
        build_handoff_bundle(record, omitted={"secret_refs": "sk-abcdefghijklmnopqrstuvwxyz"})


def test_worktree_safety(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@e",
         "commit", "--allow-empty", "-m", "init", "-q"],
        check=True,
    )
    assert check_worktree_safe(repo) == (True, [])

    (repo / "dirty.txt").write_text("x", encoding="utf-8")
    safe, reasons = check_worktree_safe(repo)
    assert not safe and any("dirty" in r for r in reasons)

    (repo / "dirty.txt").unlink()
    (repo / ".git" / "index.lock").write_text("", encoding="utf-8")
    safe, reasons = check_worktree_safe(repo)
    assert not safe and any("index.lock" in r for r in reasons)

    (repo / ".git" / "index.lock").unlink()
    (repo / ".git" / "modules" / "sub").mkdir(parents=True)
    safe, reasons = check_worktree_safe(repo)
    assert not safe and any("submodule" in r for r in reasons)

    assert check_worktree_safe(tmp_path / "missing")[0] is False


def test_instance_env_strips_ambient_credentials():
    config = {
        "environment": {"CUSTOM_FLAG": "1"},
        "auth": {"secret_refs": ["env:OPENAI_API_KEY"]},
    }
    env = build_instance_env(
        {
            "PATH": "/usr/bin",
            "AWS_SECRET_ACCESS_KEY": "ambient-aws",
            "OPENAI_API_KEY": "ambient-openai",
            "GITHUB_TOKEN": "ambient-gh",
            "CUSTOM_FLAG": "0",
        },
        config,
        {"env:OPENAI_API_KEY": "declared-openai", "GCP_API_KEY": "undeclared"},
    )
    assert env["PATH"] == "/usr/bin"
    assert env["OPENAI_API_KEY"] == "declared-openai"
    assert env["CUSTOM_FLAG"] == "1"
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "GITHUB_TOKEN" not in env
    assert "GCP_API_KEY" not in env


def test_local_transport_runs_command():
    result = LocalTransport().run(["python3", "-c", "print('ok')"], timeout=5)
    assert result["returncode"] == 0
    assert result["stdout"].strip() == "ok"
