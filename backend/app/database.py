"""
database.py
-----------
Async SQLAlchemy engine + session factory.

Usage (in FastAPI dependency):

    async with get_session() as session:
        result = await session.execute(select(Model))
        ...

The engine is created lazily on first use and shared across the lifetime of
the process.  Call `init_db()` during application startup to create all tables.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings
from app.models.db import Base

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Engine & session factory (module-level singletons)
# ─────────────────────────────────────────────────────────────────────────────

def _build_engine() -> AsyncEngine:
    settings = get_settings()
    connect_args: dict = {}

    # SQLite requires check_same_thread=False when used with async drivers.
    if settings.database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    return create_async_engine(
        settings.database_url,
        connect_args=connect_args,
        echo=settings.debug,   # Log SQL statements in debug mode.
        future=True,
    )


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = _build_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
            autocommit=False,
        )
    return _session_factory


# ─────────────────────────────────────────────────────────────────────────────
# Startup helper
# ─────────────────────────────────────────────────────────────────────────────

async def init_db() -> None:
    """Create all tables that do not yet exist, apply lightweight column migrations, and seed defaults."""
    from sqlalchemy import text

    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Idempotent SQLite column additions for existing local DB files.
        if get_settings().database_url.startswith("sqlite"):
            cols_res = await conn.execute(text("PRAGMA table_info(models)"))
            existing_cols = {row[1] for row in cols_res.fetchall()}
            if "rate_limited_until" not in existing_cols:
                await conn.execute(text("ALTER TABLE models ADD COLUMN rate_limited_until DATETIME"))
            if "tool_call_score" not in existing_cols:
                await conn.execute(text("ALTER TABLE models ADD COLUMN tool_call_score FLOAT"))
            if "is_available" not in existing_cols:
                await conn.execute(text("ALTER TABLE models ADD COLUMN is_available BOOLEAN NOT NULL DEFAULT 1"))

            p_cols_res = await conn.execute(text("PRAGMA table_info(providers)"))
            p_existing = {row[1] for row in p_cols_res.fetchall()}
            if "rate_limited_until" not in p_existing:
                await conn.execute(text("ALTER TABLE providers ADD COLUMN rate_limited_until DATETIME"))
    await seed_default_providers_if_empty()


async def seed_default_providers_if_empty() -> None:
    """
    Register initial Groq and Google Gemini providers/models if DB is empty,
    and ensure env-configured providers (OpenRouter, opt-in 9Router) exist even
    on databases that already have providers.
    """
    import os
    from sqlalchemy import select
    from app.models.db import Model, Provider, ProviderStatus

    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(select(Provider))
        existing_providers = {p.name: p for p in result.scalars().all()}

        if not existing_providers:
            groq_p = Provider(
                name="groq",
                display_name="Groq Cloud",
                adapter_type="groq",
                api_key_env_var="GROQ_API_KEY",
                status=ProviderStatus.ACTIVE,
            )
            session.add(groq_p)
            await session.flush()

            groq_m = Model(
                provider_id=groq_p.id,
                model_id="llama-3.1-8b-instant",
                display_name="Groq Llama 3.1 8B Instant",
                capabilities=["chat", "fast", "tools"],
                priority=1,
                is_enabled=True,
                is_available=True,
            )
            session.add(groq_m)

            google_p = Provider(
                name="google",
                display_name="Google Gemini",
                adapter_type="google",
                api_key_env_var="GEMINI_API_KEY",
                status=ProviderStatus.ACTIVE,
            )
            session.add(google_p)
            await session.flush()

            google_m = Model(
                provider_id=google_p.id,
                model_id="gemini-2.5-flash",
                display_name="Gemini 2.5 Flash",
                capabilities=["chat", "fast", "general", "tools"],
                priority=2,
                is_enabled=True,
                is_available=True,
            )
            session.add(google_m)
            existing_providers["groq"] = groq_p
            existing_providers["google"] = google_p

        # Auto-register OpenRouter whenever OPENROUTER_API_KEY is present (even on existing DBs)
        if os.environ.get("OPENROUTER_API_KEY") and "openrouter" not in existing_providers:
            or_p = Provider(
                name="openrouter",
                display_name="OpenRouter (Free)",
                adapter_type="openrouter",
                api_key_env_var="OPENROUTER_API_KEY",
                base_url="https://openrouter.ai/api/v1",
                status=ProviderStatus.ACTIVE,
            )
            session.add(or_p)
            existing_providers["openrouter"] = or_p

        # Register 9Router ONLY when explicitly opted in via NINEROUTER_ENABLED=true
        nine_enabled = os.environ.get("NINEROUTER_ENABLED", "").strip().lower() in ("1", "true", "yes")
        if nine_enabled and "ninerouter" not in existing_providers:
            nine_url = os.environ.get("NINEROUTER_BASE_URL", "http://127.0.0.1:20128/v1")
            nine_p = Provider(
                name="ninerouter",
                display_name="9Router (Local)",
                adapter_type="ninerouter",
                api_key_env_var="NINEROUTER_API_KEY",
                base_url=nine_url,
                status=ProviderStatus.ACTIVE,
            )
            session.add(nine_p)
            existing_providers["ninerouter"] = nine_p

        await session.commit()



_db_initialized = False
_init_lock = asyncio.Lock()

# Upper bound on how long a serverless cold start waits for live model lists.
_SERVERLESS_SYNC_TIMEOUT_SECONDS = 8.0


async def _sync_models_for_serverless() -> None:
    """
    Load live model lists before the first request on Vercel.

    Background tasks can be frozen between serverless requests, and each new
    instance starts with an empty /tmp database, so the sync must be awaited.
    """
    from app.services.sync import sync_all_providers

    async def _run() -> None:
        async with get_session_factory()() as session:
            await sync_all_providers(session)
            await session.commit()

    try:
        await asyncio.wait_for(_run(), timeout=_SERVERLESS_SYNC_TIMEOUT_SECONDS)
    except Exception as exc:
        logger.warning("Serverless model sync skipped (non-fatal): %s", type(exc).__name__)


async def ensure_db_initialized() -> None:
    """Create tables, seed providers and (on Vercel) sync models exactly once per process."""
    global _db_initialized
    if _db_initialized:
        return
    async with _init_lock:
        if _db_initialized:
            return
        await init_db()
        if os.environ.get("VERCEL"):
            await _sync_models_for_serverless()
        _db_initialized = True


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI dependency
# ─────────────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Async context manager that yields a database session."""
    await ensure_db_initialized()
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency that yields a transactional AsyncSession.

    Example::

        @router.get("/models")
        async def list_models(session: AsyncSession = Depends(db_session)):
            ...
    """
    async with get_session() as session:
        yield session
