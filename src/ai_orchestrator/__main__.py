"""CLI entry for the standalone AI Orchestrator control plane."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys

from .config.schema import OrchestratorConfig, load_config
from .errors import OrchestratorError
from .service import Service
from .store.db import Database


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-orchestrator", description="AI Orchestrator control plane")
    parser.add_argument("--config", help="path to config.toml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="initialize the SQLite database from config")
    sub.add_parser("health", help="validate config and report database state")
    sub.add_parser("resources", help="list declared resources and instances")

    serve = sub.add_parser("serve", help="run MCP server over stdio")
    dash = sub.add_parser("dashboard", help="run local dashboard")
    dash.add_argument("--host", default=None)
    dash.add_argument("--port", type=int, default=None)
    agent = sub.add_parser("agent", help="run bearer agent API")
    agent.add_argument("--host", default="127.0.0.1")
    agent.add_argument("--port", type=int, default=8766)

    plan = sub.add_parser("plan", help="create a deterministic plan for a goal")
    plan.add_argument("--goal", required=True)
    plan.add_argument("--idempotency-key")
    plan.add_argument("--requirements-json", default="{}")

    execute = sub.add_parser("execute", help="execute a plan by id")
    execute.add_argument("--plan-id", required=True)
    execute.add_argument("--idempotency-key", required=True)

    show = sub.add_parser("show", help="show an execution record")
    show.add_argument("execution_id")

    run = sub.add_parser("run", help="plan then execute a goal (fake/offline-friendly)")
    run.add_argument("--goal", required=True)
    run.add_argument("--idempotency-key")
    run.add_argument("--requirements-json", default="{}")
    return parser


def _load(args: argparse.Namespace) -> OrchestratorConfig:
    return load_config(args.config)


def _schema_version(db_path) -> int:
    if not db_path.exists():
        return 0
    try:
        return Database(db_path).schema_version()
    except sqlite3.OperationalError:
        return 0


def cmd_init(args: argparse.Namespace) -> int:
    config = _load(args)
    db = Database(config.db_path)
    db.initialize()
    config.artifact_dir.mkdir(parents=True, exist_ok=True)
    print(f"initialized {config.db_path} (schema v{db.schema_version()})")
    return 0


def cmd_health(args: argparse.Namespace) -> int:
    config = _load(args)
    version = _schema_version(config.db_path)
    print(f"config: {config.source_path} (valid)")
    print(f"database: {config.db_path} (schema v{version})")
    print(f"declared resources: {len(config.resources)} ({len(config.provider_instances)} instances)")
    if version == 0:
        print("database not initialized; run `ai-orchestrator init`", file=sys.stderr)
        return 1
    return 0


def _service(args: argparse.Namespace) -> Service:
    return Service.from_config(args.config)


def cmd_resources(args: argparse.Namespace) -> int:
    print(json.dumps(_service(args).list_resources(), indent=2, ensure_ascii=False))
    return 0


def _json_arg(value: str, name: str) -> dict:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"invalid JSON for {name}: {exc}")
    if not isinstance(parsed, dict):
        raise SystemExit(f"{name} must be a JSON object")
    return parsed


def cmd_plan(args: argparse.Namespace) -> int:
    plan = _service(args).plan_task(
        args.goal,
        requirements=_json_arg(args.requirements_json, "--requirements-json"),
        idempotency_key=args.idempotency_key,
    )
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0


def cmd_execute(args: argparse.Namespace) -> int:
    result = _service(args).execute_task(args.plan_id, args.idempotency_key)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    result = _service(args).get_execution(args.execution_id)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    service = _service(args)
    plan = service.plan_task(
        args.goal,
        requirements=_json_arg(args.requirements_json, "--requirements-json"),
        idempotency_key=args.idempotency_key,
    )
    key = (args.idempotency_key or plan["id"]) + ":exec"
    result = service.execute_task(plan["id"], key)
    print(json.dumps({"plan": plan, "execution": result}, indent=2, ensure_ascii=False))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .mcp_server import serve_stdio
    serve_stdio(args.config)
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    from .server.dashboard import run as run_dashboard
    from .service import Service

    config = _load(args)
    host = args.host or config.web.host
    port = args.port or config.web.port
    run_dashboard(Service.from_config(args.config), host=host, port=port)
    return 0


def cmd_agent(args: argparse.Namespace) -> int:
    from .server.agent_api import run as run_agent
    run_agent(config_path=args.config, host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        handlers = {
            "init": cmd_init,
            "health": cmd_health,
            "resources": cmd_resources,
            "plan": cmd_plan,
            "execute": cmd_execute,
            "show": cmd_show,
            "run": cmd_run,
            "serve": cmd_serve,
            "dashboard": cmd_dashboard,
            "agent": cmd_agent,
        }
        return handlers[args.command](args)
    except OrchestratorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
