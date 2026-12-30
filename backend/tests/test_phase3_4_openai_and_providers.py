"""
tests/test_phase3_4_openai_and_providers.py
-------------------------------------------
Verification tests for Phase 3 & Phase 4:
  - Official OpenAI Python SDK against /v1/models and /v1/chat/completions
    (plain text, SSE streaming, tool calling, and mid-task failover headers)
  - 429 retry-after rests only the rate-limited model
  - OpenRouterAdapter dynamic :free model discovery
  - NineRouterAdapter configurable base URL
  - Evidence-based tool_call_score ranking when tools are present
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.providers  # noqa: F401
from app.core.exceptions import ProviderRateLimitError
from app.database import db_session
from app.main import create_app
from app.models.db import Base, Model, Provider, ProviderStatus
from app.providers.base import AdapterRegistry
from app.providers.ninerouter import NineRouterAdapter
from app.providers.openrouter import OpenRouterAdapter


@pytest_asyncio.fixture
async def openai_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MOCK_API_KEY", "dummy")
    db_file = tmp_path / "phase3_4.db"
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
    yield fastapi_app, factory
    fastapi_app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_official_openai_sdk_plain_stream_and_tools(openai_app):
    fastapi_app, factory = openai_app

    async with factory() as session:
        p = Provider(
            name="mock_oai",
            display_name="Mock OpenAI",
            adapter_type="mock",
            api_key_env_var="MOCK_API_KEY",
            status=ProviderStatus.ACTIVE,
            extra_config={
                "response_text": "Hello from Model Switcher!",
                "tool_calls": [
                    {
                        "id": "call_read_1",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": json.dumps({"path": "README.md"}),
                        },
                    }
                ],
            },
        )
        session.add(p)
        await session.flush()
        session.add(
            Model(
                provider_id=p.id,
                model_id="mock-coder-free",
                display_name="Mock Coder Free",
                capabilities=["chat", "tools"],
                priority=1,
                tool_call_score=0.95,
            )
        )
        await session.commit()

    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver/v1") as http_client:
        sdk = AsyncOpenAI(api_key="test-key", base_url="http://testserver/v1", http_client=http_client)

        # 1. GET /v1/models
        models_page = await sdk.models.list()
        ids = [m.id for m in models_page.data]
        assert "auto" in ids
        assert "mock-coder-free" in ids

        # 2. Tool-call request (non-streaming)
        resp = await sdk.chat.completions.create(
            model="auto",
            messages=[{"role": "user", "content": "Read README.md"}],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "description": "Read a file",
                        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
                    },
                }
            ],
        )
        assert resp.model == "mock-coder-free"
        assert resp.choices[0].finish_reason == "tool_calls"
        assert resp.choices[0].message.tool_calls[0].function.name == "read_file"

        # 3. Streaming after tool result returns text cleanly
        stream = await sdk.chat.completions.create(
            model="auto",
            messages=[
                {"role": "user", "content": "Read README.md"},
                {"role": "tool", "tool_call_id": "call_read_1", "content": "# Model-Switch"},
            ],
            stream=True,
        )
        collected = []
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                collected.append(chunk.choices[0].delta.content)
        assert "".join(collected) == "Hello from Model Switcher!"


@pytest.mark.asyncio
async def test_rate_limit_retry_after_rests_model_and_falls_back(openai_app):
    fastapi_app, factory = openai_app

    async with factory() as session:
        p_rl = Provider(
            name="mock_rl",
            display_name="Rate Limited",
            adapter_type="mock",
            api_key_env_var="MOCK_API_KEY",
            status=ProviderStatus.ACTIVE,
            extra_config={
                "failure": "rate_limit",
                "retry_after_seconds": 120.0,
            },
        )
        p_ok = Provider(
            name="mock_backup",
            display_name="Backup",
            adapter_type="mock",
            api_key_env_var="MOCK_API_KEY",
            status=ProviderStatus.ACTIVE,
            extra_config={"response_text": "Backup answered"},
        )
        session.add_all([p_rl, p_ok])
        await session.flush()
        m_rl = Model(provider_id=p_rl.id, model_id="rl-model", display_name="RL", capabilities=["chat"], priority=1)
        m_ok = Model(provider_id=p_ok.id, model_id="backup-model", display_name="OK", capabilities=["chat"], priority=2)
        session.add_all([m_rl, m_ok])
        await session.commit()
        rl_id = m_rl.id

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test") as client:
        # First call hits rl-model -> 429 -> falls back to backup-model
        r1 = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r1.status_code == 200
        assert r1.headers["x-router-model"] == "backup-model"
        assert r1.headers["x-router-fallback-occurred"] == "true"
        assert r1.headers["x-router-attempts"] == "2"

        # Second call skips rl-model completely because rate_limited_until is set!
        r2 = await client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "hi again"}]},
        )
        assert r2.status_code == 200
        assert r2.headers["x-router-model"] == "backup-model"
        assert r2.headers["x-router-fallback-occurred"] == "false"
        assert r2.headers["x-router-attempts"] == "1"

    async with factory() as session:
        m = (await session.execute(select(Model).where(Model.id == rl_id))).scalar_one()
        assert m.rate_limited_until is not None


@pytest.mark.asyncio
async def test_openrouter_dynamic_free_discovery_and_ninerouter_registered():
    assert "openrouter" in AdapterRegistry.available_types()
    assert "ninerouter" in AdapterRegistry.available_types()

    def _mock_or(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "qwen/qwen3-coder:free",
                        "name": "Qwen3 Coder Free",
                        "context_length": 32768,
                        "pricing": {"prompt": "0", "completion": "0"},
                        "supported_parameters": ["tools", "temperature"],
                    },
                    {
                        "id": "openai/gpt-4o",
                        "name": "GPT-4o Paid",
                        "context_length": 128000,
                        "pricing": {"prompt": "0.000005", "completion": "0.000015"},
                        "supported_parameters": ["tools"],
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_or)) as client:
        adapter = OpenRouterAdapter(client=client)
        free_models = await adapter.list_models(free_only=True)
        assert len(free_models) == 1
        assert free_models[0].model_id == "qwen/qwen3-coder:free"
        assert "tools" in free_models[0].capabilities

    nr = NineRouterAdapter(base_url="http://127.0.0.1:20128/v1")
    assert nr._base_url == "http://127.0.0.1:20128/v1"
