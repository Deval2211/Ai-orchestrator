"""Deterministic System 1 planning for the Phase 1 vertical slice.

Phase 1 deliberately uses explainable rules only: extract coarse requirements,
filter candidates on capability, privacy and observed health, then choose the
smallest capable resource. Model-based ambiguity classification is Phase 2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .errors import NoEligibleResourceError
from .registry import Registry
from .util import utc_now

#: Ordered cheapest/smallest first for tie-breaking after strength tier.
_COST_RANK = {
    "free": 0,
    "free_or_byok": 1,
    "included": 1,
    "byok": 2,
    "paid": 3,
    "unknown": 4,
}

_ELIGIBLE_STATES = {"registered", "healthy", "degraded"}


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
            domains = _infer_domains(goal)
        return cls(
            domains=tuple(str(domain) for domain in domains or ()),
            features={str(k): bool(v) for k, v in (features or {}).items()},
            confidentiality=str(raw.get("confidentiality", "public")).lower(),
            external_write=bool(raw.get("external_write", False)),
            preferred_instance=raw.get("preferred_instance"),
            workspace=raw.get("workspace"),
            max_strength_tier=raw.get("max_strength_tier"),
        )


def _infer_domains(goal: str) -> list[str]:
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
    if not domains:
        domains = ["general"]
    return domains


@dataclass(frozen=True)
class PlanResult:
    payload: dict[str, Any]
    selected_provider_instance_id: str | None
    approval_required: bool


class Router:
    def __init__(self, registry: Registry, config=None) -> None:
        self.registry = registry
        self.config = config or registry.config

    def ranked_instances(self, requirements: Requirements) -> list[dict[str, Any]]:
        """Eligible candidates, best first, re-read from live observed state.

        Used by the executor for ranked fallback rotation; deterministic until the
        Julia MCQ ranker replaces the ordering source.
        """
        eligible, _ = self._evaluate(requirements)
        return eligible

    def _evaluate(
        self, requirements: Requirements
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        evaluated: list[dict[str, Any]] = []
        eligible: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
        for candidate in self.registry.candidates():
            reasons = self._ineligible_reasons(candidate, requirements)
            evaluated.append(
                {
                    "provider_instance_id": candidate["instance"]["id"],
                    "resource_id": candidate["resource"]["id"],
                    "eligible": not reasons,
                    "reasons": reasons,
                }
            )
            if reasons:
                continue
            resource = candidate["resource"]
            selection = resource.get("selection") or {}
            strength = int(selection.get("strength_tier", 5))
            cost = _COST_RANK.get(str(selection.get("cost_tier", "unknown")).lower(), 4)
            eligible.append(((strength, cost, candidate["instance"]["id"]), candidate))
        eligible.sort(key=lambda item: item[0])
        return [candidate for _, candidate in eligible], evaluated

    def plan(self, goal: str, requirements: Requirements | None = None) -> PlanResult:
        requirements = requirements or Requirements.from_dict(None, goal)
        candidates = self.registry.candidates()
        eligible, evaluated = self._evaluate(requirements)

        if not eligible:
            raise NoEligibleResourceError(
                "no resource satisfies the current requirements",
                detail={"requirements": requirements.__dict__, "candidates": evaluated},
            )

        chosen = eligible[0]
        resource = chosen["resource"]
        instance = chosen["instance"]
        selection = resource.get("selection") or {}
        chosen_id = instance["id"]

        approval_reasons: list[str] = []
        if requirements.external_write:
            approval_reasons.append("task performs an external write")

        explanation = self._explain(chosen, requirements, len(eligible))
        payload = {
            "goal": goal,
            "requirements": {
                "domains": list(requirements.domains),
                "features": requirements.features,
                "confidentiality": requirements.confidentiality,
                "external_write": requirements.external_write,
                "preferred_instance": requirements.preferred_instance,
                "workspace": requirements.workspace,
                "max_strength_tier": requirements.max_strength_tier,
            },
            "chosen": {
                "provider_instance_id": chosen_id,
                "resource_id": resource["id"],
                "adapter": resource["adapter"],
                "type": resource["type"],
                "strength_tier": int(selection.get("strength_tier", 5)),
                "cost_tier": selection.get("cost_tier", "unknown"),
                "model": instance.get("endpoint", {}).get("model"),
                "reason": explanation,
            },
            "candidates": evaluated,
            "ranked_candidates": [
                {
                    "provider_instance_id": item["instance"]["id"],
                    "resource_id": item["resource"]["id"],
                    "adapter": item["resource"]["adapter"],
                    "strength_tier": int((item["resource"].get("selection") or {}).get("strength_tier", 5)),
                    "cost_tier": (item["resource"].get("selection") or {}).get("cost_tier", "unknown"),
                }
                for item in eligible
            ],
            "fallback_candidates": [item["instance"]["id"] for item in eligible[1:]],
            "limits": {
                "max_attempts": self.config.limits.max_attempts,
                "hard_ceiling": self.config.limits.hard_ceiling,
            },
            "ranking": {
                "configured_source": self.config.routing.ranking_source,
                "used_source": "deterministic",
                "fallback": self.config.routing.ranking_source != "deterministic",
            },
            "approval_required": bool(approval_reasons),
            "approval_reasons": approval_reasons,
            "catalog_versions": {
                item["instance"]["id"]: item["state"].get("catalog_version")
                for item in candidates
            },
            "created_at": utc_now(),
        }
        return PlanResult(
            payload=payload,
            selected_provider_instance_id=chosen_id,
            approval_required=bool(approval_reasons),
        )

    @staticmethod
    def _ineligible_reasons(candidate: dict[str, Any], requirements: Requirements) -> list[str]:
        reasons: list[str] = []
        resource = candidate["resource"]
        instance = candidate["instance"]
        state = candidate["state"]
        privacy = candidate["privacy"] or {}
        capabilities = resource.get("capabilities") or {}
        selection = resource.get("selection") or {}

        if not resource.get("enabled", False):
            reasons.append("resource is disabled")
        if not instance.get("enabled", True):
            reasons.append("provider instance is disabled")
        if requirements.preferred_instance and instance["id"] != requirements.preferred_instance:
            reasons.append(f"not the preferred instance {requirements.preferred_instance!r}")

        status = state.get("status") or "registered"
        cooldown = state.get("cooldown_until")
        cooldown_active = False
        if cooldown:
            try:
                until = datetime.fromisoformat(str(cooldown).replace("Z", "+00:00"))
                if until.tzinfo is None:
                    until = until.replace(tzinfo=timezone.utc)
                cooldown_active = until > datetime.now(timezone.utc)
            except ValueError:
                reasons.append("provider instance has an invalid cooldown timestamp")
                cooldown_active = True
        # An expired cooldown makes the account eligible again; anything else
        # outside the healthy set (disabled, authentication_required) stays out.
        if status not in _ELIGIBLE_STATES and not (
            status == "cooldown" and cooldown and not cooldown_active
        ):
            reasons.append(f"observed health status is {status!r}")
        if status == "cooldown" and (cooldown_active or not cooldown):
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

    @staticmethod
    def _explain(
        candidate: dict[str, Any], requirements: Requirements, eligible_count: int
    ) -> str:
        resource = candidate["resource"]
        instance = candidate["instance"]
        selection = resource.get("selection") or {}
        parts = [
            f"Selected {instance['id']} ({resource['adapter']}) as the smallest capable",
            f"of {eligible_count} eligible resource(s) for domains "
            f"{', '.join(requirements.domains) or 'general'}",
        ]
        if selection.get("strength_tier") is not None:
            parts.append(f"at strength tier {selection['strength_tier']}")
        if instance.get("endpoint", {}).get("model"):
            parts.append(f"using model {instance['endpoint']['model']}")
        if requirements.confidentiality == "confidential":
            parts.append("after a suitable privacy check")
        return "; ".join(parts) + "."
