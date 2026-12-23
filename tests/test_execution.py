from __future__ import annotations

from pathlib import Path

from ai_orchestrator.adapters.fake import FakePool
from ai_orchestrator.config.schema import load_config
from ai_orchestrator.service import Service


def make_config(tmp_path, *instances, extra=""):
    resources = []
    provider_instances = []
    for inst in instances:
        rid = inst["resource_id"]
        if rid not in [r["id"] for r in resources]:
            resources.append({"id": rid, "type": "llm_api", "adapter": "fake", "enabled": True, "selection": inst.get("selection", {"strength_tier": 1, "cost_tier": "free"}), "capabilities": {"domains": ["general"]}, "privacy": {"confidentiality": "suitable"}})
        endpoint = {"output": inst.get("output", f"ok from {inst['id']}")}
        for k in ("fail_with", "retry_after", "reset_at", "finish_reason_missing", "secret_leak", "native_request_id"):
            if k in inst:
                endpoint[k] = inst[k]
        provider_instances.append({"id": inst["id"], "resource_id": rid, "enabled": True, "auth": {"secret_refs": []}, "endpoint": endpoint, "limits": {"concurrency": inst.get("concurrency", 1)}})

    # build toml manually
    lines = [
        "[orchestrator]",
        f'db_path = "{tmp_path / "db.sqlite"}"',
        f'artifact_dir = "{tmp_path / "artifacts"}"',
        "",
        "[limits]",
        "max_attempts = 3",
        "hard_ceiling = 5",
        "",
        "[failure_policy]",
        "cooldown_seconds = [60, 300, 1800]",
        "jitter_max = 0.0",
        "quota_disables_account = true",
        "",
        "[routing]",
        'ranking_source = "deterministic"',
        "",
    ]
    for r in resources:
        lines += ["[[resources]]", f'id = "{r["id"]}"', f'type = "{r["type"]}"', f'adapter = "{r["adapter"]}"', "enabled = true", ""]
        lines += ["[resources.capabilities]", 'domains = ["general"]', ""]
        lines += ["[resources.selection]", f'strength_tier = {r["selection"]["strength_tier"]}', f'cost_tier = "{r["selection"]["cost_tier"]}"', ""]
        lines += ["[resources.privacy]", 'confidentiality = "suitable"', ""]
    for p in provider_instances:
        lines += ["[[provider_instances]]", f'id = "{p["id"]}"', f'resource_id = "{p["resource_id"]}"', "enabled = true", ""]
        lines += ["[provider_instances.auth]", "secret_refs = []", ""]
        lines += ["[provider_instances.endpoint]"]
        for k, v in p["endpoint"].items():
            if isinstance(v, bool):
                lines.append(f"{k} = {'true' if v else 'false'}")
            elif isinstance(v, (int, float)):
                lines.append(f"{k} = {v}")
            else:
                lines.append(f'{k} = "{v}"')
        lines += ["", "[provider_instances.limits]", f'concurrency = {p["limits"]["concurrency"]}', ""]
    lines.append(extra)
    path = tmp_path / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return load_config(path)


def test_successful_execution_writes_attempt_event_artifact(tmp_path):
    cfg = make_config(tmp_path, {"id": "a:1", "resource_id": "a", "output": "hello world"})
    pool = FakePool()
    svc = Service(cfg, adapter_factory=pool.factory)
    plan = svc.plan_task("say hello")
    out = svc.execute_task(plan["id"], "exec-1")
    assert out["execution"]["state"] == "succeeded"
    assert out["execution"]["result"]["output_preview"] == "hello world"
    assert out["attempts"][0]["state"] == "succeeded"
    assert any(e["type"] == "execution.completed" for e in out["events"])
    assert out["verification"][0]["status"] == "passed"
    assert pool.calls("a:1") == 1


def test_idempotent_execute_reuses_execution(tmp_path):
    cfg = make_config(tmp_path, {"id": "a:1", "resource_id": "a", "output": "hello world"})
    pool = FakePool()
    svc = Service(cfg, adapter_factory=pool.factory)
    plan = svc.plan_task("say hello")
    first = svc.execute_task(plan["id"], "same-key")
    second = svc.execute_task(plan["id"], "same-key")
    assert first["execution"]["id"] == second["execution"]["id"]
    assert pool.calls("a:1") == 1


def test_rotation_429_then_success_on_b(tmp_path):
    cfg = make_config(
        tmp_path,
        {"id": "a:1", "resource_id": "a", "fail_with": "rate_limited", "selection": {"strength_tier": 1, "cost_tier": "free"}},
        {"id": "b:1", "resource_id": "b", "output": "from b", "selection": {"strength_tier": 2, "cost_tier": "free"}},
    )
    pool = FakePool()
    svc = Service(cfg, adapter_factory=pool.factory)
    plan = svc.plan_task("do work")
    out = svc.execute_task(plan["id"], "exec-rot")
    assert out["execution"]["state"] == "succeeded"
    assert out["execution"]["provider_instance_id"] == "b:1"
    assert len(out["attempts"]) == 2
    assert out["attempts"][0]["state"] == "failed"
    assert out["attempts"][1]["state"] == "succeeded"
    assert pool.calls("a:1") == 1
    assert pool.calls("b:1") == 1
    # A in cooldown
    resources = {r["id"]: r for r in svc.list_resources()}
    a_state = resources["a"]["instances"][0]["state"]
    assert a_state["status"] == "cooldown"
    assert a_state["last_error_class"] == "rate_limited"


def test_quota_402_disables_account(tmp_path):
    cfg = make_config(
        tmp_path,
        {"id": "a:1", "resource_id": "a", "fail_with": "quota_exhausted", "selection": {"strength_tier": 1, "cost_tier": "free"}},
        {"id": "b:1", "resource_id": "b", "output": "from b", "selection": {"strength_tier": 2, "cost_tier": "free"}},
    )
    pool = FakePool()
    svc = Service(cfg, adapter_factory=pool.factory)
    plan = svc.plan_task("do work")
    out = svc.execute_task(plan["id"], "exec-quota")
    assert out["execution"]["state"] == "succeeded"
    resources = {r["id"]: r for r in svc.list_resources()}
    a_state = resources["a"]["instances"][0]["state"]
    assert a_state["status"] == "disabled"
    # second plan should not choose disabled A
    plan2 = svc.plan_task("do work again")
    assert plan2["chosen"]["provider_instance_id"] == "b:1"


def test_verification_gate_blocks_secret_leak_and_missing_finish_reason(tmp_path):
    cfg = make_config(
        tmp_path,
        {"id": "a:1", "resource_id": "a", "secret_leak": True, "selection": {"strength_tier": 1, "cost_tier": "free"}},
    )
    pool = FakePool()
    svc = Service(cfg, adapter_factory=pool.factory)
    plan = svc.plan_task("do work")
    out = svc.execute_task(plan["id"], "exec-bad")
    assert out["execution"]["state"] == "needs_review"
    checks = {v["check"]: v["status"] for v in out["verification"]}
    assert checks["no_secret_leak"] == "failed"
    assert out["outbox"]["state"] == "needs_review"

    cfg2 = make_config(
        tmp_path / "b",
        {"id": "a:1", "resource_id": "a", "finish_reason_missing": True},
    )
    svc2 = Service(cfg2, adapter_factory=FakePool().factory)
    plan2 = svc2.plan_task("do work")
    out2 = svc2.execute_task(plan2["id"], "exec-bad2")
    assert out2["execution"]["state"] == "needs_review"
    checks2 = {v["check"]: v["status"] for v in out2["verification"]}
    assert checks2["provider_completed"] == "failed"


def test_attempt_bound_stops_after_max(tmp_path):
    cfg = make_config(
        tmp_path,
        {"id": "a:1", "resource_id": "a", "fail_with": "provider_error", "selection": {"strength_tier": 1, "cost_tier": "free"}},
        {"id": "b:1", "resource_id": "b", "fail_with": "provider_error", "selection": {"strength_tier": 2, "cost_tier": "free"}},
        {"id": "c:1", "resource_id": "c", "fail_with": "provider_error", "selection": {"strength_tier": 3, "cost_tier": "free"}},
        {"id": "d:1", "resource_id": "d", "output": "should not run", "selection": {"strength_tier": 4, "cost_tier": "free"}},
    )
    pool = FakePool()
    svc = Service(cfg, adapter_factory=pool.factory)
    plan = svc.plan_task("do work")
    out = svc.execute_task(plan["id"], "exec-bound")
    assert out["execution"]["state"] == "failed"
    assert len(out["attempts"]) == 3
    assert pool.calls("d:1") == 0
