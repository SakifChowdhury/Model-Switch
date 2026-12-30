"""
schemas/models.py
-----------------
Pydantic v2 request/response schemas for every API endpoint.

These are deliberately separate from the SQLAlchemy ORM models in db.py.
The split keeps validation logic out of database code and lets the API
surface evolve independently of the storage schema.

Naming convention:
  <Entity>Base   – shared fields (used for both read and write)
  <Entity>Create – fields accepted on POST (no id/timestamps)
  <Entity>Update – fields accepted on PATCH (all optional)
  <Entity>Read   – full representation returned to callers
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ─────────────────────────────────────────────────────────────────────────────
# Shared config mixin
# ─────────────────────────────────────────────────────────────────────────────

class _Base(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


# ─────────────────────────────────────────────────────────────────────────────
# Provider schemas
# ─────────────────────────────────────────────────────────────────────────────

class ProviderCreate(_Base):
    name: str = Field(..., min_length=1, max_length=64, description="Unique slug, e.g. 'openai'")
    display_name: str = Field(..., min_length=1, max_length=128)
    adapter_type: str = Field(
        ...,
        description="Key that maps to a concrete ProviderAdapter class, e.g. 'openai'.",
    )
    api_key_env_var: str = Field(
        ...,
        description="Name of the environment variable holding the API key, e.g. 'OPENAI_API_KEY'.",
    )
    base_url: str | None = Field(None, description="Override the provider's default base URL.")
    extra_config: dict[str, Any] | None = Field(None, description="Adapter-specific options.")


class ProviderUpdate(_Base):
    display_name: str | None = None
    base_url: str | None = None
    status: str | None = None
    extra_config: dict[str, Any] | None = None


class ProviderRead(_Base):
    id: str
    name: str
    display_name: str
    adapter_type: str
    api_key_env_var: str
    base_url: str | None
    status: str
    extra_config: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


# ─────────────────────────────────────────────────────────────────────────────
# Model schemas
# ─────────────────────────────────────────────────────────────────────────────

class ModelCreate(_Base):
    provider_id: str
    model_id: str = Field(..., description="Provider's canonical model identifier.")
    display_name: str
    capabilities: list[str] = Field(
        default_factory=list,
        description="e.g. ['chat', 'function_calling', 'vision']",
    )
    context_window: int | None = None
    priority: int = Field(
        default=10,
        ge=1,
        description="Routing priority; lower value = higher priority.",
    )
    is_enabled: bool = True


class ModelUpdate(_Base):
    display_name: str | None = None
    capabilities: list[str] | None = None
    context_window: int | None = None
    priority: int | None = Field(None, ge=1)
    is_enabled: bool | None = None
    tool_call_score: float | None = Field(None, ge=0.0, le=1.0)


class ModelStats(_Base):
    """Embedded statistics block within ModelRead."""
    total_requests: int
    successful_requests: int
    failed_requests: int
    avg_latency_ms: float | None
    total_tokens_used: int
    consecutive_failures: int
    health_status: str
    circuit_open_until: datetime | None
    rate_limited_until: datetime | None = None
    tool_call_score: float | None = None


class ModelRead(_Base):
    id: str
    provider_id: str
    model_id: str
    display_name: str
    capabilities: list[str]
    context_window: int | None
    priority: int
    is_enabled: bool
    is_available: bool = True
    stats: ModelStats
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_orm_model(cls, m: Any) -> "ModelRead":
        """Convenience constructor that collapses stats fields."""
        return cls(
            id=m.id,
            provider_id=m.provider_id,
            model_id=m.model_id,
            display_name=m.display_name,
            capabilities=m.capabilities,
            context_window=m.context_window,
            priority=m.priority,
            is_enabled=m.is_enabled,
            is_available=getattr(m, "is_available", True),
            stats=ModelStats(
                total_requests=m.total_requests,
                successful_requests=m.successful_requests,
                failed_requests=m.failed_requests,
                avg_latency_ms=m.avg_latency_ms,
                total_tokens_used=m.total_tokens_used,
                consecutive_failures=m.consecutive_failures,
                health_status=m.health_status,
                circuit_open_until=m.circuit_open_until,
                rate_limited_until=getattr(m, "rate_limited_until", None),
                tool_call_score=getattr(m, "tool_call_score", None),
            ),
            created_at=m.created_at,
            updated_at=m.updated_at,
        )


# ─────────────────────────────────────────────────────────────────────────────
# Chat / completion request & response
# ─────────────────────────────────────────────────────────────────────────────

class ChatMessage(_Base):
    """A single message in a chat conversation."""
    role: str = Field(..., description="'system', 'user', or 'assistant'")
    content: str


class RouterRequest(_Base):
    """
    Payload sent by the caller to the router chat endpoint.

    The caller may optionally request a specific model, specify required
    capabilities (either as a boolean requirements map or a capability list),
    or leave both blank for default chat routing.
    """
    messages: list[ChatMessage] = Field(..., min_length=1)
    model: str | None = Field(
        None, description="Explicit model selection (alias/shorthand for preferred_model_id)."
    )
    preferred_model_id: str | None = Field(
        None, description="Provider model ID to prefer (not a hard pin)."
    )
    preferred_provider: str | None = Field(
        None, description="Provider slug to prefer (not a hard pin)."
    )
    capability: str | None = Field(
        None,
        description="Single required capability, e.g. 'chat' (for backwards compatibility).",
    )
    requirements: dict[str, bool] | None = Field(
        None,
        description="Capability requirements dictionary, e.g. {'coding': True, 'reasoning': True, 'vision': False}.",
    )
    required_capabilities: list[str] | None = Field(
        None,
        description="Explicit list of required capabilities, e.g. ['coding', 'reasoning'].",
    )
    # Optional generation parameters forwarded verbatim to the provider.
    temperature: float | None = Field(None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(None, ge=1)
    extra_params: dict[str, Any] | None = Field(
        None, description="Additional provider-specific parameters."
    )
    metadata: dict[str, Any] | None = Field(
        None,
        description="Pass-through caller metadata (e.g. trace ID, session ID, client tag).",
    )

    def model_post_init(self, __context: Any) -> None:
        if self.model and not self.preferred_model_id:
            self.preferred_model_id = self.model
        elif self.preferred_model_id and not self.model:
            self.model = self.preferred_model_id

        # If no capability requirements specified and no explicit model, default to chat
        if not self.requirements and not self.required_capabilities and not self.capability and not self.preferred_model_id:
            self.capability = "chat"


class TokenUsage(_Base):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class FallbackStep(_Base):
    """One entry in the fallback chain exposed in the response metadata."""
    attempt_number: int
    provider: str
    model_id: str
    status: str
    latency_ms: float | None
    error_code: str | None
    error_message: str | None


class RouterResponse(_Base):
    """
    Unified response returned by the router regardless of the underlying
    provider or whether fallback occurred.
    """
    request_id: str
    provider: str
    model_id: str
    model: str | None = None
    content: str
    generated_text: str | None = None
    finish_reason: str | None = None
    usage: TokenUsage
    latency_ms: float
    fallback_occurred: bool = False
    fallback_chain: list[FallbackStep] = Field(default_factory=list)
    success: bool = True
    status: str = "success"
    error: str | None = None
    metadata: dict[str, Any] | None = None

    def model_post_init(self, __context: Any) -> None:
        if self.model is None:
            self.model = self.model_id
        if self.generated_text is None:
            self.generated_text = self.content
        if not self.status:
            self.status = "success" if self.success else "failed"


# ─────────────────────────────────────────────────────────────────────────────
# Health & statistics
# ─────────────────────────────────────────────────────────────────────────────

class HealthResponse(_Base):
    status: str
    database: str
    models_healthy: int
    models_degraded: int
    models_unhealthy: int
    models_disabled: int


class ModelStatsSummary(_Base):
    model_id: str
    provider_name: str
    display_name: str
    health_status: str
    total_requests: int
    successful_requests: int
    failed_requests: int
    avg_latency_ms: float | None
    total_tokens_used: int


class RecentFailure(_Base):
    routing_request_id: str
    model_display_name: str
    provider_name: str
    error_code: str | None
    error_message: str | None
    occurred_at: datetime


class DashboardStats(_Base):
    total_requests: int
    successful_requests: int
    failed_requests: int
    fallback_rate: float          # 0.0–1.0
    models: list[ModelStatsSummary]
    recent_failures: list[RecentFailure]


# ─────────────────────────────────────────────────────────────────────────────
# Request telemetry schemas
# ─────────────────────────────────────────────────────────────────────────────

class RequestAttemptRead(_Base):
    id: str
    attempt_number: int
    model_id: str | None
    status: str
    latency_ms: float | None
    error_code: str | None
    error_message: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    created_at: datetime


class RoutingRequestRead(_Base):
    id: str
    requested_capability: str | None
    status: str
    winning_model_id: str | None
    total_latency_ms: float | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    created_at: datetime
    attempts: list[RequestAttemptRead] = []


# ─────────────────────────────────────────────────────────────────────────────
# Generic API envelope
# ─────────────────────────────────────────────────────────────────────────────

class ErrorDetail(_Base):
    code: str
    message: str
    details: dict[str, Any] | None = None


class APIError(_Base):
    error: ErrorDetail

