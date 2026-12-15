"""Test helpers for declarative configs and fake resources."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ai_orchestrator.adapters.fake import FakePool
from ai_orchestrator.config import load_config
from ai_orchestrator.service import Service


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    return json.dumps(str(value))


def emit_table(lines: list[str], prefix: str, data: dict[str, Any]) -> None:
    scalars = {key: value for key, value in data.items() if not isinstance(value, dict)}
    tables = {key: value for key, value in data.items() if isinstance(value, dict)}
    if scalars:
        lines.append(f"[{prefix}]")
        for key, value in scalars.items():
            lines.append(f"{key} = {toml_value(value)}")
        lines.append("")
    for key, value in tables.items():
        emit_table(lines, f"{prefix}.{key}", value)


def write_config(
    path: Path,
    resources: list[dict[str, Any]],
    instances: list[dict[str, Any]],
    *,
    max_event_bytes: int = 65_536,
    max_artifact_bytes: int = 1_048_576,
    extra: str = "",
) -> Path:
    lines: list[str] = [
        "[orchestrator]",
        f"db_path = {toml_value(str(path.parent / 'orchestrator.db'))}",
        f"artifact_dir = {toml_value(str(path.parent / 'artifacts'))}",
        f"max_event_bytes = {max_event_bytes}",
        f"max_artifact_bytes = {max_artifact_bytes}",
        "adapter_timeout_seconds = 5",
        "",
    ]
    for resource in resources:
        lines.append("[[resources]]")
        for key in ("id", "type", "adapter", "enabled"):
            if key in resource:
                lines.append(f"{key} = {toml_value(resource[key])}")
        for section in ("capabilities", "privacy", "selection", "catalog"):
            if resource.get(section):
                emit_table(lines, f"resources.{section}", resource[section])
        lines.append("")
    for instance in instances:
        lines.append("[[provider_instances]]")
        for key in ("id", "resource_id", "enabled"):
            if key in instance:
                lines.append(f"{key} = {toml_value(instance[key])}")
        for section in ("auth", "environment", "process", "privacy_overrides", "limits", "endpoint"):
            if instance.get(section):
                emit_table(lines, f"provider_instances.{section}", instance[section])
        lines.append("")
    if extra:
        lines.append(extra)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def fake_resource(
    resource_id: str = "fake-api",
    *,
    enabled: bool = True,
    tier: int = 2,
    privacy: str = "suitable",
    domains: list[str] | None = None,
    features: dict[str, Any] | None = None,
    adapter: str = "fake",
) -> dict[str, Any]:
    return {
        "id": resource_id,
        "type": "llm_api",
        "adapter": adapter,
        "enabled": enabled,
        "capabilities": {
            "domains": domains or ["general"],
            "features": features or {"streaming": True},
        },
        "privacy": {"confidentiality": privacy},
        "selection": {"strength_tier": tier, "cost_tier": "free"},
    }


def fake_instance(
    resource_id: str = "fake-api",
    instance_id: str | None = None,
    *,
    enabled: bool = True,
    endpoint: dict[str, Any] | None = None,
    limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": instance_id or f"{resource_id}:default",
        "resource_id": resource_id,
        "enabled": enabled,
        "auth": {"method": "none", "secret_refs": []},
        "endpoint": endpoint or {},
        "limits": limits or {},
    }


def build_service(
    tmp_path: Path, resources: list[dict[str, Any]], instances: list[dict[str, Any]], **kwargs
) -> tuple[Service, FakePool]:
    pool = FakePool()
    config_path = write_config(tmp_path / "config.toml", resources, instances, **kwargs)
    service = Service(load_config(config_path), adapter_factory=pool.factory)
    return service, pool
