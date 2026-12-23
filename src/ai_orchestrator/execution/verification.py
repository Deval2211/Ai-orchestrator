"""Hard verification gate: only a fully passing result may be `succeeded`."""

from __future__ import annotations

from typing import Any

from ..privacy.redact import find_secret_patterns


def verify_output(
    output: str, finish_reason: str | None
) -> list[tuple[str, str, dict[str, Any]]]:
    patterns = find_secret_patterns(output)
    checks = [
        (
            "output_nonempty",
            "passed" if output.strip() else "failed",
            {"characters": len(output)},
        ),
        (
            "no_secret_leak",
            "failed" if patterns else "passed",
            {"patterns": patterns} if patterns else {},
        ),
        (
            "provider_completed",
            "passed" if finish_reason else "failed",
            {"finish_reason": finish_reason},
        ),
    ]
    return checks


def verification_state(checks: list[tuple[str, str, dict[str, Any]]]) -> str:
    return "succeeded" if all(status == "passed" for _, status, _ in checks) else "needs_review"
