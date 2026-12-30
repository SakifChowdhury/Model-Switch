"""
tests/test_group_c_routing.py
-----------------------------
TDD tests for Group C (Items 8–11):
  8. Requests with `tools` exclude models that do not declare tool support.
  9. Strict mode (`strict: true` or `X-Router-Strict: true`) errors instead of
     falling back to a different model when a specific model is requested.
  10. Account-wide OpenRouter 429 (with X-RateLimit-Reset ms) rests ALL OpenRouter
      models via provider.rate_limited_until and routes to another provider;
      single-model 429 rests only that model.
  11. Mid-stream failure after first chunk records a failed RequestAttempt,
      updates model failure stats, marks RoutingRequest failed, and never splices.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.providers  # noqa: F401
from app import database as db_mod
from app.core.exceptions import ProviderRateLimitError, ProviderUnavailableError
from app.database import db_session
from app.main import create_app
from app.models.db import Base, Model, Provider, ProviderStatus, RequestAttempt, RoutingRequest
from app.providers.base import AdapterRegistry, BaseProviderAdapter, CompletionRequest, CompletionResponse, HealthCheckResult, ProviderModelInfo, StreamChunk, TokenUsage
from app.providers.openrouter import OpenRouterAdapter


@pytest_asyncio.fixture
async def group_c_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MOCK_API_KEY", "dummy")
    db_file = tmp_path / "group_c.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(db_mod, "_engine", engine)
    monkeypatch.setattr(db_mod, "_session_factory", factory)
    monkeypatch.setattr(db_mod, "_db_initialized", True)

    async def _override():
        async with factory() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    fastapi_app = create_app()
    fastapi_app.dependency_overrides[db_session] = _override
    yield fastapi_app, factory
    fastapi_app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_tools_request_excludes_non_tool_models(group_c_app):
    fastapi_app, factory = group_c_app
    async with factory() as s:
        p = Provider(
            name="mock_p", display_name="Mock", adapter_type="mock",
            api_key_env_var="MOCK_API_KEY", status=ProviderStatus.ACTIVE,
            extra_config={"response_text": "ok"},
        )
        s.add(p)
        await s.flush()
        # Higher priority model WITHOUT tools capability
        s.add(Model(provider_id=p.id, model_id="chat-only-p1", display_name="Chat Only", capabilities=["chat"], priority=1))
        # Lower priority model WITH tools capability
        s.add(Model(provider_id=p.id, model_id="tool-capable-p5", display_name="Tool Model", capabilities=["chat", "tools"], priority=5))
        await s.commit()

    tools = [{"type": "function", "function": {"name": "ping", "parameters": {"type": "object"}}}]
    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        # With tools -> MUST pick tool-capable-p5, excluding chat-only-p1
        r = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}], "tools": tools},
        )
        assert r.status_code == 200
        assert r.headers["x-router-model"] == "tool-capable-p5"

        # Disable tool-capable-p5 -> tools request MUST fail 503 rather than falling back to chat-only-p1
        async with factory() as s:
            m = (await s.execute(select(Model).where(Model.model_id == "tool-capable-p5"))).scalar_one()
            m.is_enabled = False
            await s.commit()

        r2 = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}], "tools": tools},
        )
        assert r2.status_code == 503


@pytest.mark.asyncio
async def test_strict_mode_prevents_silent_fallback(group_c_app):
    fastapi_app, factory = group_c_app
    async with factory() as s:
        p_fail = Provider(
            name="p_fail", display_name="Fail", adapter_type="mock",
            api_key_env_var="MOCK_API_KEY", status=ProviderStatus.ACTIVE,
            extra_config={"failure": True},
        )
        p_ok = Provider(
            name="p_ok", display_name="OK", adapter_type="mock",
            api_key_env_var="MOCK_API_KEY", status=ProviderStatus.ACTIVE,
            extra_config={"response_text": "backup"},
        )
        s.add_all([p_fail, p_ok])
        await s.flush()
        s.add(Model(provider_id=p_fail.id, model_id="target-model", display_name="Target", capabilities=["chat"], priority=1))
        s.add(Model(provider_id=p_ok.id, model_id="other-model", display_name="Other", capabilities=["chat"], priority=2))
        await s.commit()

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        # Default (non-strict): falls back to other-model
        r_soft = await client.post(
            "/v1/chat/completions",
            json={"model": "target-model", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r_soft.status_code == 200
        assert r_soft.headers["x-router-model"] == "other-model"

        # Strict mode via body: MUST NOT fall back to other-model
        r_strict = await client.post(
            "/v1/chat/completions",
            json={"model": "target-model", "strict": True, "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r_strict.status_code == 503

        # Strict mode via header for nonexistent model: 503
        r_strict_hdr = await client.post(
            "/v1/chat/completions",
            headers={"X-Router-Strict": "true"},
            json={"model": "does-not-exist", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r_strict_hdr.status_code == 503


def test_openrouter_parses_account_wide_429_and_reset_ms():
    adapter = OpenRouterAdapter(api_key_env_var="OPENROUTER_API_KEY")
    reset_ms = int((time.time() + 180) * 1000)
    resp = httpx.Response(
        429,
        json={
            "error": {
                "message": "Rate limit exceeded: free-models-per-day.",
                "code": 429,
                "metadata": {"headers": {"X-RateLimit-Reset": str(reset_ms)}},
            }
        },
        request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
    )
    with pytest.raises(ProviderRateLimitError) as exc_info:
        adapter._handle_http_error(resp, model_id="qwen/qwen3-coder:free")
    assert exc_info.value.scope == "account"
    assert exc_info.value.retry_after_seconds is not None
    assert 150 <= exc_info.value.retry_after_seconds <= 200


@pytest.mark.asyncio
async def test_account_wide_rate_limit_rests_all_provider_models(group_c_app):
    fastapi_app, factory = group_c_app
    async with factory() as s:
        p_or = Provider(
            name="openrouter", display_name="OpenRouter", adapter_type="mock",
            api_key_env_var="MOCK_API_KEY", status=ProviderStatus.ACTIVE,
            extra_config={"failure": "account_rate_limit", "retry_after_seconds": 120},
        )
        p_groq = Provider(
            name="groq", display_name="Groq", adapter_type="mock",
            api_key_env_var="MOCK_API_KEY", status=ProviderStatus.ACTIVE,
            extra_config={"response_text": "Groq took over"},
        )
        s.add_all([p_or, p_groq])
        await s.flush()
        s.add(Model(provider_id=p_or.id, model_id="or-m1:free", display_name="OR1", capabilities=["chat"], priority=1))
        s.add(Model(provider_id=p_or.id, model_id="or-m2:free", display_name="OR2", capabilities=["chat"], priority=2))
        s.add(Model(provider_id=p_groq.id, model_id="groq-m1", display_name="Groq1", capabilities=["chat"], priority=3))
        await s.commit()

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        # Request 1 hits or-m1 -> account-wide 429 -> should rest ALL openrouter models and move to groq
        r1 = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r1.status_code == 200
        assert r1.headers["x-router-provider"] == "groq"

        # Request 2 skips BOTH or-m1 and or-m2 completely (1 attempt directly on groq!)
        r2 = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi2"}]},
        )
        assert r2.status_code == 200
        assert r2.headers["x-router-provider"] == "groq"
        assert r2.headers["x-router-attempts"] == "1"


@pytest.mark.asyncio
async def test_mid_stream_failure_records_attempt_and_updates_health(group_c_app):
    fastapi_app, factory = group_c_app

    @AdapterRegistry.register
    class BreakingStreamAdapter(BaseProviderAdapter):
        adapter_type = "breaking_stream"

        async def complete(self, request: CompletionRequest) -> CompletionResponse:
            raise ProviderUnavailableError("broken", provider="breaking_stream", model_id=request.model_id)

        async def stream_complete(self, request: CompletionRequest) -> AsyncIterator[StreamChunk]:
            yield StreamChunk(content="partial chunk ", model_id=request.model_id)
            raise ProviderUnavailableError("mid-stream disconnect", provider="breaking_stream", model_id=request.model_id)

        async def health_check(self, model_id: str) -> HealthCheckResult:
            return HealthCheckResult(provider="breaking_stream", model_id=model_id, healthy=False)

        async def list_models(self) -> list[ProviderModelInfo]:
            return []

    async with factory() as s:
        p = Provider(
            name="p_break", display_name="Break", adapter_type="breaking_stream",
            api_key_env_var="MOCK_API_KEY", status=ProviderStatus.ACTIVE,
        )
        s.add(p)
        await s.flush()
        m = Model(provider_id=p.id, model_id="fragile-model", display_name="Fragile", capabilities=["chat"], priority=1)
        s.add(m)
        await s.commit()
        m_db_id = m.id

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        r = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        )
        assert r.status_code == 200
        text = r.text
        assert "partial chunk " in text
        assert "stream_interrupted" in text

    async with factory() as s:
        m_row = (await s.execute(select(Model).where(Model.id == m_db_id))).scalar_one()
        attempts = (await s.execute(select(RequestAttempt))).scalars().all()
        reqs = (await s.execute(select(RoutingRequest))).scalars().all()
        assert m_row.failed_requests == 1
        assert m_row.consecutive_failures == 1
        assert len(attempts) == 1 and attempts[0].status == "failed"
        assert len(reqs) == 1 and reqs[0].status == "failed"
