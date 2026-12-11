"""Typed errors shared across the orchestrator."""

from __future__ import annotations


class OrchestratorError(Exception):
    """Base class for expected orchestrator failures."""

    error_class = "internal"

    def __init__(self, message: str, *, detail: dict | None = None) -> None:
        super().__init__(message)
        self.detail = detail or {}

    def to_dict(self) -> dict:
        return {
            "error_class": self.error_class,
            "message": str(self),
            "detail": self.detail,
        }


class ConfigError(OrchestratorError):
    error_class = "configuration"


class SecretResolutionError(OrchestratorError):
    error_class = "authentication"


class NotFoundError(OrchestratorError):
    error_class = "not_found"


class ConflictError(OrchestratorError):
    error_class = "conflict"


class ApprovalRequiredError(OrchestratorError):
    error_class = "approval_required"


class NoEligibleResourceError(OrchestratorError):
    error_class = "no_eligible_resource"


class AdapterError(OrchestratorError):
    error_class = "provider_error"


class AuthenticationError(AdapterError):
    error_class = "authentication"


class RateLimitedError(AdapterError):
    error_class = "rate_limited"


class QuotaExhaustedError(AdapterError):
    error_class = "quota_exhausted"


class ProviderUnavailableError(AdapterError):
    error_class = "provider_unavailable"


class CapabilityError(AdapterError):
    error_class = "capability"


class TimeoutError(AdapterError):
    error_class = "timeout"
