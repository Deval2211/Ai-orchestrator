"""Adapter factory."""

from __future__ import annotations

from typing import Any, Callable

from ..errors import CapabilityError
from .base import Adapter
from .browser import BrowserAdapter
from .cli import CLIAdapter
from .fake import FakeAdapter
from .openai_compatible import OpenAICompatibleAdapter

AdapterFactory = Callable[[dict[str, Any], dict[str, Any]], Adapter]

_REGISTRY: dict[str, type[Adapter]] = {
    "fake": FakeAdapter,
    "openai_compatible": OpenAICompatibleAdapter,
    "cli_subprocess": CLIAdapter,
    "cli": CLIAdapter,
    "browser": BrowserAdapter,
}


def build_adapter(
    resource: dict[str, Any], instance: dict[str, Any], factory: AdapterFactory | None = None
) -> Adapter:
    if factory is not None:
        return factory(resource, instance)
    adapter_name = str(resource.get("adapter") or "")
    adapter_cls = _REGISTRY.get(adapter_name)
    if adapter_cls is None:
        raise CapabilityError(f"adapter {adapter_name!r} is not implemented yet")
    return adapter_cls(resource, instance)


__all__ = [
    "Adapter",
    "AdapterFactory",
    "BrowserAdapter",
    "CLIAdapter",
    "FakeAdapter",
    "OpenAICompatibleAdapter",
    "build_adapter",
]
