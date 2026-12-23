"""Read-only worktree safety checks before destructive workspace operations."""

from __future__ import annotations

import subprocess
from pathlib import Path


def check_worktree_safe(path: str | Path) -> tuple[bool, list[str]]:
    """Return ``(safe, reasons)``; dirty, locked or submodule-bearing worktrees are unsafe."""
    root = Path(path)
    git_dir = root / ".git"
    if not git_dir.exists():
        return False, ["not a git worktree (.git missing)"]

    reasons: list[str] = []
    if (git_dir / "index.lock").exists():
        reasons.append("index.lock present")
    modules = git_dir / "modules"
    if modules.is_dir() and any(modules.iterdir()):
        reasons.append("submodule metadata present")

    proc = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        reasons.append(f"git status failed: {proc.stderr.strip() or proc.returncode}")
    elif proc.stdout.strip():
        reasons.append("worktree is dirty")
    return not reasons, reasons
