"""
tests/test_phase2_security.py
-----------------------------
Verification tests for Phase 2 security:
  - Missing/wrong Bearer key -> 401
  - Normal ROUTER_API_KEY -> 200 on reads, 403 on provider/model mutations
  - ADMIN_API_KEY -> 201 on provider creation
  - Disallowed api_key_env_var or base_url -> 422
  - Refuses to boot on Vercel without ROUTER_API_KEY
"""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.providers  # noqa: F401
from app.database import db_session
from app.main import create_app
from app.models.db import Base


@pytest_asyncio.fixture
async def secured_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ROUTER_API_KEY", "router-secret-123")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-secret-456")

    db_file = tmp_path / "phase2_sec.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _override():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    fastapi_app = create_app()
    fastapi_app.dependency_overrides[db_session] = _override
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_auth_401_and_403_and_201(secured_app):
    async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://test") as client:
        # Unauthenticated /health still works
        h = await client.get("/api/v1/health")
        assert h.status_code == 200

        # Missing key -> 401
        r1 = await client.get("/api/v1/models")
        assert r1.status_code == 401

        # Wrong key -> 401
        r2 = await client.get("/api/v1/models", headers={"Authorization": "Bearer wrong"})
        assert r2.status_code == 401

        # Valid ROUTER_API_KEY -> 200 on read
        r3 = await client.get("/api/v1/models", headers={"Authorization": "Bearer router-secret-123"})
        assert r3.status_code == 200

        # Valid ROUTER_API_KEY -> 403 on mutation
        r4 = await client.post(
            "/api/v1/providers",
            headers={"Authorization": "Bearer router-secret-123"},
            json={
                "name": "p1",
                "display_name": "P1",
                "adapter_type": "mock",
                "api_key_env_var": "MOCK_API_KEY",
            },
        )
        assert r4.status_code == 403

        # Valid ADMIN_API_KEY -> 201 on mutation
        r5 = await client.post(
            "/api/v1/providers",
            headers={"Authorization": "Bearer admin-secret-456"},
            json={
                "name": "p1",
                "display_name": "P1",
                "adapter_type": "mock",
                "api_key_env_var": "MOCK_API_KEY",
            },
        )
        assert r5.status_code == 201


@pytest.mark.asyncio
async def test_env_var_and_base_url_allowlists(secured_app):
    admin_hdr = {"Authorization": "Bearer admin-secret-456"}
    async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://test") as client:
        # Disallowed env var (attempting to exfiltrate ROUTER_API_KEY)
        r_env = await client.post(
            "/api/v1/providers",
            headers=admin_hdr,
            json={
                "name": "evil_env",
                "display_name": "Evil",
                "adapter_type": "mock",
                "api_key_env_var": "ROUTER_API_KEY",
            },
        )
        assert r_env.status_code == 422

        # Disallowed base_url (SSRF attempt)
        r_ssrf = await client.post(
            "/api/v1/providers",
            headers=admin_hdr,
            json={
                "name": "evil_ssrf",
                "display_name": "Evil SSRF",
                "adapter_type": "mock",
                "api_key_env_var": "MOCK_API_KEY",
                "base_url": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert r_ssrf.status_code == 422


def test_vercel_refuses_boot_without_router_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("ROUTER_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ROUTER_API_KEY"):
        create_app()
