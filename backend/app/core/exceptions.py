"""
core/exceptions.py
------------------
Centralised exception hierarchy for the model router.

All provider adapters and routing logic raise subclasses of these base
exceptions so that the API layer can produce uniform error responses
without knowing provider-specific details.
"""

from __future__ import annotations


# ─────────────────────────────────────────────────────────────────────────────
# Base
# ─────────────────────────────────────────────────────────────────────────────

class RouterBaseError(Exception):
    """Root exception for every error raised by this application."""

    def __init__(self, message: str, *, code: str = "router_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    def __repr__(self) -> str:
        return f"{type(self).__name__}(code={self.code!r}, message={self.message!r})"


# ─────────────────────────────────────────────────────────────────────────────
# Configuration errors
# ─────────────────────────────────────────────────────────────────────────────

class ConfigurationError(RouterBaseError):
    """Raised when required environment variables or settings are missing."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="configuration_error")


# ─────────────────────────────────────────────────────────────────────────────
# Provider errors
# ─────────────────────────────────────────────────────────────────────────────

class ProviderError(RouterBaseError):
    """Base class for errors originating from a provider adapter."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model_id: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
        code: str = "provider_error",
    ) -> None:
        super().__init__(message, code=code)
        self.provider = provider
        self.model_id = model_id
        self.status_code = status_code
        self.retryable = retryable


class ProviderAuthError(ProviderError):
    """Invalid or missing API key — not retryable."""

    def __init__(self, message: str, *, provider: str, model_id: str | None = None) -> None:
        super().__init__(
            message,
            provider=provider,
            model_id=model_id,
            status_code=401,
            retryable=False,
            code="provider_auth_error",
        )


class ProviderRateLimitError(ProviderError):
    """Provider rate limit exceeded — retryable after backoff."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model_id: str | None = None,
        retry_after_seconds: float | None = None,
        scope: str = "model",
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            model_id=model_id,
            status_code=429,
            retryable=True,
            code="provider_rate_limit_error",
        )
        self.retry_after_seconds = retry_after_seconds
        self.scope = scope  # "model" | "account"


class ProviderTimeoutError(ProviderError):
    """Request to the provider timed out — retryable."""

    def __init__(self, message: str, *, provider: str, model_id: str | None = None) -> None:
        super().__init__(
            message,
            provider=provider,
            model_id=model_id,
            status_code=408,
            retryable=True,
            code="provider_timeout_error",
        )


class ProviderUnavailableError(ProviderError):
    """Provider returned a 5xx or is unreachable — retryable."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model_id: str | None = None,
        status_code: int = 503,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            model_id=model_id,
            status_code=status_code,
            retryable=True,
            code="provider_unavailable_error",
        )


class ModelNotFoundError(ProviderError):
    """Requested model does not exist on the provider — not retryable."""

    def __init__(self, message: str, *, provider: str, model_id: str) -> None:
        super().__init__(
            message,
            provider=provider,
            model_id=model_id,
            status_code=404,
            retryable=False,
            code="model_not_found_error",
        )


# ─────────────────────────────────────────────────────────────────────────────
# Router errors
# ─────────────────────────────────────────────────────────────────────────────

class RoutingError(RouterBaseError):
    """Raised when the router cannot fulfil a request."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="routing_error")


class NoEligibleModelError(RoutingError):
    """No enabled, healthy model matched the routing criteria."""

    def __init__(self, capability: str | None = None) -> None:
        cap_msg = f" with capability '{capability}'" if capability else ""
        super().__init__(f"No eligible model available{cap_msg}.")
        self.code = "no_eligible_model"
        self.capability = capability


class AllModelsFailedError(RoutingError):
    """Every model in the fallback chain failed."""

    def __init__(self, attempted: list[str]) -> None:
        super().__init__(
            f"All {len(attempted)} model(s) in the fallback chain failed: "
            + ", ".join(attempted)
        )
        self.code = "all_models_failed"
        self.attempted = attempted

