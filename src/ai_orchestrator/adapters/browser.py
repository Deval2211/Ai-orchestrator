"""Playwright browser adapter scaffold (Phase 4).

Honest scaffold: it checks that the dependency and a dedicated profile exist,
then refuses to run because UI automation is not implemented in this build.
Pretending success would poison every downstream verification and privacy
decision, so a call fails loudly instead.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

from ..errors import CapabilityError
from .base import Adapter, AdapterRequest, Emit, ExecutionResult, HealthResult


def _playwright_available() -> bool:
    """Whether the optional Playwright package can be imported."""
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


class BrowserAdapter(Adapter):
    name = "browser"

    @property
    def process(self) -> dict[str, Any]:
        return self.instance.get("process") or {}

    @property
    def profile_dir(self) -> str | None:
        value = self.process.get("profile_dir")
        if not value:
            return None
        return os.path.expandvars(os.path.expanduser(str(value)))

    @property
    def headless(self) -> bool:
        return bool(self.process.get("headless", True))

    @property
    def manual_auth(self) -> bool:
        return bool(self.process.get("manual_auth", False))

    def describe(self) -> dict[str, Any]:
        described = super().describe()
        described["profile_dir"] = self.profile_dir
        described["headless"] = self.headless
        described["manual_auth"] = self.manual_auth
        return described

    def health(self) -> HealthResult:
        """Check the dependency and the dedicated profile; never launches a browser."""
        if not _playwright_available():
            return HealthResult("unavailable", "playwright is not installed")
        profile = self.profile_dir
        if profile is None:
            return HealthResult("unavailable", "process.profile_dir is required")
        path = Path(profile)
        if not path.exists():
            return HealthResult("unavailable", f"profile directory not found: {profile}")
        if not path.is_dir():
            return HealthResult("unavailable", f"profile path is not a directory: {profile}")
        return HealthResult("healthy", "profile directory present")

    def execute(self, request: AdapterRequest, emit: Emit) -> ExecutionResult:
        """Refuse unsupported automation instead of faking a result."""
        if not _playwright_available():
            raise CapabilityError("playwright is not installed")
        if self.manual_auth and self.headless:
            raise CapabilityError("manual auth requires a visible browser")
        if self.profile_dir is None:
            raise CapabilityError("process.profile_dir is required")
        raise CapabilityError("browser automation is not implemented in this build")
