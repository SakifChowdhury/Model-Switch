"""
models/db.py
------------
SQLAlchemy ORM models that define the persistent state of the router.

Design decisions:
- All tables use UUID primary keys stored as strings (SQLite-compatible).
- Timestamps are stored as UTC datetime objects.
- JSON columns (capabilities, latency_history) are stored with SQLAlchemy's
  JSON type, which maps to TEXT in SQLite.
- The circuit-breaker state is encoded directly in HealthStatus; the router
  reads `circuit_open_until` to decide whether to skip a model.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _new_uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# Enums
# ─────────────────────────────────────────────────────────────────────────────

class ProviderStatus(str, Enum):
    """Lifecycle state of a registered provider."""
    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"


class ModelHealthStatus(str, Enum):
    """Current health / circuit-breaker state of a model."""
    HEALTHY = "healthy"       # Circuit closed — model is reachable
    DEGRADED = "degraded"     # Partial failures but still being tried
    UNHEALTHY = "unhealthy"   # Circuit open — model is being skipped


class RequestStatus(str, Enum):
    """Terminal status of a single routing attempt."""
    SUCCESS = "success"
    FAILED = "failed"
    FALLBACK = "fallback"     # This attempt used a fallback model


class AttemptStatus(str, Enum):
    """Status of one individual model-level attempt within a request."""
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"       # Model was skipped by the router (circuit open)


# ─────────────────────────────────────────────────────────────────────────────
# Base
# ─────────────────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# Provider
# ─────────────────────────────────────────────────────────────────────────────

class Provider(Base):
    """
    A registered AI provider (e.g. OpenAI, Anthropic, Mistral).

    The actual API key is NEVER stored here; it is read from an environment
    variable whose name is stored in `api_key_env_var`.
    """

    __tablename__ = "providers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)

    # Slug that maps to a concrete ProviderAdapter subclass.
    adapter_type: Mapped[str] = mapped_column(String(64), nullable=False)

    # Name of the environment variable that holds this provider's API key.
    api_key_env_var: Mapped[str] = mapped_column(String(128), nullable=False)

    # Optional override for providers with custom base URLs.
    base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ProviderStatus.ACTIVE
    )
    # Set when an account-wide provider rate limit is hit (e.g. OpenRouter daily limit).
    rate_limited_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Arbitrary provider-level configuration stored as JSON.
    extra_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    # Relationships
    models: Mapped[list[Model]] = relationship(
        "Model", back_populates="provider", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Provider name={self.name!r} status={self.status!r}>"


# ─────────────────────────────────────────────────────────────────────────────
# Model
# ─────────────────────────────────────────────────────────────────────────────

class Model(Base):
    """
    A specific model offered by a provider (e.g. gpt-4o, claude-3-5-sonnet).

    One provider can have many models.  The (provider_id, model_id) pair is
    unique — model_id uses the provider's own canonical identifier string.
    """

    __tablename__ = "models"
    __table_args__ = (
        UniqueConstraint("provider_id", "model_id", name="uq_provider_model"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    provider_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("providers.id", ondelete="CASCADE"), nullable=False
    )

    # Provider's own identifier for this model.
    model_id: Mapped[str] = mapped_column(String(256), nullable=False)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)

    # ── Capabilities ──────────────────────────────────────────────────────
    # Stored as a JSON list of capability strings, e.g.
    # ["chat", "function_calling", "vision", "embeddings"]
    capabilities: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # ── Routing metadata ──────────────────────────────────────────────────
    # Lower number = higher priority (tried first).
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Tracks whether this model is currently present in the provider's live model list.
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # ── Health & circuit-breaker ──────────────────────────────────────────
    health_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ModelHealthStatus.HEALTHY
    )
    # When set, the router skips this model until the timestamp has passed.
    circuit_open_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set when provider returns 429 with retry-after; model rests until then.
    rate_limited_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Measured tool-calling reliability score (0.0–1.0) from benchmark suite.
    tool_call_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ── Aggregate statistics ──────────────────────────────────────────────
    total_requests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    successful_requests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_requests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Average latency in milliseconds across all successful requests.
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Total prompt + completion tokens consumed (sum, not per-request avg).
    total_tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Rolling window of recent latencies (last N values, stored as JSON list).
    latency_history: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    # Relationships
    provider: Mapped[Provider] = relationship("Provider", back_populates="models")
    request_attempts: Mapped[list[RequestAttempt]] = relationship(
        "RequestAttempt", back_populates="model", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return (
            f"<Model provider={self.provider_id!r} "
            f"model_id={self.model_id!r} "
            f"health={self.health_status!r}>"
        )


# ─────────────────────────────────────────────────────────────────────────────
# RoutingRequest
# ─────────────────────────────────────────────────────────────────────────────

class RoutingRequest(Base):
    """
    A single end-user request that was processed by the router.

    One RoutingRequest may result in multiple RequestAttempts when fallback
    occurs.  The `winning_model_id` points to the model that finally
    succeeded (NULL if all attempts failed).
    """

    __tablename__ = "routing_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)

    # The capability the caller requested (e.g. "chat", "embeddings").
    requested_capability: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Snapshot of the messages payload (stored as JSON for auditability).
    # The router never logs this in production by default; it is opt-in.
    messages_snapshot: Mapped[list | None] = mapped_column(JSON, nullable=True)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=RequestStatus.SUCCESS
    )

    # FK to the Model row that delivered the final response.
    winning_model_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("models.id", ondelete="SET NULL"), nullable=True
    )

    # Total wall-clock time (ms) from receipt to final response.
    total_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Aggregated token counts for the successful response.
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    # Relationships
    attempts: Mapped[list[RequestAttempt]] = relationship(
        "RequestAttempt",
        back_populates="routing_request",
        cascade="all, delete-orphan",
        order_by="RequestAttempt.attempt_number",
    )

    def __repr__(self) -> str:
        return (
            f"<RoutingRequest id={self.id!r} "
            f"status={self.status!r} "
            f"attempts={len(self.attempts)}>"
        )


# ─────────────────────────────────────────────────────────────────────────────
# RequestAttempt
# ─────────────────────────────────────────────────────────────────────────────

class RequestAttempt(Base):
    """
    One model-level attempt within a RoutingRequest.

    Each time the router tries a model (whether it succeeds, fails, or is
    skipped via circuit breaker), a row is recorded here.  This is the
    primary data source for the fallback chain log and health statistics.
    """

    __tablename__ = "request_attempts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    routing_request_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("routing_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    model_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("models.id", ondelete="SET NULL"), nullable=True
    )

    # 1-based position in the fallback chain for this request.
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AttemptStatus.SUCCESS
    )

    # Latency for this specific attempt in milliseconds.
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Provider error code / message when status == FAILED.
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Token counts returned by the provider for this attempt (if any).
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    # Relationships
    routing_request: Mapped[RoutingRequest] = relationship(
        "RoutingRequest", back_populates="attempts"
    )
    model: Mapped[Model | None] = relationship("Model", back_populates="request_attempts")

    def __repr__(self) -> str:
        return (
            f"<RequestAttempt #{self.attempt_number} "
            f"model_id={self.model_id!r} "
            f"status={self.status!r}>"
        )
