"""Adapter factory."""

from __future__ import annotations

from typing import Any, Callable

from ..errors import CapabilityError
from .base import Adapter
from .browser import BrowserAdapter
from .cli_subprocess import CLIAdapter
from .fake import FakeAdapter
from .openai_compatible import OpenAICompatibleAdapter

AdapterFactory = Callable[[dict[str, Any], dict[str, Any]], Adapter]

_REGISTRY: dict[str, type[Adapter]] = {
    "openai_compatible": OpenAICompatibleAdapter,
    "cli_subprocess": CLIAdapter,
    "browser": BrowserAdapter,
    "fake": FakeAdapter,
}


def build_adapter(
    resource: dict[str, Any], instance: dict[str, Any], factory: AdapterFactory | None = None
) -> Adapter:
    if factory is not None:
        return factory(resource, instance)
    adapter_name = str(resource.get("adapter") or "")
    adapter_cls = _REGISTRY.get(adapter_name)
    if adapter_cls is None:
        raise CapabilityError(f"unsupported adapter {adapter_name!r}")
    return adapter_cls(resource, instance)


__all__ = ["Adapter", "AdapterFactory", "build_adapter", "FakeAdapter", "OpenAICompatibleAdapter"]
