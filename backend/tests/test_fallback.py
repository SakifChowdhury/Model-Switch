"""
tests/test_fallback.py
----------------------
Unit tests for the fallback / circuit-breaker logic in router/engine.py.

These tests use an in-memory SQLite database and mock provider adapters —
no real HTTP calls are made.  pytest-asyncio is required.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.exceptions import AllModelsFailedError, NoEligibleModelError, ProviderUnavailableError
from app.database import init_db
from app.models.db import Base, Model, ModelHealthStatus, Provider, ProviderStatus
from app.providers.base import (
    BaseProviderAdapter,
    CompletionRequest,
    CompletionResponse,
    HealthCheckResult,
    ProviderModelInfo,
    TokenUsage,
)
from app.router.engine import ModelRouter
from app.schemas.models import ChatMessage, RouterRequest


# ─────────────────────────────────────────────────────────────────────────────
# In-memory database fixtures
# ─────────────────────────────────────────────────────────────────────────────

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture(scope="function")
async def engine():
    _engine = create_async_engine(TEST_DB_URL, future=True)
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield _engine
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await _engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def session(engine):
    factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    async with factory() as s:
        yield s


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

async def _add_provider(session: AsyncSession, name: str = "test_provider") -> Provider:
    p = Provider(
        name=name,
        display_name=name.title(),
        adapter_type="mock",
        api_key_env_var="MOCK_API_KEY",
        status=ProviderStatus.ACTIVE,
    )
    session.add(p)
    await session.flush()
    return p


async def _add_model(
    session: AsyncSession,
    provider: Provider,
    model_id: str = "mock-model",
    priority: int = 10,
    is_enabled: bool = True,
) -> Model:
    m = Model(
        provider_id=provider.id,
        model_id=model_id,
        display_name=model_id,
        capabilities=["chat"],
        priority=priority,
        is_enabled=is_enabled,
    )
    session.add(m)
    await session.flush()
    return m


def _good_response(model_id: str = "mock-model") -> CompletionResponse:
    return CompletionResponse(
        content="Hello!",
        model_id=model_id,
        provider="mock",
        finish_reason="stop",
        usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        latency_ms=100.0,
    )


def _make_request(capability: str = "chat") -> RouterRequest:
    return RouterRequest(
        messages=[ChatMessage(role="user", content="hi")],
        capability=capability,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Tests
# ─────────────────────────────────────────────────────────────────────────────

class TestRouterFallback:
    @pytest.mark.asyncio
    async def test_no_eligible_model_raises(self, session: AsyncSession):
        """Router raises NoEligibleModelError when no models are registered."""
        engine = ModelRouter(session=session)
        with pytest.raises(NoEligibleModelError):
            await engine.route(_make_request())

    @pytest.mark.asyncio
    async def test_successful_first_attempt(self, session: AsyncSession):
        """Router returns response without fallback when first model succeeds."""
        provider = await _add_provider(session)
        await _add_model(session, provider)

        mock_adapter = AsyncMock(spec=BaseProviderAdapter)
        mock_adapter.complete = AsyncMock(return_value=_good_response())

        with patch(
            "app.router.engine.AdapterRegistry.build", return_value=mock_adapter
        ):
            router = ModelRouter(session=session)
            response = await router.route(_make_request())

        assert response.content == "Hello!"
        assert response.fallback_occurred is False
        assert len(response.fallback_chain) == 1
        assert response.fallback_chain[0].status == "success"

    @pytest.mark.asyncio
    async def test_fallback_to_second_model_on_failure(self, session: AsyncSession):
        """Router falls back to second model when first raises ProviderUnavailableError."""
        provider = await _add_provider(session)
        await _add_model(session, provider, model_id="model-a", priority=1)
        await _add_model(session, provider, model_id="model-b", priority=2)

        call_count = 0

        async def _side_effect(req: CompletionRequest) -> CompletionResponse:
            nonlocal call_count
            call_count += 1
            if req.model_id == "model-a":
                raise ProviderUnavailableError("down", provider="mock", model_id="model-a")
            return _good_response(model_id="model-b")

        mock_adapter = AsyncMock(spec=BaseProviderAdapter)
        mock_adapter.complete.side_effect = _side_effect

        with patch(
            "app.router.engine.AdapterRegistry.build", return_value=mock_adapter
        ):
            router = ModelRouter(session=session)
            response = await router.route(_make_request())

        assert response.model_id == "model-b"
        assert response.fallback_occurred is True
        assert len(response.fallback_chain) == 2
        assert response.fallback_chain[0].status == "failed"
        assert response.fallback_chain[1].status == "success"

    @pytest.mark.asyncio
    async def test_all_models_fail_raises(self, session: AsyncSession):
        """Router raises AllModelsFailedError when every model fails."""
        provider = await _add_provider(session)
        await _add_model(session, provider, model_id="model-a", priority=1)
        await _add_model(session, provider, model_id="model-b", priority=2)

        mock_adapter = AsyncMock(spec=BaseProviderAdapter)
        mock_adapter.complete.side_effect = ProviderUnavailableError(
            "all down", provider="mock"
        )

        with patch(
            "app.router.engine.AdapterRegistry.build", return_value=mock_adapter
        ):
            router = ModelRouter(session=session)
            with pytest.raises(AllModelsFailedError) as exc_info:
                await router.route(_make_request())

        assert len(exc_info.value.attempted) == 2

    @pytest.mark.asyncio
    async def test_circuit_breaker_opens_after_threshold(self, session: AsyncSession):
        """Model's circuit breaker opens after consecutive_failures >= threshold."""
        from app.config import get_settings
        settings = get_settings()
        threshold = settings.failure_threshold

        provider = await _add_provider(session)
        model = await _add_model(session, provider, model_id="brittle-model")

        mock_adapter = AsyncMock(spec=BaseProviderAdapter)
        mock_adapter.complete.side_effect = ProviderUnavailableError(
            "broken", provider="mock"
        )

        router = ModelRouter(session=session)

        for _ in range(threshold):
            with patch(
                "app.router.engine.AdapterRegistry.build", return_value=mock_adapter
            ):
                with pytest.raises((AllModelsFailedError, NoEligibleModelError)):
                    await router.route(_make_request())

        # Refresh model from DB and verify circuit is open.
        await session.refresh(model)
        assert model.health_status == ModelHealthStatus.UNHEALTHY
        assert model.circuit_open_until is not None

    @pytest.mark.asyncio
    async def test_disabled_model_skipped(self, session: AsyncSession):
        """Disabled models are never attempted."""
        provider = await _add_provider(session)
        await _add_model(session, provider, model_id="disabled-model", is_enabled=False)

        router = ModelRouter(session=session)
        with pytest.raises(NoEligibleModelError):
            await router.route(_make_request())

    @pytest.mark.asyncio
    async def test_capability_filter_excludes_incompatible_models(self, session: AsyncSession):
        """Models without the requested capability are not tried."""
        provider = await _add_provider(session)
        model = await _add_model(session, provider, model_id="chat-only")
        # model only has "chat", not "vision"

        router = ModelRouter(session=session)
        with pytest.raises(NoEligibleModelError) as exc_info:
            await router.route(_make_request(capability="vision"))

        assert exc_info.value.capability == "vision"
