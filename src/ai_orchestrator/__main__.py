"""CLI entry for the standalone AI Orchestrator control plane."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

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

    detect = sub.add_parser("detect", help="detect installed coding CLIs and show setup hints")
    detect.add_argument("--json", action="store_true", help="emit JSON")
    detect.add_argument("--name", action="append", default=[], help="limit to CLI name (repeatable)")

    setup = sub.add_parser("setup", help="interactive/non-interactive config helper (no secrets stored)")
    setup.add_argument("--add-openai", action="store_true", help="add an OpenAI-compatible resource")
    setup.add_argument("--add-cli", action="store_true", help="add a CLI subprocess resource")
    setup.add_argument("--resource-id")
    setup.add_argument("--instance-id")
    setup.add_argument("--base-url")
    setup.add_argument("--model")
    setup.add_argument("--secret-env", help="env var name holding the API key (key is never stored)")
    setup.add_argument("--cli-command", dest="cli_command", help="CLI command; prompt is appended as last arg, e.g. 'opencode run --format json'")
    setup.add_argument("--domains", default="general")
    setup.add_argument("--non-interactive", action="store_true")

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


def cmd_detect(args: argparse.Namespace) -> int:
    from .config.detect import detect_clis, detection_to_json, format_detection_table, scan_path_extra

    results = detect_clis(args.name or None)
    extra = scan_path_extra(args.name or None)
    if args.json:
        print(json.dumps({"clis": json.loads(detection_to_json(results)), "extra_path_executables": extra}, indent=2, ensure_ascii=False))
    else:
        print(format_detection_table(results))
        found = [r for r in results if r.found]
        print()
        print(f"found {len(found)}/{len(results)} known CLIs")
        if extra:
            print("other AI/CLI executables on PATH:")
            for path in extra:
                print(f"  {path}")
        print("Tip: add a CLI resource with `ai-orchestrator setup --add-cli ...`")
    return 0


def _prompt(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        value = input(f"{label}{suffix}: ").strip()
        if not value and default is not None:
            return default
        if value:
            return value


def cmd_setup(args: argparse.Namespace) -> int:
    import re
    import tomllib

    from .config.detect import (
        append_block_to_config,
        cli_resource_block,
        detect_clis,
        format_detection_table,
        masked_secret_status,
        openai_compatible_resource_block,
    )
    from .config.schema import default_config_path

    config_path = Path(args.config).expanduser() if args.config else default_config_path()
    interactive = not args.non_interactive and not (args.add_openai or args.add_cli)

    existing_ids: set[str] = set()
    if config_path.exists():
        try:
            with config_path.open("rb") as handle:
                raw_config = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise SystemExit(f"invalid existing config {config_path}: {exc}")
        existing_ids = {
            str(item.get("id"))
            for item in (raw_config.get("resources") or []) + (raw_config.get("provider_instances") or [])
            if isinstance(item, dict)
        }

    def ensure_new_id(*ids: str) -> None:
        for identifier in ids:
            if identifier in existing_ids:
                raise SystemExit(f"id {identifier!r} already exists in {config_path}; choose a different --resource-id/--instance-id")
            existing_ids.add(identifier)

    if interactive:
        print(format_detection_table(detect_clis()))
        print()
        print("Setup options:")
        print("  1) Add OpenAI-compatible API resource (stores env var name only)")
        print("  2) Add CLI subprocess resource")
        print("  3) Show CLI detection only")
        choice = _prompt("Choose", "1")
        if choice == "3":
            return 0
        if choice == "2":
            args.add_cli = True
        else:
            args.add_openai = True

    if args.add_openai:
        resource_id = args.resource_id or (_prompt("Resource id", "openai-api") if not args.non_interactive else None)
        instance_id = args.instance_id or (_prompt("Instance id", f"{resource_id}:default") if not args.non_interactive else None)
        base_url = args.base_url or (_prompt("Base URL", "https://api.openai.com/v1") if not args.non_interactive else None)
        model = args.model or (_prompt("Model", "gpt-4o-mini") if not args.non_interactive else None)
        secret_env = args.secret_env or (_prompt("Secret env var name (key never stored)", "OPENAI_API_KEY") if not args.non_interactive else None)
        domains = [d.strip() for d in (args.domains or "general").split(",") if d.strip()]
        missing = [k for k, v in {"--resource-id": resource_id, "--instance-id": instance_id, "--base-url": base_url, "--model": model, "--secret-env": secret_env}.items() if not v]
        if missing:
            raise SystemExit(f"missing required arguments: {', '.join(missing)}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", secret_env):
            raise SystemExit(f"invalid --secret-env {secret_env!r}; use an env var name like OPENAI_API_KEY")
        ensure_new_id(resource_id, instance_id)
        block = openai_compatible_resource_block(
            resource_id=resource_id,
            instance_id=instance_id,
            base_url=base_url,
            model=model,
            secret_env=secret_env,
            domains=domains,
        )
        append_block_to_config(config_path, block)
        print(f"added OpenAI-compatible resource to {config_path}")
        print(f"config stores only secret ref: env:{secret_env}")
        print(masked_secret_status(secret_env))
        print()
        print("Set your key in the shell (never in config.toml):")
        print(f"  export {secret_env}='YOUR_API_KEY_HERE'")
        print("Then run:")
        print(f"  ai-orchestrator --config {config_path} init")
        print(f"  ai-orchestrator --config {config_path} health")
        return 0

    if args.add_cli:
        resource_id = args.resource_id or (_prompt("Resource id", "local-cli") if not args.non_interactive else None)
        instance_id = args.instance_id or (_prompt("Instance id", f"{resource_id}:default") if not args.non_interactive else None)
        command = args.cli_command or (_prompt("Command (prompt appended as last arg)", "opencode run --format json") if not args.non_interactive else None)
        domains = [d.strip() for d in (args.domains or "coding").split(",") if d.strip()]
        missing = [k for k, v in {"--resource-id": resource_id, "--instance-id": instance_id, "--command": command}.items() if not v]
        if missing:
            raise SystemExit(f"missing required arguments: {', '.join(missing)}")
        ensure_new_id(resource_id, instance_id)
        block = cli_resource_block(
            resource_id=resource_id,
            instance_id=instance_id,
            command=command.split(),
            domains=domains,
        )
        append_block_to_config(config_path, block)
        print(f"added CLI resource to {config_path}")
        print("Then run:")
        print(f"  ai-orchestrator --config {config_path} init")
        print(f"  ai-orchestrator --config {config_path} health")
        return 0

    # default: detect only
    args.json = False
    args.name = []
    return cmd_detect(args)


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
            "detect": cmd_detect,
            "setup": cmd_setup,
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
