from __future__ import annotations

import asyncio
import json
from pathlib import Path

from ai_orchestrator.mcp_server import build_server

from .helpers import build_service, fake_instance, fake_resource


def _tools(server):
    return asyncio.run(server.list_tools())


def _call(server, name, arguments):
    return asyncio.run(server.call_tool(name, arguments))


def test_mcp_surface_exposes_phase_one_tools(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    server = build_server(service)
    names = {tool.name for tool in _tools(server)}
    assert {
        "plan_task",
        "execute_task",
        "get_execution",
        "list_resources",
        "get_events",
        "get_execution_tree",
        "cancel_execution",
        "record_approval",
        "list_approvals",
        "create_discussion",
        "run_discussion",
        "get_discussion",
        "list_agent_specs",
        "create_agent_spec",
    } <= names


def test_plan_and_execute_through_mcp_tools(tmp_path: Path) -> None:
    service, pool = build_service(tmp_path, [fake_resource()], [fake_instance()])
    server = build_server(service)

    plan_result = _call(server, "plan_task", {"goal": "Summarize the README"})
    assert not plan_result.is_error
    plan_payload = json.loads(plan_result.content[0].text)
    assert plan_payload["ok"] is True
    plan_id = plan_payload["plan"]["id"]

    execution_result = _call(
        server, "execute_task", {"plan_id": plan_id, "idempotency_key": "mcp-1"}
    )
    assert not execution_result.is_error
    execution_payload = json.loads(execution_result.content[0].text)
    assert execution_payload["ok"] is True
    execution_id = execution_payload["execution"]["execution"]["id"]
    assert pool.calls("fake-api:default") == 1

    fetched = _call(server, "get_execution", {"execution_id": execution_id})
    assert not fetched.is_error
    fetched_payload = json.loads(fetched.content[0].text)
    assert fetched_payload["execution"]["execution"]["state"] == "succeeded"

    resources = _call(server, "list_resources", {})
    assert not resources.is_error
    resources_payload = json.loads(resources.content[0].text)
    assert resources_payload["resources"][0]["id"] == "fake-api"


def test_mcp_returns_structured_error_for_ineligible_plan(tmp_path: Path) -> None:
    service, _ = build_service(
        tmp_path, [fake_resource(enabled=False)], [fake_instance()]
    )
    server = build_server(service)
    result = _call(server, "plan_task", {"goal": "Summarize the README"})
    assert not result.is_error
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is False
    assert payload["error"]["error_class"] == "no_eligible_resource"


def test_mcp_approval_and_discussion_tools(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    server = build_server(service)

    approval = _call(
        server,
        "record_approval",
        {
            "scope_type": "plan",
            "scope_id": "plan-1",
            "actor": "operator",
            "decision": "approved",
            "idempotency_key": "mcp-approval",
        },
    )
    assert not approval.is_error
    approval_payload = json.loads(approval.content[0].text)
    assert approval_payload["approval"]["decision"] == "approved"

    listed = _call(server, "list_approvals", {"scope_type": "plan"})
    assert json.loads(listed.content[0].text)["approvals"][0]["id"] == (
        approval_payload["approval"]["id"]
    )

    created = _call(
        server,
        "create_discussion",
        {
            "topic": "Cache plan payloads?",
            "seats": [
                {"role": "architect", "provider_instance_id": "fake-api:default"},
                {"role": "chair", "provider_instance_id": "fake-api:default"},
            ],
        },
    )
    discussion_id = json.loads(created.content[0].text)["discussion"]["id"]
    run = _call(server, "run_discussion", {"discussion_id": discussion_id})
    assert json.loads(run.content[0].text)["discussion"]["status"] == "completed"

    shown = _call(server, "get_discussion", {"discussion_id": discussion_id})
    assert json.loads(shown.content[0].text)["discussion"]["proposal"] is not None

    spec = _call(
        server,
        "create_agent_spec",
        {"name": "architect", "role": "design", "instructions": "Prefer boring tech."},
    )
    assert json.loads(spec.content[0].text)["agent_spec"]["version"] == 1
    specs = _call(server, "list_agent_specs", {})
    assert json.loads(specs.content[0].text)["agent_specs"][0]["name"] == "architect"


def test_mcp_events_tree_and_cancel_tools(tmp_path: Path) -> None:
    service, _ = build_service(tmp_path, [fake_resource()], [fake_instance()])
    server = build_server(service)

    plan = json.loads(_call(server, "plan_task", {"goal": "Summarize"}) .content[0].text)
    execution = json.loads(
        _call(
            server,
            "execute_task",
            {"plan_id": plan["plan"]["id"], "idempotency_key": "mcp-events"},
        ).content[0].text
    )["execution"]["execution"]

    events = _call(server, "get_events", {"execution_id": execution["id"]})
    seqs = [event["seq"] for event in json.loads(events.content[0].text)["events"]]
    assert seqs == sorted(seqs) and seqs

    tree = _call(server, "get_execution_tree", {"execution_id": execution["id"]})
    assert json.loads(tree.content[0].text)["tree"]["execution"]["id"] == execution["id"]

    cancelled = _call(server, "cancel_execution", {"execution_id": execution["id"]})
    assert json.loads(cancelled.content[0].text)["execution"]["execution"]["state"] == "succeeded"

    missing = _call(server, "get_events", {"execution_id": "exec-missing"})
    assert json.loads(missing.content[0].text)["ok"] is False
