"""Checks for Phase 0 vendored runtime data and attribution."""

from __future__ import annotations

import ast
import json
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "ai_orchestrator"


def test_herdr_detection_data_and_attribution():
    detection = PACKAGE / "watch" / "detection"
    rules = detection / "rules"
    assert len(list(rules.glob("*.toml"))) == 22
    assert len(list(detection.glob("*.toml"))) == 23  # 22 agents + index.toml
    assert (detection / "index.toml").exists()
    assert (detection / "LICENSE").exists()
    notice = (detection / "NOTICE.md").read_text(encoding="utf-8")
    assert "Apache-2.0" in notice
    assert "fc0f99a5c54e40e60270c4f91c20ebaef03bb924" in notice


def test_catalog_and_pricing_data_and_attribution():
    catalog = PACKAGE / "catalog" / "data"
    tiers = (catalog / "FREE_TIERS.md").read_text(encoding="utf-8")
    assert "lastUpdated: 2026-11-24" in tiers
    assert (catalog / "LICENSE").exists()
    assert "MIT" in (catalog / "NOTICE.md").read_text(encoding="utf-8")

    usage = PACKAGE / "usage" / "data"
    prices = json.loads((usage / "model_prices.json").read_text(encoding="utf-8"))
    assert isinstance(prices, dict) and prices
    assert (usage / "LICENSE").exists()
    assert "MIT" in (usage / "NOTICE.md").read_text(encoding="utf-8")


def test_no_src_module_imports_donors():
    offenders = []
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name == "donors" or name.startswith("donors.") for name in names):
                offenders.append(str(path))
    assert offenders == []
