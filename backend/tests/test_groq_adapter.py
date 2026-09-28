"""
tests/test_groq_adapter.py
--------------------------
Unit and integration tests for the Groq provider adapter and its integration
with ModelRouter.

Tests include:
- Successful completion and normalized response verification
- Error normalization: 401 (Auth), 429 (Rate limit), timeout, 503 (Server error), 404 (Not found)
- Malformed response handling (non-JSON, missing choices)
- Missing API key configuration handling
- Health check probes (healthy vs unhealthy)
- Model listing
- Full router -> Groq provider integration (success and failure paths)
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.exceptions import (
    AllModelsFailedError,
    ConfigurationError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.models.db import Base, Model, Provider, ProviderStatus, RequestAttempt, RoutingRequest
from app.providers.base import (
    AdapterRegistry,
    CompletionRequest,
    CompletionResponse,
    NormalizedMessage,
)
from app.providers.groq import GroqAdapter
from app.router.engine import ModelRouter
from app.schemas.models import ChatMessage, RouterRequest, RouterResponse


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def groq_chat_response_json() -> dict[str, Any]:
    return {
        "id": "chatcmpl-test-12345",
        "object": "chat.completion",
        "created": 1727500000,
        "model": "llama-3.1-8b-instant",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "A model router dynamically selects the optimal model for a task.",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 15,
            "completion_tokens": 12,
            "total_tokens": 27,
        },
    }


@pytest.fixture
def sample_request() -> CompletionRequest:
    return CompletionRequest(
        messages=[
            NormalizedMessage(role="user", content="Explain model routing."),
        ],
        model_id="llama-3.1-8b-instant",
        temperature=0.7,
        max_tokens=100,
    )


@pytest_asyncio.fixture
async def test_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session

    await engine.dispose()


# ─────────────────────────────────────────────────────────────────────────────
# Unit Tests: GroqAdapter
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_successful_request_normalization(
    monkeypatch, groq_chat_response_json, sample_request
):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_test_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        json=groq_chat_response_json,
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    response = await adapter.complete(sample_request)

    assert isinstance(response, CompletionResponse)
    assert response.provider == "groq"
    assert response.model_id == "llama-3.1-8b-instant"
    assert response.model == "llama-3.1-8b-instant"
    assert response.content == "A model router dynamically selects the optimal model for a task."
    assert response.generated_text == response.content
    assert response.finish_reason == "stop"
    assert response.latency_ms >= 0
    assert response.success is True
    assert response.error is None
    assert response.usage.prompt_tokens == 15
    assert response.usage.completion_tokens == 12
    assert response.usage.total_tokens == 27

    # Verify request payload sent to Groq
    call_args = mock_client.post.call_args
    sent_url = call_args[0][0]
    sent_json = call_args[1]["json"]
    sent_headers = call_args[1]["headers"]

    assert sent_url == "https://api.groq.com/openai/v1/chat/completions"
    assert sent_headers["Authorization"] == "Bearer gsk_dummy_test_key"
    assert sent_json["model"] == "llama-3.1-8b-instant"
    assert sent_json["temperature"] == 0.7
    assert sent_json["max_tokens"] == 100
    assert len(sent_json["messages"]) == 1


@pytest.mark.asyncio
async def test_auth_error_normalization(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "invalid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=401,
        json={"error": {"message": "Invalid API Key provided", "type": "invalid_request_error"}},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ProviderAuthError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.provider == "groq"
    assert exc_info.value.status_code == 401
    assert exc_info.value.retryable is False
    assert "Invalid API Key" in exc_info.value.message


@pytest.mark.asyncio
async def test_rate_limit_error_normalization(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=429,
        headers={"retry-after": "5"},
        json={"error": {"message": "Rate limit exceeded"}},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ProviderRateLimitError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.provider == "groq"
    assert exc_info.value.status_code == 429
    assert exc_info.value.retryable is True
    assert exc_info.value.retry_after_seconds == 5.0


@pytest.mark.asyncio
async def test_timeout_error_normalization(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post.side_effect = httpx.ReadTimeout("Connection timed out")

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ProviderTimeoutError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.provider == "groq"
    assert exc_info.value.status_code == 408
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_server_unavailable_error_normalization(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=503,
        text="Service Temporarily Unavailable",
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ProviderUnavailableError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.provider == "groq"
    assert exc_info.value.status_code == 503
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_model_not_found_error_normalization(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=404,
        json={"error": {"message": "Model not found"}},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ModelNotFoundError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.provider == "groq"
    assert exc_info.value.status_code == 404
    assert exc_info.value.retryable is False


@pytest.mark.asyncio
async def test_malformed_response_json_error(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        content=b"not-a-valid-json-response",
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ProviderError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.code == "malformed_response_error"


@pytest.mark.asyncio
async def test_malformed_response_empty_choices(monkeypatch, sample_request):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        json={"id": "cmpl-1", "choices": []},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    with pytest.raises(ProviderError) as exc_info:
        await adapter.complete(sample_request)

    assert exc_info.value.code == "malformed_response_error"


@pytest.mark.asyncio
async def test_missing_api_key_env_var_raises_configuration_error(monkeypatch, sample_request):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY")
    with pytest.raises(ConfigurationError) as exc_info:
        await adapter.complete(sample_request)

    assert "GROQ_API_KEY" in exc_info.value.message


@pytest.mark.asyncio
async def test_health_check_healthy(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        json={"id": "llama-3.1-8b-instant", "active": True},
        request=httpx.Request("GET", "https://api.groq.com/openai/v1/models/llama-3.1-8b-instant"),
    )
    mock_client.get.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    res = await adapter.health_check("llama-3.1-8b-instant")

    assert res.healthy is True
    assert res.provider == "groq"
    assert res.model_id == "llama-3.1-8b-instant"
    assert res.latency_ms is not None


@pytest.mark.asyncio
async def test_health_check_unhealthy(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=404,
        text="Model not found",
        request=httpx.Request("GET", "https://api.groq.com/openai/v1/models/unknown-model"),
    )
    mock_client.get.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    res = await adapter.health_check("unknown-model")

    assert res.healthy is False
    assert "HTTP 404" in (res.error or "")


@pytest.mark.asyncio
async def test_list_models(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "valid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        json={
            "data": [
                {"id": "llama-3.1-8b-instant", "context_window": 131072, "owned_by": "meta"},
                {"id": "llama3-70b-8192", "context_window": 8192, "owned_by": "meta"},
            ]
        },
        request=httpx.Request("GET", "https://api.groq.com/openai/v1/models"),
    )
    mock_client.get.return_value = mock_resp

    adapter = GroqAdapter(api_key_env_var="GROQ_API_KEY", client=mock_client)
    models = await adapter.list_models()

    assert len(models) == 2
    assert models[0].model_id == "llama-3.1-8b-instant"
    assert models[0].context_window == 131072
    assert "chat" in models[0].capabilities


# ─────────────────────────────────────────────────────────────────────────────
# Integration Tests: ModelRouter -> GroqAdapter
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_router_groq_integration_success(
    monkeypatch, test_session, groq_chat_response_json
):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_integration_key")

    # Seed provider and model in DB
    provider = Provider(
        name="groq",
        display_name="Groq Cloud",
        adapter_type="groq",
        api_key_env_var="GROQ_API_KEY",
        status=ProviderStatus.ACTIVE,
    )
    test_session.add(provider)
    await test_session.flush()

    model = Model(
        provider_id=provider.id,
        model_id="llama-3.1-8b-instant",
        display_name="Llama 3.1 8B Instant",
        capabilities=["chat"],
        priority=1,
        is_enabled=True,
    )
    test_session.add(model)
    await test_session.commit()

    # Mock GroqAdapter's HTTP client
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        json=groq_chat_response_json,
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    # Intercept AdapterRegistry.build to attach mock client
    orig_build = AdapterRegistry.build

    def mock_build(adapter_type, **kwargs):
        if adapter_type == "groq":
            return GroqAdapter(client=mock_client, **kwargs)
        return orig_build(adapter_type, **kwargs)

    monkeypatch.setattr(AdapterRegistry, "build", mock_build)

    router = ModelRouter(session=test_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello, Groq!")],
        capability="chat",
        model="llama-3.1-8b-instant",
    )

    response = await router.route(request)

    assert isinstance(response, RouterResponse)
    assert response.success is True
    assert response.provider == "groq"
    assert response.model_id == "llama-3.1-8b-instant"
    assert response.model == "llama-3.1-8b-instant"
    assert response.content == "A model router dynamically selects the optimal model for a task."
    assert response.generated_text == response.content
    assert response.fallback_occurred is False
    assert len(response.fallback_chain) == 1
    assert response.fallback_chain[0].status == "success"

    # Verify database state updated
    refreshed_model = (
        await test_session.execute(select(Model).where(Model.id == model.id))
    ).scalar_one()
    assert refreshed_model.total_requests == 1
    assert refreshed_model.successful_requests == 1
    assert refreshed_model.failed_requests == 0
    assert refreshed_model.total_tokens_used == 27


@pytest.mark.asyncio
async def test_router_groq_integration_failure(monkeypatch, test_session):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_integration_key")

    # Seed provider and model in DB
    provider = Provider(
        name="groq",
        display_name="Groq Cloud",
        adapter_type="groq",
        api_key_env_var="GROQ_API_KEY",
        status=ProviderStatus.ACTIVE,
    )
    test_session.add(provider)
    await test_session.flush()

    model = Model(
        provider_id=provider.id,
        model_id="llama-3.1-8b-instant",
        display_name="Llama 3.1 8B Instant",
        capabilities=["chat"],
        priority=1,
        is_enabled=True,
    )
    test_session.add(model)
    await test_session.commit()

    # Mock client to simulate an authentication failure
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=401,
        json={"error": {"message": "Invalid API Key"}},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    mock_client.post.return_value = mock_resp

    orig_build = AdapterRegistry.build

    def mock_build(adapter_type, **kwargs):
        if adapter_type == "groq":
            return GroqAdapter(client=mock_client, **kwargs)
        return orig_build(adapter_type, **kwargs)

    monkeypatch.setattr(AdapterRegistry, "build", mock_build)

    router = ModelRouter(session=test_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello, Groq!")],
        capability="chat",
    )

    with pytest.raises(AllModelsFailedError) as exc_info:
        await router.route(request)

    assert "groq/llama-3.1-8b-instant" in exc_info.value.attempted

    # Verify model failure stats in DB
    refreshed_model = (
        await test_session.execute(select(Model).where(Model.id == model.id))
    ).scalar_one()
    assert refreshed_model.total_requests == 1
    assert refreshed_model.successful_requests == 0
    assert refreshed_model.failed_requests == 1
    assert refreshed_model.consecutive_failures == 1
