"""Routing package: hard filters and deterministic smallest-capable ranking."""

from .filters import Requirements, ineligible_reasons
from .rank import PlanResult, Router

__all__ = ["PlanResult", "Requirements", "Router", "ineligible_reasons"]
