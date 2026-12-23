"""Deterministic smallest-capable ranking and plan construction.

Hard filters run first; surviving candidates sort by strength tier, then cost tier,
then instance id. No model call is required for the default ranker.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..errors import NoEligibleResourceError
from ..registry.accounts import Registry
from ..util import utc_now
from .filters import Requirements, ineligible_reasons
from .mcq import resolve_ranker

COST_RANK = {
    "free": 0,
    "free_or_byok": 1,
    "included": 1,
    "byok": 2,
    "paid": 3,
    "unknown": 4,
}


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
        eligible, _ = self._evaluate(requirements)
        return eligible

    def _evaluate(
        self, requirements: Requirements
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        evaluated: list[dict[str, Any]] = []
        eligible: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
        for candidate in self.registry.candidates():
            reasons = ineligible_reasons(candidate, requirements)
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
            cost = COST_RANK.get(str(selection.get("cost_tier", "unknown")).lower(), 4)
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

        configured_source = getattr(self.config.routing, "ranking_source", "deterministic")
        used_source, fallback = resolve_ranker(configured_source)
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
                "reason": self._explain(chosen, requirements, len(eligible)),
            },
            "candidates": evaluated,
            "ranked_candidates": [
                {
                    "provider_instance_id": item["instance"]["id"],
                    "resource_id": item["resource"]["id"],
                    "adapter": item["resource"]["adapter"],
                    "strength_tier": int(
                        (item["resource"].get("selection") or {}).get("strength_tier", 5)
                    ),
                    "cost_tier": (item["resource"].get("selection") or {}).get(
                        "cost_tier", "unknown"
                    ),
                }
                for item in eligible
            ],
            "fallback_candidates": [item["instance"]["id"] for item in eligible[1:]],
            "limits": {
                "max_attempts": self.config.limits.max_attempts,
                "hard_ceiling": self.config.limits.hard_ceiling,
            },
            "ranking": {
                "configured_source": configured_source,
                "used_source": used_source,
                "fallback": fallback,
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
    def _explain(
        candidate: dict[str, Any], requirements: Requirements, eligible_count: int
    ) -> str:
        resource = candidate["resource"]
        instance = candidate["instance"]
        selection = resource.get("selection") or {}
        parts = [
            f"Selected {instance['id']} ({resource['adapter']}) as the smallest capable",
            "of "
            f"{eligible_count} eligible resource(s) for domains "
            f"{', '.join(requirements.domains) or 'general'}",
        ]
        if selection.get("strength_tier") is not None:
            parts.append(f"at strength tier {selection['strength_tier']}")
        if instance.get("endpoint", {}).get("model"):
            parts.append(f"using model {instance['endpoint']['model']}")
        if requirements.confidentiality == "confidential":
            parts.append("after a suitable privacy check")
        return "; ".join(parts) + "."
