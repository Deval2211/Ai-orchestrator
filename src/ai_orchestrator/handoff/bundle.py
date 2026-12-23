"""Redacted context handoff bundles preserving execution lineage."""

from __future__ import annotations

from typing import Any

from ..privacy.redact import bound_text, find_secret_patterns, redact
from ..util import dumps
from ..execution.verification import verification_state

RESULT_PREVIEW_BYTES = 2048


def build_handoff_bundle(
    execution_record: dict[str, Any], omitted: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build a redacted bundle; refuse to emit a bundle containing secret patterns."""
    execution = execution_record.get("execution", execution_record)
    plan = execution_record.get("plan") or {}
    result = execution.get("result")
    if result is None:
        result_text, truncated = None, False
    else:
        result_text = result if isinstance(result, str) else dumps(result)
        result_text, truncated = bound_text(result_text, RESULT_PREVIEW_BYTES)

    checks = []
    for item in execution_record.get("verification") or []:
        checks.append(
            (
                item.get("check") or item.get("check_name"),
                item.get("status"),
                item.get("evidence") or {},
            )
        )

    bundle = redact(
        {
            "execution_id": execution.get("id"),
            "plan_id": execution.get("plan_id") or plan.get("id"),
            "parent_execution_id": execution.get("parent_execution_id"),
            "root_execution_id": execution.get("root_execution_id"),
            "provider_instance_id": execution.get("provider_instance_id"),
            "goal": plan.get("goal") or execution.get("goal"),
            "result_preview": redact(result_text) if result_text is not None else None,
            "result_truncated": truncated,
            "verification": {
                "state": verification_state(checks) if checks else None,
                "checks": [{"check": name, "status": status} for name, status, _ in checks],
            },
            "omitted_context": omitted or {},
        }
    )
    patterns = find_secret_patterns(dumps(bundle))
    if patterns:
        raise ValueError(f"handoff bundle contains secret patterns: {', '.join(patterns)}")
    return bundle
