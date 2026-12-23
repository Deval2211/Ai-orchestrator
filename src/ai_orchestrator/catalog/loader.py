"""Load vendored catalog observations with their source and observation date."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..util import utc_now

_ROOT = Path(__file__).resolve().parent.parent
FREE_TIERS_PATH = _ROOT / "catalog" / "data" / "FREE_TIERS.md"
MODEL_PRICES_PATH = _ROOT / "usage" / "data" / "model_prices.json"

_META_LINE = re.compile(r"^([A-Za-z0-9_-]+):\s*(.+?)\s*$")


def _front_matter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = _META_LINE.match(line)
        if match:
            value = match.group(2).strip().strip('"').strip("'")
            meta[match.group(1)] = value
    return meta


def load_free_tiers(path: str | Path = FREE_TIERS_PATH) -> dict[str, Any]:
    """Summarize the vendored free-tier document; never invent a missing date."""
    source = Path(path)
    meta = _front_matter(source.read_text(encoding="utf-8"))
    return {
        "source": str(source),
        "observed_at": meta.get("lastUpdated"),
        "loaded_at": utc_now(),
        "version": meta.get("version"),
        "title": meta.get("title"),
    }


def load_model_prices(path: str | Path = MODEL_PRICES_PATH) -> dict[str, Any]:
    """Summarize the vendored pricing dataset (it carries no observation date)."""
    source = Path(path)
    data = json.loads(source.read_text(encoding="utf-8"))
    return {
        "source": str(source),
        "observed_at": None,
        "loaded_at": utc_now(),
        "model_count": len(data),
    }


def load_catalog() -> dict[str, dict[str, Any]]:
    return {"free_tiers": load_free_tiers(), "model_prices": load_model_prices()}
