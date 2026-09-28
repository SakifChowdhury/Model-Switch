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
    """Create all tables that do not yet exist (idempotent)."""
    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI dependency
# ─────────────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Async context manager that yields a database session."""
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
