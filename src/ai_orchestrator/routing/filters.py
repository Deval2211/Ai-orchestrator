"""Hard filters applied before smallest-capable ranking."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..registry.cooldown import parse_timestamp

ELIGIBLE_STATES = {"registered", "healthy", "degraded"}


@dataclass(frozen=True)
class Requirements:
    domains: tuple[str, ...] = ()
    features: dict[str, bool] = field(default_factory=dict)
    confidentiality: str = "public"  # public | confidential
    external_write: bool = False
    preferred_instance: str | None = None
    workspace: str | None = None
    max_strength_tier: int | None = None

    @classmethod
    def from_dict(cls, raw: dict | None, goal: str) -> "Requirements":
        raw = raw or {}
        domains = raw.get("domains")
        features = raw.get("features")
        if domains is None:
            domains = infer_domains(goal)
        max_tier = raw.get("max_strength_tier")
        return cls(
            domains=tuple(str(domain) for domain in domains or ()),
            features={str(k): bool(v) for k, v in (features or {}).items()},
            confidentiality=str(raw.get("confidentiality", "public")).lower(),
            external_write=bool(raw.get("external_write", False)),
            preferred_instance=raw.get("preferred_instance"),
            workspace=raw.get("workspace"),
            max_strength_tier=int(max_tier) if max_tier is not None else None,
        )


def infer_domains(goal: str) -> list[str]:
    lowered = goal.lower()
    domains: list[str] = []
    mapping = {
        "code": ("code", "repo", "repository", "refactor", "bug", "debug", "test"),
        "debugging": ("debug", "bug", "traceback", "error", "failing"),
        "repository_work": ("commit", "branch", "pull request", "merge", "git"),
        "general": ("summarize", "explain", "read", "describe", "write", "draft"),
    }
    for domain, keywords in mapping.items():
        if any(keyword in lowered for keyword in keywords):
            domains.append(domain)
    return domains or ["general"]


def ineligible_reasons(
    candidate: dict[str, Any],
    requirements: Requirements,
    *,
    now: datetime | None = None,
) -> list[str]:
    reasons: list[str] = []
    resource = candidate["resource"]
    instance = candidate["instance"]
    state = candidate["state"]
    privacy = candidate["privacy"] or {}
    capabilities = resource.get("capabilities") or {}
    selection = resource.get("selection") or {}
    current = now or datetime.now(timezone.utc)

    if not resource.get("enabled", False):
        reasons.append("resource is disabled")
    if not instance.get("enabled", True):
        reasons.append("provider instance is disabled")
    if requirements.preferred_instance and instance["id"] != requirements.preferred_instance:
        reasons.append(f"not the preferred instance {requirements.preferred_instance!r}")

    status = state.get("status") or "registered"
    cooldown = state.get("cooldown_until")
    cooldown_until = parse_timestamp(cooldown)
    if cooldown and cooldown_until is None:
        reasons.append("provider instance has an invalid cooldown timestamp")
        cooldown_running = True
    else:
        cooldown_running = bool(cooldown_until and cooldown_until > current)

    if status not in ELIGIBLE_STATES and not (
        status == "cooldown" and cooldown_until is not None and not cooldown_running
    ):
        reasons.append(f"observed health status is {status!r}")
    if status == "cooldown" and (cooldown_running or cooldown_until is None):
        reasons.append("provider instance is in cooldown")
    if state.get("available") is False and status not in {"degraded", "cooldown"}:
        reasons.append("observed state is unavailable")
    quota = state.get("quota_remaining")
    if quota is not None and quota <= 0:
        reasons.append("provider instance quota is exhausted")

    try:
        concurrency_limit = int((instance.get("limits") or {}).get("concurrency", 1))
    except (TypeError, ValueError):
        concurrency_limit = 1
    if int(state.get("active_executions") or 0) >= max(1, concurrency_limit):
        reasons.append("provider instance is at its concurrency limit")

    if requirements.confidentiality == "confidential":
        classification = str(privacy.get("confidentiality", "unknown")).lower()
        if classification != "suitable":
            reasons.append(
                f"privacy classification {classification!r} cannot accept confidential input"
            )

    declared_features = capabilities.get("features") or {}
    for feature, required in requirements.features.items():
        if not required:
            continue
        if declared_features.get(feature) is not True:
            reasons.append(f"required capability {feature!r} is not verified")

    declared_domains = capabilities.get("domains") or []
    if requirements.domains and declared_domains:
        if not set(requirements.domains) & set(declared_domains):
            reasons.append(
                "declared domains "
                f"{sorted(declared_domains)} do not cover {sorted(requirements.domains)}"
            )

    if requirements.max_strength_tier is not None:
        strength = int(selection.get("strength_tier", 5))
        if strength > requirements.max_strength_tier:
            reasons.append(
                f"strength tier {strength} exceeds limit {requirements.max_strength_tier}"
            )
    return reasons
