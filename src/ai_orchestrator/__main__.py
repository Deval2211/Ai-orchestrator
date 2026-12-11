"""Command-line entry point for local operation and smoke tests."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .config import load_config
from .errors import OrchestratorError
from .service import Service
from .util import new_id


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _service(config_path: str | None) -> Service:
    return Service(load_config(config_path))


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
        else:  # pragma: no cover - argparse prevents this
            parser.error(f"unknown command {command}")
    except (OrchestratorError, ValueError, json.JSONDecodeError) as exc:
        _print({"ok": False, "error": str(exc)})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
