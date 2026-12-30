"""
tests/test_phase1_sqlite_bugs.py
--------------------------------
End-to-end API tests against a REAL temporary SQLite file verifying all Phase 1
bug fixes:
  1. Timezone-naive circuit_open_until comparison on SQLite (10 requests w/ failover + cooldown).
  2. Missing API key (ConfigurationError) continues fallback instead of aborting.
  3. Total failure (AllModelsFailedError) persists RoutingRequest, RequestAttempt, and failure counters.
  4. GET /api/v1/models?capability=... works on SQLite.
  5. Inactive providers are excluded from candidate selection.
  6. FALLBACK requests count as successful in /api/v1/health/stats.
  7. Slashless POST /api/v1/providers and POST /api/v1/models work with redirect_slashes=False.
  8. Gemini INVALID_ARGUMENT (400) is not misclassified as ProviderAuthError (401).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.providers  # noqa: F401
from app.core.exceptions import ProviderAuthError, ProviderError
from app.database import db_session
from app.main import create_app
from app.models.db import Base, Model, Provider, ProviderStatus, RequestAttempt, RoutingRequest
from app.providers.google import GoogleAdapter


@pytest_asyncio.fixture
async def sqlite_app_and_session(tmp_path: Path):
    """Create a FastAPI app backed by a real temporary SQLite file."""
    db_file = tmp_path / "phase1_test.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )

    async def _override_db_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    fastapi_app = create_app()
    fastapi_app.dependency_overrides[db_session] = _override_db_session

    yield fastapi_app, factory

    fastapi_app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_circuit_breaker_real_sqlite_10_requests_and_cooldown(
    sqlite_app_and_session, monkeypatch: pytest.MonkeyPatch
):
    fastapi_app, factory = sqlite_app_and_session
    monkeypatch.setenv("MOCK_KEY_OK", "dummy")

    async with factory() as session:
        p_fail = Provider(
            name="mock_fail",
            display_name="Mock Failing",
            adapter_type="mock",
            api_key_env_var="MOCK_KEY_OK",
            status=ProviderStatus.ACTIVE,
            extra_config={"failure": True},
        )
        p_ok = Provider(
            name="mock_ok",
            display_name="Mock Working",
            adapter_type="mock",
            api_key_env_var="MOCK_KEY_OK",
            status=ProviderStatus.ACTIVE,
            extra_config={"response_text": "Backup succeeded"},
        )
        session.add_all([p_fail, p_ok])
        await session.flush()

        m_fail = Model(
            provider_id=p_fail.id,
            model_id="bad-model",
            display_name="Bad Model",
            capabilities=["chat"],
            priority=1,
            is_enabled=True,
        )
        m_ok = Model(
            provider_id=p_ok.id,
            model_id="good-model",
            display_name="Good Model",
            capabilities=["chat"],
            priority=2,
            is_enabled=True,
        )
        session.add_all([m_fail, m_ok])
        await session.commit()
        fail_db_id = m_fail.id

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        for i in range(10):
            resp = await client.post(
                "/api/v1/chat/completions",
                json={"messages": [{"role": "user", "content": f"ping {i}"}], "capability": "chat"},
            )
            assert resp.status_code == 200, f"Request {i} failed: {resp.text}"
            body = resp.json()
            assert body["model_id"] == "good-model"
            if i < 3:
                # First 3 requests try bad-model then fall back to good-model
                assert body["fallback_occurred"] is True
                assert len(body["fallback_chain"]) == 2
            else:
                # After 3 failures, circuit is open -> bad-model is skipped (1 attempt)
                assert body["fallback_occurred"] is False
                assert len(body["fallback_chain"]) == 1

        # Verify health stats count fallback requests as successful!
        stats_resp = await client.get("/api/v1/health/stats")
        assert stats_resp.status_code == 200
        stats = stats_resp.json()
        assert stats["total_requests"] == 10
        assert stats["successful_requests"] == 10
        assert stats["failed_requests"] == 0

    # Expire circuit cooldown and confirm bad-model is retried again
    async with factory() as session:
        m = (await session.execute(select(Model).where(Model.id == fail_db_id))).scalar_one()
        assert m.consecutive_failures == 3
        assert m.circuit_open_until is not None
        m.circuit_open_until = datetime.now(timezone.utc) - timedelta(seconds=5)
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "after cooldown"}], "capability": "chat"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["model_id"] == "good-model"
        assert len(body["fallback_chain"]) == 2  # bad-model was retried!


@pytest.mark.asyncio
async def test_missing_api_key_continues_fallback(
    sqlite_app_and_session, monkeypatch: pytest.MonkeyPatch
):
    fastapi_app, factory = sqlite_app_and_session
    monkeypatch.delenv("DEFINITELY_MISSING_KEY", raising=False)
    monkeypatch.setenv("MOCK_KEY_OK", "dummy")

    async with factory() as session:
        p_missing = Provider(
            name="missing_key_provider",
            display_name="Missing Key",
            adapter_type="mock",
            api_key_env_var="DEFINITELY_MISSING_KEY",
            status=ProviderStatus.ACTIVE,
        )
        p_ok = Provider(
            name="ok_provider",
            display_name="OK Provider",
            adapter_type="mock",
            api_key_env_var="MOCK_KEY_OK",
            status=ProviderStatus.ACTIVE,
            extra_config={"response_text": "Recovered from missing key"},
        )
        session.add_all([p_missing, p_ok])
        await session.flush()

        session.add_all([
            Model(provider_id=p_missing.id, model_id="m-missing", display_name="M Missing", capabilities=["chat"], priority=1),
            Model(provider_id=p_ok.id, model_id="m-ok", display_name="M OK", capabilities=["chat"], priority=2),
        ])
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "capability": "chat"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["model_id"] == "m-ok"
        assert data["fallback_occurred"] is True
        assert data["fallback_chain"][0]["error_code"] == "configuration_error"


@pytest.mark.asyncio
async def test_total_failure_persists_records_and_increments_failures(
    sqlite_app_and_session, monkeypatch: pytest.MonkeyPatch
):
    fastapi_app, factory = sqlite_app_and_session
    monkeypatch.setenv("MOCK_KEY_OK", "dummy")

    async with factory() as session:
        p_fail = Provider(
            name="only_fail",
            display_name="Only Fail",
            adapter_type="mock",
            api_key_env_var="MOCK_KEY_OK",
            status=ProviderStatus.ACTIVE,
            extra_config={"failure": True},
        )
        session.add(p_fail)
        await session.flush()
        m_fail = Model(
            provider_id=p_fail.id,
            model_id="always-fail",
            display_name="Always Fail",
            capabilities=["chat"],
            priority=1,
        )
        session.add(m_fail)
        await session.commit()
        model_db_id = m_fail.id

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "fail me"}], "capability": "chat"},
        )
        assert resp.status_code == 503

    # Verify DB actually saved the failure despite the 503 exception
    async with factory() as session:
        reqs = (await session.execute(select(RoutingRequest))).scalars().all()
        attempts = (await session.execute(select(RequestAttempt))).scalars().all()
        model = (await session.execute(select(Model).where(Model.id == model_db_id))).scalar_one()
        assert len(reqs) == 1
        assert reqs[0].status == "failed"
        assert len(attempts) == 1
        assert attempts[0].status == "failed"
        assert model.failed_requests == 1
        assert model.consecutive_failures == 1


@pytest.mark.asyncio
async def test_capability_filter_sqlite_and_slashless_post_and_inactive_provider(
    sqlite_app_and_session, monkeypatch: pytest.MonkeyPatch
):
    fastapi_app, factory = sqlite_app_and_session
    monkeypatch.setenv("MOCK_KEY_OK", "dummy")

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        # Slashless POST /api/v1/providers
        p1_resp = await client.post(
            "/api/v1/providers",
            json={
                "name": "p_active",
                "display_name": "Active",
                "adapter_type": "mock",
                "api_key_env_var": "MOCK_KEY_OK",
            },
        )
        assert p1_resp.status_code == 201, p1_resp.text
        p1_id = p1_resp.json()["id"]

        # Slashless POST /api/v1/models
        m1_resp = await client.post(
            "/api/v1/models",
            json={
                "provider_id": p1_id,
                "model_id": "coder-v1",
                "display_name": "Coder v1",
                "capabilities": ["chat", "coding"],
                "priority": 1,
            },
        )
        assert m1_resp.status_code == 201, m1_resp.text

        m2_resp = await client.post(
            "/api/v1/models",
            json={
                "provider_id": p1_id,
                "model_id": "chat-only",
                "display_name": "Chat Only",
                "capabilities": ["chat"],
                "priority": 2,
            },
        )
        assert m2_resp.status_code == 201, m2_resp.text

        # Capability filter on SQLite
        cap_resp = await client.get("/api/v1/models?capability=coding")
        assert cap_resp.status_code == 200
        models = cap_resp.json()
        assert len(models) == 1
        assert models[0]["model_id"] == "coder-v1"

        # Mark provider inactive -> routing should NOT pick its models
        patch_resp = await client.patch(f"/api/v1/providers/{p1_id}", json={"status": "inactive"})
        assert patch_resp.status_code == 200

        chat_resp = await client.post(
            "/api/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}], "capability": "chat"},
        )
        assert chat_resp.status_code == 503


def test_google_invalid_argument_not_misclassified_as_auth():
    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY")
    resp = httpx.Response(
        400,
        json={"error": {"code": 400, "message": "Invalid temperature value", "status": "INVALID_ARGUMENT"}},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )
    with pytest.raises(ProviderError) as exc_info:
        adapter._handle_http_error(resp, model_id="gemini-2.5-flash")
    assert not isinstance(exc_info.value, ProviderAuthError)
    assert exc_info.value.status_code == 400
