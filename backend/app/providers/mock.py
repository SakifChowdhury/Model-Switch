"""
providers/mock.py
-----------------
Formal Mock Provider Adapter for testing, dry-runs, and harness evaluation.
"""

from __future__ import annotations

from typing import Any

from app.core.exceptions import ProviderRateLimitError, ProviderUnavailableError
from app.providers.base import (
    AdapterRegistry,
    BaseProviderAdapter,
    CompletionRequest,
    CompletionResponse,
    HealthCheckResult,
    ProviderModelInfo,
    TokenUsage,
)


@AdapterRegistry.register
class MockProviderAdapter(BaseProviderAdapter):
    """
    Formal mock adapter that simulates LLM completions without external HTTP calls.

    Behavior can be customized via extra_config:
      - response_text: str (default: "Mock completion from model '{model_id}'")
      - failure: bool or exception class/instance to raise
      - latency_ms: float (default: 10.0)
      - unhealthy: bool (default: False)
    """

    adapter_type: str = "mock"

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        # Verify API key if an env var is configured
        if self._api_key_env_var:
            _ = self._get_api_key()

        # Check for simulated failure
        failure = self._extra_config.get("failure")
        if failure:
            if isinstance(failure, Exception):
                raise failure
            if isinstance(failure, type) and issubclass(failure, Exception):
                raise failure(f"Simulated mock failure for model '{request.model_id}'")
            if failure in ("rate_limit", "account_rate_limit"):
                raise ProviderRateLimitError(
                    f"Simulated 429 rate limit for model '{request.model_id}'.",
                    provider="mock",
                    model_id=request.model_id,
                    retry_after_seconds=float(self._extra_config.get("retry_after_seconds", 60.0)),
                    scope="account" if failure == "account_rate_limit" else "model",
                )
            raise ProviderUnavailableError(
                f"Simulated mock failure for model '{request.model_id}'.",
                provider="mock",
                model_id=request.model_id,
            )

        text = self._extra_config.get(
            "response_text", f"Mock completion from model '{request.model_id}'."
        )
        tool_calls = self._extra_config.get("tool_calls")
        if tool_calls and any(m.role == "tool" for m in request.messages):
            # If a tool result was already returned, finish with text instead of looping.
            tool_calls = None
        if tool_calls:
            text = ""

        latency = float(self._extra_config.get("latency_ms", 10.0))

        prompt_len = sum(len(m.text_content().split()) for m in request.messages)
        completion_len = len(text.split())

        return CompletionResponse(
            content=text,
            model_id=request.model_id,
            provider="mock",
            finish_reason="tool_calls" if tool_calls else "stop",
            usage=TokenUsage(
                prompt_tokens=prompt_len,
                completion_tokens=completion_len,
                total_tokens=prompt_len + completion_len,
            ),
            latency_ms=latency,
            raw={"mock": True},
            success=True,
            tool_calls=tool_calls,
        )

    async def health_check(self, model_id: str) -> HealthCheckResult:
        is_unhealthy = self._extra_config.get("unhealthy", False)
        return HealthCheckResult(
            provider="mock",
            model_id=model_id,
            healthy=not is_unhealthy,
            latency_ms=5.0,
            error="Simulated unhealthy mock state" if is_unhealthy else None,
        )

    async def list_models(self) -> list[ProviderModelInfo]:
        return [
            ProviderModelInfo(
                model_id="mock-chat-v1",
                display_name="Mock Chat Model v1",
                capabilities=["chat", "fast"],
                context_window=4096,
            )
        ]
