"""
tests/test_harness_agnostic.py
------------------------------
Comprehensive verification of the Harness-Agnostic architecture:
- Standard versioned API contract (/api/v1/chat/completions and /api/v1/router/chat)
- Capability-based model selection (requirements dict and list)
- Explicit model selection
- Multi-provider fallback on rate limits and timeouts
- Error handling and normalization
- Input validation on requests
- Normalized response schema guarantees
- Complete decoupling from external harnesses (pass-through metadata)
"""

from __future__ import annotations

from typing import Any
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.exceptions import (
    AllModelsFailedError,
    NoEligibleModelError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.main import create_app
from app.models.db import Base, Model, Provider, ProviderStatus
from app.providers.base import (
    AdapterRegistry,
    BaseProviderAdapter,
    CompletionRequest,
    CompletionResponse,
    HealthCheckResult,
    ProviderModelInfo,
    TokenUsage,
)
from app.router.engine import ModelRouter
from app.schemas.models import ChatMessage, RouterRequest, RouterResponse


# ─────────────────────────────────────────────────────────────────────────────
# Mock Provider Adapters (pure abstractions, zero external calls)
# ─────────────────────────────────────────────────────────────────────────────

@AdapterRegistry.register
class MockAlphaAdapter(BaseProviderAdapter):
    adapter_type: str = "mock_alpha"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.should_fail: str | None = None
        self.response_text: str = "Response from Provider Alpha"

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        if self.should_fail == "rate_limit":
            raise ProviderRateLimitError(
                "Alpha rate limit hit",
                provider=self.adapter_type,
                model_id=request.model_id,
                retry_after_seconds=2.0,
            )
        elif self.should_fail == "timeout":
            raise ProviderTimeoutError(
                "Alpha timed out",
                provider=self.adapter_type,
                model_id=request.model_id,
            )
        elif self.should_fail == "unavailable":
            raise ProviderUnavailableError(
                "Alpha service down",
                provider=self.adapter_type,
                model_id=request.model_id,
            )

        return CompletionResponse(
            content=self.response_text,
            model_id=request.model_id,
            provider=self.adapter_type,
            finish_reason="stop",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=15, total_tokens=25),
            latency_ms=12.5,
            success=True,
        )

    async def health_check(self, model_id: str) -> HealthCheckResult:
        return HealthCheckResult(provider=self.adapter_type, model_id=model_id, healthy=True)

    async def list_models(self) -> list[ProviderModelInfo]:
        return []


@AdapterRegistry.register
class MockBetaAdapter(BaseProviderAdapter):
    adapter_type: str = "mock_beta"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.should_fail: str | None = None
        self.response_text: str = "Response from Provider Beta"

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        if self.should_fail == "unavailable":
            raise ProviderUnavailableError(
                "Beta service down",
                provider=self.adapter_type,
                model_id=request.model_id,
            )

        return CompletionResponse(
            content=self.response_text,
            model_id=request.model_id,
            provider=self.adapter_type,
            finish_reason="stop",
            usage=TokenUsage(prompt_tokens=14, completion_tokens=22, total_tokens=36),
            latency_ms=18.0,
            success=True,
        )

    async def health_check(self, model_id: str) -> HealthCheckResult:
        return HealthCheckResult(provider=self.adapter_type, model_id=model_id, healthy=True)

    async def list_models(self) -> list[ProviderModelInfo]:
        return []


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def multi_provider_session():
    """Sets up an in-memory database with two providers and four models."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        # Provider Alpha
        prov_alpha = Provider(
            name="alpha",
            display_name="Provider Alpha",
            adapter_type="mock_alpha",
            api_key_env_var="ALPHA_API_KEY",
            status=ProviderStatus.ACTIVE,
        )
        # Provider Beta
        prov_beta = Provider(
            name="beta",
            display_name="Provider Beta",
            adapter_type="mock_beta",
            api_key_env_var="BETA_API_KEY",
            status=ProviderStatus.ACTIVE,
        )
        session.add_all([prov_alpha, prov_beta])
        await session.flush()

        # Model 1: Alpha Fast Chat (Priority 1)
        m1 = Model(
            provider_id=prov_alpha.id,
            model_id="alpha-chat-fast",
            display_name="Alpha Fast",
            capabilities=["chat", "fast"],
            priority=1,
            is_enabled=True,
        )
        # Model 2: Alpha Code & Reasoning (Priority 5)
        m2 = Model(
            provider_id=prov_alpha.id,
            model_id="alpha-code-expert",
            display_name="Alpha Code",
            capabilities=["chat", "coding", "reasoning"],
            priority=5,
            is_enabled=True,
        )
        # Model 3: Beta General (Priority 2)
        m3 = Model(
            provider_id=prov_beta.id,
            model_id="beta-general",
            display_name="Beta General",
            capabilities=["chat", "coding"],
            priority=2,
            is_enabled=True,
        )
        # Model 4: Beta Vision (Priority 1)
        m4 = Model(
            provider_id=prov_beta.id,
            model_id="beta-vision-omni",
            display_name="Beta Vision",
            capabilities=["chat", "vision", "coding"],
            priority=1,
            is_enabled=True,
        )
        session.add_all([m1, m2, m3, m4])
        await session.commit()

        yield session

    await engine.dispose()


# ─────────────────────────────────────────────────────────────────────────────
# 1. Capability-Based Selection Tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_capability_based_selection_boolean_map(multi_provider_session, monkeypatch):
    """
    Any external harness can request capabilities via a boolean map:
    {"coding": true, "reasoning": true, "vision": false}
    The router determines the model matching all required capabilities.
    """
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    router = ModelRouter(session=multi_provider_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Solve this algorithmic theorem.")],
        requirements={"coding": True, "reasoning": True, "vision": False},
        metadata={"caller_harness": "ResearchAgent", "step": 1},
    )

    response = await router.route(request)

    # Only alpha-code-expert has both 'coding' and 'reasoning'
    assert response.provider == "alpha"
    assert response.model_id == "alpha-code-expert"
    assert response.model == "alpha-code-expert"
    assert response.success is True
    assert response.status == "success"
    assert response.metadata == {"caller_harness": "ResearchAgent", "step": 1}


@pytest.mark.asyncio
async def test_capability_based_selection_required_list(multi_provider_session, monkeypatch):
    """External harness can request capabilities as an explicit list."""
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    router = ModelRouter(session=multi_provider_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Analyze this architecture diagram.")],
        required_capabilities=["vision"],
    )

    response = await router.route(request)

    # Only beta-vision-omni has 'vision'
    assert response.provider == "beta"
    assert response.model_id == "beta-vision-omni"
    assert response.fallback_occurred is False


@pytest.mark.asyncio
async def test_capability_based_selection_no_match_raises(multi_provider_session):
    """When no registered models satisfy requested capabilities, router raises NoEligibleModelError."""
    router = ModelRouter(session=multi_provider_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Synthesize audio.")],
        requirements={"audio_synthesis": True},
    )

    with pytest.raises(NoEligibleModelError) as exc_info:
        await router.route(request)

    assert "audio_synthesis" in (exc_info.value.capability or "")


# ─────────────────────────────────────────────────────────────────────────────
# 2. Explicit Model Selection Tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_explicit_model_selection(multi_provider_session, monkeypatch):
    """
    When an external harness explicitly requests a model by name, the router
    routes to that exact model, bypassing priority rankings.
    """
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    router = ModelRouter(session=multi_provider_session)
    # alpha-code-expert is priority 5, whereas alpha-chat-fast is priority 1
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Fix this bug.")],
        model="alpha-code-expert",
    )

    response = await router.route(request)

    assert response.provider == "alpha"
    assert response.model_id == "alpha-code-expert"
    assert response.fallback_occurred is False


# ─────────────────────────────────────────────────────────────────────────────
# 3. Multi-Provider Fallback & Fault Tolerance Tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_multi_provider_fallback_on_rate_limit(multi_provider_session, monkeypatch):
    """
    If the first-ranked provider hits a rate limit (429), the router
    transparently falls back to an eligible model on another provider.
    """
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    # Force Alpha adapter to raise rate limit
    alpha_inst = MockAlphaAdapter(api_key_env_var="ALPHA_API_KEY")
    alpha_inst.should_fail = "rate_limit"

    beta_inst = MockBetaAdapter(api_key_env_var="BETA_API_KEY")

    def mock_build(adapter_type, **kwargs):
        if adapter_type == "mock_alpha":
            return alpha_inst
        elif adapter_type == "mock_beta":
            return beta_inst
        return AdapterRegistry._registry[adapter_type](**kwargs)

    monkeypatch.setattr(AdapterRegistry, "build", mock_build)

    router = ModelRouter(session=multi_provider_session)
    # Request capability 'chat': alpha-chat-fast (prio 1) fails -> falls back to beta-vision-omni (prio 1) or beta-general (prio 2)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello")],
        capability="chat",
    )

    response = await router.route(request)

    assert response.success is True
    assert response.provider == "beta"
    assert response.fallback_occurred is True
    assert len(response.fallback_chain) >= 2
    # Verify first attempt was logged as failed with error code
    assert response.fallback_chain[0].provider == "alpha"
    assert response.fallback_chain[0].status == "failed"
    assert response.fallback_chain[0].error_code == "provider_rate_limit_error"
    # Verify second attempt succeeded
    assert response.fallback_chain[1].provider == "beta"
    assert response.fallback_chain[1].status == "success"


@pytest.mark.asyncio
async def test_multi_provider_fallback_on_timeout(multi_provider_session, monkeypatch):
    """
    If the primary provider times out, the router automatically falls back
    to the next candidate provider.
    """
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    alpha_inst = MockAlphaAdapter(api_key_env_var="ALPHA_API_KEY")
    alpha_inst.should_fail = "timeout"

    beta_inst = MockBetaAdapter(api_key_env_var="BETA_API_KEY")

    def mock_build(adapter_type, **kwargs):
        if adapter_type == "mock_alpha":
            return alpha_inst
        return beta_inst

    monkeypatch.setattr(AdapterRegistry, "build", mock_build)

    router = ModelRouter(session=multi_provider_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello")],
        capability="chat",
    )

    response = await router.route(request)

    assert response.success is True
    assert response.provider == "beta"
    assert response.fallback_occurred is True
    assert response.fallback_chain[0].error_code == "provider_timeout_error"


@pytest.mark.asyncio
async def test_all_providers_fail_raises_all_models_failed(multi_provider_session, monkeypatch):
    """When every candidate across providers fails, AllModelsFailedError is raised."""
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    alpha_inst = MockAlphaAdapter(api_key_env_var="ALPHA_API_KEY")
    alpha_inst.should_fail = "unavailable"
    beta_inst = MockBetaAdapter(api_key_env_var="BETA_API_KEY")
    beta_inst.should_fail = "unavailable"

    def mock_build(adapter_type, **kwargs):
        return alpha_inst if adapter_type == "mock_alpha" else beta_inst

    monkeypatch.setattr(AdapterRegistry, "build", mock_build)

    router = ModelRouter(session=multi_provider_session)
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Hello")],
        capability="chat",
    )

    with pytest.raises(AllModelsFailedError) as exc_info:
        await router.route(request)

    assert len(exc_info.value.attempted) > 0


# ─────────────────────────────────────────────────────────────────────────────
# 4. Request Validation Tests
# ─────────────────────────────────────────────────────────────────────────────

def test_request_validation_empty_messages():
    """Request with empty messages list must be rejected by Pydantic validation."""
    with pytest.raises(ValidationError):
        RouterRequest(messages=[])


def test_request_validation_invalid_temperature():
    """Temperature outside [0.0, 2.0] must be rejected."""
    with pytest.raises(ValidationError):
        RouterRequest(
            messages=[ChatMessage(role="user", content="hi")],
            temperature=2.5,
        )


def test_request_validation_invalid_max_tokens():
    """Max tokens < 1 must be rejected."""
    with pytest.raises(ValidationError):
        RouterRequest(
            messages=[ChatMessage(role="user", content="hi")],
            max_tokens=0,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 5. Normalized Response Schema Verification
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_normalized_response_contract(multi_provider_session, monkeypatch):
    """
    Verify the response contains all provider-neutral fields expected
    by any external caller/harness.
    """
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    router = ModelRouter(session=multi_provider_session)
    metadata_payload = {
        "harness_id": "auto-coder-v3",
        "session_id": "sess-abc-123",
        "task": "code_generation",
    }
    request = RouterRequest(
        messages=[ChatMessage(role="user", content="Write a function.")],
        capability="chat",
        metadata=metadata_payload,
    )

    resp: RouterResponse = await router.route(request)

    # Core content fields
    assert resp.content == "Response from Provider Alpha"
    assert resp.generated_text == resp.content

    # Model and Provider provenance
    assert resp.provider == "alpha"
    assert resp.model_id == "alpha-chat-fast"
    assert resp.model == "alpha-chat-fast"

    # Execution telemetry
    assert resp.latency_ms >= 0.0
    assert resp.usage.prompt_tokens == 10
    assert resp.usage.completion_tokens == 15
    assert resp.usage.total_tokens == 25
    assert resp.finish_reason == "stop"

    # Status & Fallback
    assert resp.success is True
    assert resp.status == "success"
    assert resp.error is None
    assert resp.fallback_occurred is False
    assert len(resp.fallback_chain) == 1

    # Pass-through metadata
    assert resp.metadata == metadata_payload


# ─────────────────────────────────────────────────────────────────────────────
# 6. HTTP API Endpoint Tests (/api/v1/chat/completions & /api/v1/router/chat)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_api_chat_completions_endpoint(multi_provider_session, monkeypatch):
    """
    External harnesses integrate via standard HTTP POST to /api/v1/chat/completions.
    Verify both /api/v1/chat/completions and /api/v1/router/chat return valid responses.
    """
    monkeypatch.setenv("ALPHA_API_KEY", "test_key")
    monkeypatch.setenv("BETA_API_KEY", "test_key")

    app = create_app()

    # Override db_session dependency to use multi_provider_session
    from app.database import db_session

    async def override_db():
        yield multi_provider_session

    app.dependency_overrides[db_session] = override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Test POST /api/v1/chat/completions (standard harness contract)
        payload = {
            "messages": [{"role": "user", "content": "Hello from an external harness!"}],
            "requirements": {"fast": True},
            "temperature": 0.5,
            "metadata": {"harness": "ExternalAgentSystem", "correlation_id": "cor-999"},
        }

        resp = await client.post("/api/v1/chat/completions", json=payload)
        assert resp.status_code == 200
        data = resp.json()

        assert data["success"] is True
        assert data["status"] == "success"
        assert data["provider"] == "alpha"
        assert data["model_id"] == "alpha-chat-fast"
        assert "generated_text" in data
        assert data["metadata"]["correlation_id"] == "cor-999"

        # 2. Test POST /api/v1/router/chat (backwards-compatible alias)
        resp_alias = await client.post("/api/v1/router/chat", json=payload)
        assert resp_alias.status_code == 200
        data_alias = resp_alias.json()
        assert data_alias["provider"] == "alpha"
        assert data_alias["success"] is True


def test_openapi_schema_no_duplicate_operation_ids():
    """Verify that generated OpenAPI documentation contains no duplicate operation IDs."""
    app = create_app()
    openapi_schema = app.openapi()

    operation_ids: list[str] = []
    for path, methods in openapi_schema.get("paths", {}).items():
        for method, spec in methods.items():
            if isinstance(spec, dict) and "operationId" in spec:
                op_id = spec["operationId"]
                operation_ids.append(op_id)

    duplicates = [op_id for op_id in set(operation_ids) if operation_ids.count(op_id) > 1]
    assert not duplicates, f"Duplicate OpenAPI operation IDs found: {duplicates}"


@pytest.mark.asyncio
async def test_api_chat_completions_no_eligible_model_centralized_error(multi_provider_session):
    """Verify that NoEligibleModelError is formatted correctly by main.py's global exception handler."""
    app = create_app()

    from app.database import db_session

    async def override_db():
        yield multi_provider_session

    app.dependency_overrides[db_session] = override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        payload = {
            "messages": [{"role": "user", "content": "Test non-existent capability"}],
            "requirements": {"non_existent_capability": True},
        }
        resp = await client.post("/api/v1/chat/completions", json=payload)
        assert resp.status_code == 503
        data = resp.json()
        assert "error" in data
        assert data["error"]["code"] == "no_eligible_model"


@pytest.mark.asyncio
async def test_formal_mock_provider_adapter():
    """Verify that MockProviderAdapter registered as 'mock' functions properly."""
    from app.providers.base import AdapterRegistry, CompletionRequest, NormalizedMessage

    adapter = AdapterRegistry.build(
        adapter_type="mock",
        api_key_env_var="",
        extra_config={"response_text": "Hello from formal MockProviderAdapter"},
    )
    req = CompletionRequest(
        messages=[NormalizedMessage(role="user", content="Test prompt")],
        model_id="mock-chat-v1",
    )
    resp = await adapter.complete(req)
    assert resp.success is True
    assert resp.content == "Hello from formal MockProviderAdapter"
    assert resp.provider == "mock"

    health = await adapter.health_check("mock-chat-v1")
    assert health.healthy is True

