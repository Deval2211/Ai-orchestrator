"""Command-line entry point for local operation and smoke tests."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from .config import load_config
from .errors import OrchestratorError
from .service import Service
from .util import new_id

DEFAULT_AGENT_TOKEN_ENV = "AI_ORCHESTRATOR_AGENT_TOKEN"


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _service(config_path: str | None) -> Service:
    return Service(load_config(config_path))


def _json_arg(value: str | None) -> Any:
    return json.loads(value) if value else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai-orchestrator")
    parser.add_argument("--config", help="path to config.toml")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("serve", help="run the MCP server over stdio (default)")
    sub.add_parser("init", help="create/upgrade the SQLite database")
    sub.add_parser("resources", help="list resources and observed health")
    health = sub.add_parser("health", help="run side-effect-free health checks")
    health.add_argument("instance_id", nargs="?")
    executions = sub.add_parser("executions", help="list recent executions")
    executions.add_argument("--limit", type=int, default=20)

    plan = sub.add_parser("plan", help="plan a task")
    plan.add_argument("--goal", required=True)
    plan.add_argument("--requirements", help="requirements as JSON")
    plan.add_argument("--idempotency-key")
    plan.add_argument("--correlation", help="correlation as JSON")

    execute = sub.add_parser("execute", help="execute a plan")
    execute.add_argument("--plan", required=True, dest="plan_id")
    execute.add_argument("--idempotency-key", required=True)
    execute.add_argument("--approval", help="approval evidence as JSON")

    show = sub.add_parser("show", help="show a durable execution record")
    show.add_argument("--execution", required=True, dest="execution_id")

    smoke = sub.add_parser("smoke", help="plan and execute one bounded task")
    smoke.add_argument("--goal", default="Summarize this public README in three bullets.")
    smoke.add_argument("--requirements", help="requirements as JSON")

    dashboard = sub.add_parser("dashboard", help="run the local web dashboard")
    dashboard.add_argument("--host")
    dashboard.add_argument("--port", type=int)

    agent = sub.add_parser("agent-server", help="run the remote agent API behind a tunnel")
    agent.add_argument("--host")
    agent.add_argument("--port", type=int)
    agent.add_argument(
        "--token-env",
        default=DEFAULT_AGENT_TOKEN_ENV,
        help=f"environment variable holding the bearer token (default {DEFAULT_AGENT_TOKEN_ENV})",
    )

    sub.add_parser("agents", help="list agent specs")
    agent_create = sub.add_parser("agent-create", help="create or version an agent spec")
    agent_create.add_argument("--name", required=True)
    agent_create.add_argument("--role", required=True)
    agent_create.add_argument("--instructions", default="")
    agent_create.add_argument("--template")
    agent_create.add_argument("--selector", help="resource selector as JSON")
    agent_create.add_argument("--tools", help="tools/capabilities as JSON list")
    agent_create.add_argument("--permissions", help="permissions as JSON")
    agent_create.add_argument("--budget", help="budget as JSON")
    agent_create.add_argument("--privacy-class", default="public")
    agent_disable = sub.add_parser("agent-disable", help="disable an agent spec head")
    agent_disable.add_argument("--name", required=True)

    sub.add_parser("approvals", help="list approval records")
    approve = sub.add_parser("approve", help="record an approval decision")
    approve.add_argument("--scope-type", required=True, choices=["plan", "part", "phase", "execution"])
    approve.add_argument("--scope-id", required=True)
    approve.add_argument("--actor", required=True)
    approve.add_argument("--decision", required=True, choices=["approved", "rejected"])
    approve.add_argument("--reasons", help="reasons as JSON list")
    approve.add_argument("--evidence", help="evidence as JSON")
    approve.add_argument("--expires-at", help="ISO-8601 expiry")
    approve.add_argument("--idempotency-key")

    sub.add_parser("discussions", help="list discussions")
    discuss = sub.add_parser("discuss", help="open a discussion table and run one round")
    discuss.add_argument("--topic", required=True)
    discuss.add_argument("--phase")
    discuss.add_argument("--seats", help="seat list as JSON")
    discuss.add_argument("--no-run", action="store_true", help="create without running")
    discussion_show = sub.add_parser("show-discussion", help="show one discussion")
    discussion_show.add_argument("--discussion", required=True, dest="discussion_id")

    tree = sub.add_parser("tree", help="show an execution with its child executions")
    tree.add_argument("--execution", required=True, dest="execution_id")

    events = sub.add_parser("events", help="list normalized events for an execution")
    events.add_argument("--execution", required=True, dest="execution_id")
    events.add_argument("--since-seq", type=int, default=0)
    events.add_argument("--limit", type=int, default=200)

    cancel = sub.add_parser("cancel", help="cancel a running execution")
    cancel.add_argument("--execution", required=True, dest="execution_id")

    args = parser.parse_args(argv)
    command = args.command or "serve"

    try:
        if command == "serve":
            from .mcp_server import main as serve

            serve()
            return 0

        service = _service(args.config)
        if command == "init":
            _print({"ok": True, "db": str(service.config.db_path), "schema_version": service.db.schema_version()})
        elif command == "resources":
            _print({"ok": True, "resources": service.list_resources()})
        elif command == "health":
            _print({"ok": True, "results": service.health_check(args.instance_id)})
        elif command == "executions":
            _print({"ok": True, "executions": service.list_executions(args.limit)})
        elif command == "plan":
            requirements = json.loads(args.requirements) if args.requirements else None
            correlation = json.loads(args.correlation) if args.correlation else None
            _print(
                {
                    "ok": True,
                    "plan": service.plan_task(
                        args.goal,
                        requirements=requirements,
                        idempotency_key=args.idempotency_key,
                        correlation=correlation,
                    ),
                }
            )
        elif command == "execute":
            approval = json.loads(args.approval) if args.approval else None
            _print(
                {
                    "ok": True,
                    "execution": service.execute_task(
                        args.plan_id, args.idempotency_key, approval_evidence=approval
                    ),
                }
            )
        elif command == "show":
            _print({"ok": True, "execution": service.get_execution(args.execution_id)})
        elif command == "smoke":
            requirements = json.loads(args.requirements) if args.requirements else None
            plan = service.plan_task(args.goal, requirements=requirements)
            execution = service.execute_task(plan["id"], idempotency_key=new_id("smoke"))
            _print({"ok": True, "plan": plan, "execution": execution})
        elif command == "dashboard":
            from .webapp import run as run_dashboard

            host = args.host or service.config.web.host
            port = args.port or service.config.web.port
            _print({"ok": True, "dashboard": f"http://{host}:{port}/"})
            run_dashboard(service, host=host, port=port)
        elif command == "agent-server":
            from .agent_server import run as run_agent_server

            token = os.environ.get(args.token_env, "")
            if not token:
                _print({"ok": False, "error": f"missing bearer token in ${args.token_env}"})
                return 2
            host = args.host or service.config.web.host
            port = args.port or service.config.tunnel.agent_port
            _print({"ok": True, "agent_server": f"http://{host}:{port}/v1/"})
            run_agent_server(service, token, host=host, port=port)
        elif command == "agents":
            _print({"ok": True, "agent_specs": service.list_agent_specs()})
        elif command == "agent-create":
            _print(
                {
                    "ok": True,
                    "agent_spec": service.create_agent_spec(
                        name=args.name,
                        role=args.role,
                        instructions=args.instructions,
                        template=args.template,
                        resource_selector=_json_arg(args.selector),
                        tools=_json_arg(args.tools),
                        permissions=_json_arg(args.permissions),
                        budget=_json_arg(args.budget),
                        privacy_class=args.privacy_class,
                    ),
                }
            )
        elif command == "agent-disable":
            _print({"ok": True, "agent_spec": service.disable_agent_spec(args.name)})
        elif command == "approvals":
            _print({"ok": True, "approvals": service.list_approvals()})
        elif command == "approve":
            _print(
                {
                    "ok": True,
                    "approval": service.create_approval(
                        scope_type=args.scope_type,
                        scope_id=args.scope_id,
                        actor=args.actor,
                        decision=args.decision,
                        idempotency_key=args.idempotency_key,
                        reasons=_json_arg(args.reasons),
                        evidence=_json_arg(args.evidence),
                        expires_at=args.expires_at,
                    ),
                }
            )
        elif command == "discussions":
            _print({"ok": True, "discussions": service.list_discussions()})
        elif command == "discuss":
            discussion = service.create_discussion(
                args.topic, seats=_json_arg(args.seats), phase=args.phase
            )
            if not args.no_run:
                discussion = service.run_discussion(discussion["id"])
            _print({"ok": True, "discussion": discussion})
        elif command == "show-discussion":
            _print({"ok": True, "discussion": service.get_discussion(args.discussion_id)})
        elif command == "tree":
            _print({"ok": True, "tree": service.get_execution_tree(args.execution_id)})
        elif command == "events":
            _print(
                {
                    "ok": True,
                    "events": service.get_events(
                        args.execution_id, since_seq=args.since_seq, limit=args.limit
                    ),
                }
            )
        elif command == "cancel":
            _print({"ok": True, "execution": service.cancel_execution(args.execution_id)})
        else:  # pragma: no cover - argparse prevents this
            parser.error(f"unknown command {command}")
    except (OrchestratorError, ValueError, json.JSONDecodeError) as exc:
        _print({"ok": False, "error": str(exc)})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
