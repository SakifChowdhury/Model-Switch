"""
tests/test_google_adapter.py
-----------------------------
Unit and integration tests for the Google Gemini provider adapter and
cross-provider fallback between Groq and Gemini.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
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
from app.models.db import Base, Model, Provider, ProviderStatus
from app.providers.google import GoogleAdapter
from app.providers.groq import GroqAdapter
from app.providers.base import CompletionRequest, NormalizedMessage
from app.router.engine import ModelRouter
from app.schemas.models import ChatMessage, RouterRequest


# ─────────────────────────────────────────────────────────────────────────────
# Unit tests for GoogleAdapter
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_google_successful_response_normalization(monkeypatch):
    """Verify GoogleAdapter normalizes a standard 200 generateContent response."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")

    mock_json = {
        "candidates": [
            {
                "content": {
                    "parts": [{"text": "Hello from Gemini 2.5 Flash!"}],
                    "role": "model",
                },
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 15,
            "candidatesTokenCount": 25,
            "totalTokenCount": 40,
        },
    }

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=200,
        json=mock_json,
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    req = CompletionRequest(
        messages=[NormalizedMessage(role="user", content="Hi Gemini")],
        model_id="gemini-2.5-flash",
    )

    response = await adapter.complete(req)

    assert response.success is True
    assert response.content == "Hello from Gemini 2.5 Flash!"
    assert response.model_id == "gemini-2.5-flash"
    assert response.provider == "google"
    assert response.finish_reason == "STOP"
    assert response.usage.prompt_tokens == 15
    assert response.usage.completion_tokens == 25
    assert response.usage.total_tokens == 40
    assert response.latency_ms >= 0


    # Verify request payload format sent to Google
    mock_client.post.assert_called_once()
    call_kwargs = mock_client.post.call_args.kwargs
    sent_payload = call_kwargs["json"]
    sent_headers = call_kwargs["headers"]

    assert sent_headers["x-goog-api-key"] == "test_gemini_key"
    assert sent_payload["contents"][0]["role"] == "user"
    assert sent_payload["contents"][0]["parts"][0]["text"] == "Hi Gemini"


@pytest.mark.asyncio
async def test_google_system_message_formatting(monkeypatch):
    """Verify system messages are formatted into systemInstruction."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    mock_json = {
        "candidates": [
            {
                "content": {"parts": [{"text": "Response text"}]},
                "finishReason": "STOP",
            }
        ]
    }
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post.return_value = httpx.Response(
        status_code=200,
        json=mock_json,
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    req = CompletionRequest(
        messages=[
            NormalizedMessage(role="system", content="You are a helpful assistant."),
            NormalizedMessage(role="user", content="Hello"),
        ],
        model_id="gemini-2.5-flash",
        temperature=0.7,
        max_tokens=200,
    )

    await adapter.complete(req)

    sent_payload = mock_client.post.call_args.kwargs["json"]
    assert sent_payload["systemInstruction"]["parts"][0]["text"] == "You are a helpful assistant."
    assert sent_payload["contents"][0]["role"] == "user"
    assert sent_payload["generationConfig"]["temperature"] == 0.7
    assert sent_payload["generationConfig"]["maxOutputTokens"] == 200


@pytest.mark.asyncio
async def test_google_auth_error_normalization(monkeypatch):
    """400/401/403 with invalid API key maps to ProviderAuthError."""
    monkeypatch.setenv("GEMINI_API_KEY", "invalid_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=400,
        json={"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    req = CompletionRequest(messages=[NormalizedMessage(role="user", content="Test")], model_id="gemini-2.5-flash")

    with pytest.raises(ProviderAuthError) as exc_info:
        await adapter.complete(req)

    assert exc_info.value.provider == "google"
    assert exc_info.value.retryable is False


@pytest.mark.asyncio
async def test_google_rate_limit_error_normalization(monkeypatch):
    """429 RESOURCE_EXHAUSTED maps to ProviderRateLimitError."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = httpx.Response(
        status_code=429,
        json={"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )
    mock_client.post.return_value = mock_resp

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    req = CompletionRequest(messages=[NormalizedMessage(role="user", content="Test")], model_id="gemini-2.5-flash")

    with pytest.raises(ProviderRateLimitError) as exc_info:
        await adapter.complete(req)

    assert exc_info.value.provider == "google"
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_google_timeout_error_normalization(monkeypatch):
    """httpx.TimeoutException maps to ProviderTimeoutError."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post.side_effect = httpx.ReadTimeout("Read timed out")

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    req = CompletionRequest(messages=[NormalizedMessage(role="user", content="Test")], model_id="gemini-2.5-flash")

    with pytest.raises(ProviderTimeoutError) as exc_info:
        await adapter.complete(req)

    assert exc_info.value.provider == "google"
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_google_malformed_response_json(monkeypatch):
    """Non-JSON response raises ProviderError."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.post.return_value = httpx.Response(
        status_code=200,
        text="<html>502 Bad Gateway</html>",
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    req = CompletionRequest(messages=[NormalizedMessage(role="user", content="Test")], model_id="gemini-2.5-flash")

    with pytest.raises(ProviderError) as exc_info:
        await adapter.complete(req)

    assert exc_info.value.code == "malformed_response_error"


@pytest.mark.asyncio
async def test_google_missing_api_key_raises_configuration_error(monkeypatch):
    """Missing env var raises ConfigurationError."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY")

    req = CompletionRequest(messages=[NormalizedMessage(role="user", content="Hi")], model_id="gemini-2.5-flash")
    with pytest.raises(ConfigurationError):
        await adapter.complete(req)


@pytest.mark.asyncio
async def test_google_health_check(monkeypatch):
    """health_check queries GET /models/{model_id}."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.return_value = httpx.Response(
        status_code=200,
        json={"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash"},
        request=httpx.Request("GET", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash"),
    )

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    res = await adapter.health_check("gemini-2.5-flash")

    assert res.healthy is True
    assert res.provider == "google"
    assert res.model_id == "gemini-2.5-flash"


@pytest.mark.asyncio
async def test_google_list_models(monkeypatch):
    """list_models queries GET /models and returns list of ProviderModelInfo."""
    monkeypatch.setenv("GEMINI_API_KEY", "test_key")

    mock_json = {
        "models": [
            {
                "name": "models/gemini-2.5-flash",
                "displayName": "Gemini 2.5 Flash",
                "inputTokenLimit": 1048576,
                "supportedGenerationMethods": ["generateContent"],
            }
        ]
    }
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.get.return_value = httpx.Response(
        status_code=200,
        json=mock_json,
        request=httpx.Request("GET", "https://generativelanguage.googleapis.com/v1beta/models"),
    )

    adapter = GoogleAdapter(api_key_env_var="GEMINI_API_KEY", client=mock_client)
    models = await adapter.list_models()

    assert len(models) == 1
    assert models[0].model_id == "gemini-2.5-flash"
    assert models[0].display_name == "Gemini 2.5 Flash"
    assert models[0].context_window == 1048576


# ─────────────────────────────────────────────────────────────────────────────
# Integration & Cross-Provider Fallback Tests (Groq <-> Gemini)
# ─────────────────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def groq_and_gemini_db_session():
    """Create in-memory DB with registered Groq and Google providers and models."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        # Register Groq Provider & Model
        groq_p = Provider(name="groq", display_name="Groq", adapter_type="groq", api_key_env_var="GROQ_API_KEY", status=ProviderStatus.ACTIVE)
        session.add(groq_p)
        await session.flush()

        groq_m = Model(
            provider_id=groq_p.id,
            model_id="llama-3.1-8b-instant",
            display_name="Groq Llama 3.1",
            capabilities=["chat", "fast"],
            priority=1,  # Lower priority number = tried first
            is_enabled=True,
        )
        session.add(groq_m)

        # Register Google Provider & Model
        google_p = Provider(name="google", display_name="Google Gemini", adapter_type="google", api_key_env_var="GEMINI_API_KEY", status=ProviderStatus.ACTIVE)
        session.add(google_p)
        await session.flush()

        google_m = Model(
            provider_id=google_p.id,
            model_id="gemini-2.5-flash",
            display_name="Google Gemini 2.5 Flash",
            capabilities=["chat", "fast"],
            priority=2,  # Higher priority number = fallback choice
            is_enabled=True,
        )
        session.add(google_m)
        await session.commit()

        yield session

    await engine.dispose()


@pytest.mark.asyncio
async def test_cross_provider_fallback_groq_fails_gemini_succeeds(groq_and_gemini_db_session, monkeypatch):
    """
    Test scenario:
      1. Groq (priority 1) fails with rate limit error.
      2. Router automatically falls back to Gemini (priority 2).
      3. Gemini succeeds and returns normalized response.
    """
    monkeypatch.setenv("GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setenv("GEMINI_API_KEY", "mock_gemini_key")

    # Mock GroqAdapter to fail with 429 RateLimitError
    groq_mock_client = AsyncMock(spec=httpx.AsyncClient)
    groq_mock_client.post.return_value = httpx.Response(
        status_code=429,
        json={"error": {"message": "Groq rate limit exceeded"}},
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )

    # Mock GoogleAdapter to succeed with 200 OK
    google_mock_client = AsyncMock(spec=httpx.AsyncClient)
    google_mock_client.post.return_value = httpx.Response(
        status_code=200,
        json={
            "candidates": [{"content": {"parts": [{"text": "Hello from Gemini fallback!"}]},"finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 20, "totalTokenCount": 30},
        },
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )

    orig_groq_init = GroqAdapter.__init__
    def mock_groq_init(self, *args, **kwargs):
        kwargs["client"] = groq_mock_client
        orig_groq_init(self, *args, **kwargs)

    orig_google_init = GoogleAdapter.__init__
    def mock_google_init(self, *args, **kwargs):
        kwargs["client"] = google_mock_client
        orig_google_init(self, *args, **kwargs)

    monkeypatch.setattr(GroqAdapter, "__init__", mock_groq_init)
    monkeypatch.setattr(GoogleAdapter, "__init__", mock_google_init)

    router = ModelRouter(session=groq_and_gemini_db_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello router!")],
        capability="chat",
    )

    response = await router.route(request)

    assert response.success is True
    assert response.provider == "google"
    assert response.model_id == "gemini-2.5-flash"
    assert response.generated_text == "Hello from Gemini fallback!"
    assert response.fallback_occurred is True
    assert len(response.fallback_chain) == 2
    assert response.fallback_chain[0].provider == "groq"
    assert response.fallback_chain[0].status == "failed"
    assert response.fallback_chain[1].provider == "google"
    assert response.fallback_chain[1].status == "success"


@pytest.mark.asyncio
async def test_cross_provider_fallback_gemini_fails_groq_succeeds(groq_and_gemini_db_session, monkeypatch):
    """
    Test scenario:
      1. We change priority so Gemini (priority 1) is selected first.
      2. Gemini fails with network error / 503.
      3. Router automatically falls back to Groq (priority 2).
      4. Groq succeeds.
    """
    monkeypatch.setenv("GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setenv("GEMINI_API_KEY", "mock_gemini_key")

    # Swap priorities in DB session so Gemini is tried first
    from sqlalchemy import select
    res = await groq_and_gemini_db_session.execute(select(Model))
    models = res.scalars().all()
    for m in models:
        if m.provider.name == "google":
            m.priority = 1
        elif m.provider.name == "groq":
            m.priority = 2
    await groq_and_gemini_db_session.commit()

    # Mock GoogleAdapter to fail with 503
    google_mock_client = AsyncMock(spec=httpx.AsyncClient)
    google_mock_client.post.return_value = httpx.Response(
        status_code=503,
        json={"error": {"message": "Google Gemini unavailable"}},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )

    # Mock GroqAdapter to succeed with 200
    groq_mock_client = AsyncMock(spec=httpx.AsyncClient)
    groq_mock_client.post.return_value = httpx.Response(
        status_code=200,
        json={
            "id": "chatcmpl-groq-fallback",
            "model": "llama-3.1-8b-instant",
            "choices": [{"message": {"role": "assistant", "content": "Hello from Groq fallback!"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 18, "total_tokens": 30},
        },
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )

    orig_groq_init = GroqAdapter.__init__
    def mock_groq_init(self, *args, **kwargs):
        kwargs["client"] = groq_mock_client
        orig_groq_init(self, *args, **kwargs)

    orig_google_init = GoogleAdapter.__init__
    def mock_google_init(self, *args, **kwargs):
        kwargs["client"] = google_mock_client
        orig_google_init(self, *args, **kwargs)

    monkeypatch.setattr(GroqAdapter, "__init__", mock_groq_init)
    monkeypatch.setattr(GoogleAdapter, "__init__", mock_google_init)

    router = ModelRouter(session=groq_and_gemini_db_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello router!")],
        capability="chat",
    )

    response = await router.route(request)

    assert response.success is True
    assert response.provider == "groq"
    assert response.model_id == "llama-3.1-8b-instant"
    assert response.generated_text == "Hello from Groq fallback!"
    assert response.fallback_occurred is True
    assert len(response.fallback_chain) == 2
    assert response.fallback_chain[0].provider == "google"
    assert response.fallback_chain[0].status == "failed"
    assert response.fallback_chain[1].provider == "groq"
    assert response.fallback_chain[1].status == "success"

