"""Ranker hook. Julia is excluded by owner decision, so deterministic is the only source."""

from __future__ import annotations


def resolve_ranker(configured_source: str) -> tuple[str, bool]:
    """Return (used_source, used_fallback). Unknown/optional rankers fall back."""
    source = (configured_source or "deterministic").lower()
    if source == "deterministic":
        return "deterministic", False
    return "deterministic", True
