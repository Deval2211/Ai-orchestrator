"""Cooldown timing and failure-policy decisions.

Eligibility mechanics ported from LiteLLM `router_utils/cooldown_cache.py`
(MIT, pin 8e2c9bc): a cooldown entry stays active until timestamp + ttl, and an
explicit ttl overrides the configured default. Backoff steps, jitter, Retry-After
precedence and quota-disable come from the v2 failure policy (OmniRoute
fallback/quota semantics and CC Switch circuit-breaker observations).
"""

from __future__ import annotations

import zlib
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from ..config.schema import FailurePolicyConfig

TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled", "needs_review"})


def parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def cooldown_active(cooldown_until: Any, now: datetime | None = None) -> bool:
    until = parse_timestamp(cooldown_until)
    if until is None:
        return False
    return until > (now or datetime.now(timezone.utc))


def cooldown_until(start: datetime, ttl_seconds: float) -> str:
    return (start + timedelta(seconds=max(0.0, float(ttl_seconds)))).isoformat(
        timespec="milliseconds"
    )


def jitter(instance_id: str, failures: int, max_ratio: float) -> float:
    """Deterministic 0..max_ratio jitter, stable per instance and failure count."""
    if max_ratio <= 0:
        return 0.0
    bucket = zlib.crc32(f"{instance_id}:{failures}".encode("utf-8")) % 1000
    return (bucket / 1000.0) * max_ratio


def retry_after_seconds(value: Any, now: datetime | None = None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (parsed - (now or datetime.now(timezone.utc))).total_seconds())


def failure_outcome(
    instance_id: str,
    error_class: str,
    detail: dict[str, Any] | None,
    consecutive_failures: int,
    policy: FailurePolicyConfig,
    *,
    now: datetime | None = None,
) -> tuple[str, str | None]:
    """Map a failed attempt to (observed_status, cooldown_until)."""
    detail = detail or {}
    failures = int(consecutive_failures or 0) + 1
    current = now or datetime.now(timezone.utc)

    if error_class == "quota_exhausted":
        if not policy.quota_disables_account:
            return "degraded", None
        reset = detail.get("reset_at") or detail.get("quota_reset_at")
        return "disabled", str(reset) if reset else None
    if error_class == "authentication":
        return "authentication_required", None
    if error_class != "rate_limited":
        return "degraded", None

    seconds = retry_after_seconds(detail.get("retry_after"), current)
    if seconds is None:
        steps = policy.cooldown_seconds
        base = steps[min(failures - 1, len(steps) - 1)]
        seconds = base * (1.0 + jitter(instance_id, failures, policy.jitter_max))
    return "cooldown", cooldown_until(current, seconds)
