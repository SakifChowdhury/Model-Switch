"""
config.py
---------
Central application configuration loaded from environment variables.

All provider API keys and sensitive values are read exclusively from the
environment (or from a local .env file during development).  Nothing is
hard-coded here.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application-wide settings resolved from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------ #
    # Application
    # ------------------------------------------------------------------ #
    app_name: str = "AI Model Router"
    app_version: str = "0.1.0"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # ------------------------------------------------------------------ #
    # Database
    # ------------------------------------------------------------------ #
    database_url: str = Field(
        default="sqlite+aiosqlite:///./model_router.db",
        description="SQLAlchemy async-compatible database URL.",
    )

    # ------------------------------------------------------------------ #
    # Router behaviour
    # ------------------------------------------------------------------ #
    # Maximum number of fallback attempts before returning an error.
    max_fallback_attempts: int = Field(default=5, ge=1, le=20)

    # Seconds a model stays in the "circuit-open" (skip) state after
    # consecutive failures before being re-tried.
    circuit_open_seconds: int = Field(default=60, ge=10, le=3600)

    # Number of consecutive failures required to trip the circuit breaker.
    failure_threshold: int = Field(default=3, ge=1, le=20)

    # Per-request timeout forwarded to the provider adapter (seconds).
    request_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)

    # ------------------------------------------------------------------ #
    # Security & Auth
    # ------------------------------------------------------------------ #
    router_api_key: str | None = Field(default=None, repr=False)
    admin_api_key: str | None = Field(default=None, repr=False)

    # ------------------------------------------------------------------ #
    # Provider API keys (never hard-coded; read from env only)
    # ------------------------------------------------------------------ #
    openai_api_key: str | None = Field(default=None, repr=False)
    anthropic_api_key: str | None = Field(default=None, repr=False)
    google_api_key: str | None = Field(default=None, repr=False)
    gemini_api_key: str | None = Field(default=None, repr=False)
    mistral_api_key: str | None = Field(default=None, repr=False)
    cohere_api_key: str | None = Field(default=None, repr=False)
    groq_api_key: str | None = Field(default=None, repr=False)
    together_api_key: str | None = Field(default=None, repr=False)
    openrouter_api_key: str | None = Field(default=None, repr=False)
    ninerouter_api_key: str | None = Field(default=None, repr=False)

    # ------------------------------------------------------------------ #
    # CORS / server
    # ------------------------------------------------------------------ #
    cors_origins: list[str] = Field(
        default=["http://localhost:3000", "http://127.0.0.1:3000"],
        description="Allowed CORS origins for the frontend.",
    )

    host: str = "127.0.0.1"
    port: int = 8000

    @field_validator("database_url", mode="before")
    @classmethod
    def _ensure_async_sqlite(cls, v: str | None) -> str:
        """Transparently upgrade plain sqlite:/// to sqlite+aiosqlite:/// and adapt serverless /tmp DB path."""
        import os
        url = v or "sqlite+aiosqlite:///./model_router.db"
        if (os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME")) and (
            "./model_router.db" in url or url == "sqlite:///model_router.db"
        ):
            return "sqlite+aiosqlite:////tmp/model_router.db"
        if url.startswith("sqlite:///"):
            return url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
        return url



@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached singleton Settings instance."""
    return Settings()
