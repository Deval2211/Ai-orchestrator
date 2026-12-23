"""Per-instance environment isolation: declared credentials only."""

from __future__ import annotations

from typing import Any

CREDENTIAL_PREFIXES = (
    "AWS_",
    "AZURE_",
    "GCP_",
    "GOOGLE_",
    "GEMINI_",
    "OPENAI_",
    "ANTHROPIC_",
    "OPENROUTER_",
    "GROQ_",
    "MISTRAL_",
    "DEEPSEEK_",
    "HUGGINGFACE_",
    "HF_",
    "XAI_",
)
CREDENTIAL_MARKERS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "PRIVATE_KEY")


def _credential_like(key: str) -> bool:
    upper = key.upper()
    return upper.startswith(CREDENTIAL_PREFIXES) or any(
        marker in upper for marker in CREDENTIAL_MARKERS
    )


def _attr(config: Any, name: str, default: Any) -> Any:
    if isinstance(config, dict):
        return config.get(name, default)
    return getattr(config, name, default)


def build_instance_env(
    base_env: dict[str, str],
    instance_config: Any,
    secret_values: dict[str, str] | None = None,
) -> dict[str, str]:
    """Strip ambient credential-like keys unless declared for this instance."""
    declared_env = dict(_attr(instance_config, "environment", {}) or {})
    declared: set[str] = set(declared_env)
    auth = _attr(instance_config, "auth", {}) or {}
    for ref in auth.get("secret_refs") or []:
        if str(ref).startswith("env:"):
            declared.add(str(ref)[4:])

    for key, value in (secret_values or {}).items():
        name = str(key)[4:] if str(key).startswith("env:") else str(key)
        if name in declared:
            declared_env[name] = value

    env = {
        key: value
        for key, value in base_env.items()
        if not (_credential_like(key) and key not in declared)
    }
    env.update(declared_env)
    return env
