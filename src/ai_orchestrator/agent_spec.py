"""Minimal agent-spec helpers (compat for dashboard)."""

from __future__ import annotations

from .errors import ConfigError


def normalize_agent_spec(payload: dict | None) -> dict:
    name = str((payload or {}).get("name") or "").strip()
    if not name:
        raise ConfigError("agent spec name is required")
    return {
        "name": name,
        "role": (payload or {}).get("role"),
        "system_prompt": (payload or {}).get("system_prompt"),
        "allowed_capabilities": (payload or {}).get("allowed_capabilities") or [],
        "preferred_resources": (payload or {}).get("preferred_resources") or [],
        "budget_policy": (payload or {}).get("budget_policy") or {},
    }
