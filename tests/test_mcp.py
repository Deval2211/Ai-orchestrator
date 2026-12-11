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
    assert {"plan_task", "execute_task", "get_execution", "list_resources"} <= names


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
