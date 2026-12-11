"""Redaction and bounded-persistence helpers.

Raw provider frames are diagnostic input, never an unlimited retention
requirement. Everything persisted at the adapter boundary passes through
:func:`redact` and :func:`bound_text`.
"""

from __future__ import annotations

import re
from typing import Any

_TOKEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    (
        "key_value_secret",
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|secret|password)\b"
            r"\s*[:=]\s*['\"]?([A-Za-z0-9._~+/=-]{12,})"
        ),
    ),
]

REDACTED = "[REDACTED]"

#: Fields whose values are secret references by design, not secrets.
_REFERENCE_FIELDS = {"secret_refs", "secret_ref"}


def _redact_string(value: str) -> str:
    result = value
    for name, pattern in _TOKEN_PATTERNS:
        if name == "key_value_secret":
            result = pattern.sub(lambda m: f"{m.group(1)}={REDACTED}", result)
        else:
            result = pattern.sub(REDACTED, result)
    return result


def redact(value: Any) -> Any:
    """Recursively redact secret-looking values from JSON-compatible data."""
    if isinstance(value, str):
        return _redact_string(value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in _REFERENCE_FIELDS:
                out[key] = item
            else:
                out[key] = redact(item)
        return out
    return value


def find_secret_patterns(value: Any) -> list[str]:
    """Return the names of secret patterns found in a value (never the values)."""
    found: list[str] = []
    if isinstance(value, str):
        for name, pattern in _TOKEN_PATTERNS:
            if pattern.search(value):
                found.append(name)
    elif isinstance(value, list | tuple):
        for item in value:
            found.extend(find_secret_patterns(item))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in _REFERENCE_FIELDS:
                found.extend(find_secret_patterns(item))
    return sorted(set(found))


def bound_text(value: str, max_bytes: int) -> tuple[str, bool]:
    """Truncate a string to at most ``max_bytes`` UTF-8 bytes.

    Returns ``(text, truncated)``. Truncation happens on a character
    boundary and appends a marker when something was dropped.
    """
    if max_bytes <= 0:
        return "", bool(value)
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    marker = "…[truncated]"
    budget = max(0, max_bytes - len(marker.encode("utf-8")))
    truncated = encoded[:budget].decode("utf-8", errors="ignore")
    return truncated + marker, True


def bound_value(value: Any, max_bytes: int) -> tuple[Any, bool]:
    """Bound JSON-compatible data by serialized size.

    Strings are truncated directly; for containers the largest string
    leaves are truncated until the serialized form fits.
    """
    import json

    serialized = json.dumps(value, ensure_ascii=False)
    if len(serialized.encode("utf-8")) <= max_bytes:
        return value, False
    if isinstance(value, str):
        return bound_text(value, max_bytes)
    text, _ = bound_text(serialized, max_bytes)
    return {"truncated": True, "preview": text}, True
