"""Load vendored detection manifests."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
DETECTION_DIR = _ROOT / "watch" / "detection"


def load_detection_manifests(
    directory: str | Path = DETECTION_DIR,
) -> list[dict[str, Any]]:
    """Return ``{name, path, data}`` for each agent manifest, excluding index.toml."""
    root = Path(directory)
    manifests = []
    for path in sorted(root.glob("*.toml")):
        if path.name == "index.toml":
            continue
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        manifests.append(
            {"name": data.get("id", path.stem), "path": str(path), "data": data}
        )
    return manifests
