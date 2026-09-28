"""
providers/groq.py
-----------------
Concrete provider adapter for Groq's API.

Groq offers an OpenAI-compatible REST API with a generous free tier
(no credit card required) supporting high-performance open models such as
Llama 3.1 8B Instant (model id: 'llama-3.1-8b-instant').

All provider-specific request/response serialization and error translation
are fully encapsulated inside this adapter.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

from app.core.exceptions import (
    ModelNotFoundError,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers.base import (
    AdapterRegistry,
    BaseProviderAdapter,
    CompletionRequest,
    CompletionResponse,
    HealthCheckResult,
    ProviderModelInfo,
    TokenUsage,
)

logger = logging.getLogger(__name__)


@AdapterRegistry.register
class GroqAdapter(BaseProviderAdapter):
    """
    Adapter for the Groq Cloud API.

    API Documentation: https://console.groq.com/docs/api-reference
    Default endpoint: https://api.groq.com/openai/v1/chat/completions
    """

    adapter_type: str = "groq"
    DEFAULT_BASE_URL: str = "https://api.groq.com/openai/v1"
    DEFAULT_TIMEOUT_SECONDS: float = 30.0
    DEFAULT_MODEL: str = "llama-3.1-8b-instant"

    def __init__(
        self,
        api_key_env_var: str = "GROQ_API_KEY",
        base_url: str | None = None,
        extra_config: dict[str, Any] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(api_key_env_var, base_url, extra_config)
        self._base_url = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        self._client = client or (self._extra_config.get("client") if self._extra_config else None)
        self._owns_client = self._client is None

    # ── Internal client management ────────────────────────────────────────

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = float(self._extra_config.get("timeout", self.DEFAULT_TIMEOUT_SECONDS))
            self._client = httpx.AsyncClient(timeout=timeout)
            self._owns_client = True
        elif self._owns_client and getattr(self._client, "is_closed", False) is True:
            timeout = float(self._extra_config.get("timeout", self.DEFAULT_TIMEOUT_SECONDS))
            self._client = httpx.AsyncClient(timeout=timeout)
        return self._client

    async def close(self) -> None:
        """Release underlying HTTP client if owned."""
        if self._client is not None and not self._client.is_closed:
            if self._owns_client:
                await self._client.aclose()

    # ── Completion ────────────────────────────────────────────────────────

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        """
        Send a chat completion request to Groq and return a normalized response.
        """
        api_key = self._get_api_key()
        client = self._get_client()

        model_id = request.model_id or self.DEFAULT_MODEL
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        # Build OpenAI-compatible chat payload
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": [
                {"role": m.role, "content": m.content} for m in request.messages
            ],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.extra_params:
            payload.update(request.extra_params)

        start_time = time.monotonic()
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise ProviderTimeoutError(
                f"Groq request timed out: {exc}",
                provider=self.adapter_type,
                model_id=model_id,
            ) from exc
        except (httpx.ConnectError, httpx.NetworkError) as exc:
            raise ProviderUnavailableError(
                f"Groq network error or unreachable: {exc}",
                provider=self.adapter_type,
                model_id=model_id,
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailableError(
                f"Groq HTTP request error: {exc}",
                provider=self.adapter_type,
                model_id=model_id,
            ) from exc

        latency_ms = (time.monotonic() - start_time) * 1000

        # Handle HTTP error status codes
        if resp.status_code != 200:
            self._handle_http_error(resp, model_id=model_id)

        # Parse and validate response JSON
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ProviderError(
                f"Malformed response from Groq: invalid JSON: {resp.text[:200]}",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            ) from exc

        if not isinstance(data, dict):
            raise ProviderError(
                "Malformed response from Groq: expected JSON object",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            )

        choices = data.get("choices")
        if not choices or not isinstance(choices, list) or len(choices) == 0:
            raise ProviderError(
                "Malformed response from Groq: missing or empty 'choices'",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            )

        first_choice = choices[0]
        if not isinstance(first_choice, dict) or "message" not in first_choice:
            raise ProviderError(
                "Malformed response from Groq: choice missing 'message'",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            )

        message_obj = first_choice.get("message", {})
        content = message_obj.get("content", "")
        finish_reason = first_choice.get("finish_reason")

        # Parse token usage
        usage_data = data.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=usage_data.get("prompt_tokens"),
            completion_tokens=usage_data.get("completion_tokens"),
            total_tokens=usage_data.get("total_tokens"),
        )

        actual_model_id = data.get("model", model_id)

        return CompletionResponse(
            content=content,
            model_id=actual_model_id,
            provider=self.adapter_type,
            finish_reason=finish_reason,
            usage=usage,
            latency_ms=latency_ms,
            raw=data,
            success=True,
            error=None,
        )

    # ── Health check ──────────────────────────────────────────────────────

    async def health_check(self, model_id: str) -> HealthCheckResult:
        """
        Check reachability of Groq and availability of the specified model.
        Issues a lightweight GET /models/{model_id} request.
        """
        start = time.monotonic()
        try:
            api_key = self._get_api_key()
            client = self._get_client()
            url = f"{self._base_url}/models/{model_id}"
            headers = {"Authorization": f"Bearer {api_key}"}
            resp = await client.get(url, headers=headers)
            latency_ms = (time.monotonic() - start) * 1000

            if resp.status_code == 200:
                return HealthCheckResult(
                    provider=self.adapter_type,
                    model_id=model_id,
                    healthy=True,
                    latency_ms=latency_ms,
                )
            return HealthCheckResult(
                provider=self.adapter_type,
                model_id=model_id,
                healthy=False,
                latency_ms=latency_ms,
                error=f"HTTP {resp.status_code}: {resp.text[:150]}",
            )
        except Exception as exc:
            latency_ms = (time.monotonic() - start) * 1000
            return HealthCheckResult(
                provider=self.adapter_type,
                model_id=model_id,
                healthy=False,
                latency_ms=latency_ms,
                error=str(exc),
            )

    # ── Model listing ─────────────────────────────────────────────────────

    async def list_models(self) -> list[ProviderModelInfo]:
        """
        Query Groq for currently available models.
        """
        api_key = self._get_api_key()
        client = self._get_client()
        url = f"{self._base_url}/models"
        headers = {"Authorization": f"Bearer {api_key}"}

        try:
            resp = await client.get(url, headers=headers)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise ProviderTimeoutError(
                f"Groq list_models timed out: {exc}",
                provider=self.adapter_type,
            ) from exc
        except (httpx.ConnectError, httpx.NetworkError) as exc:
            raise ProviderUnavailableError(
                f"Groq network error: {exc}",
                provider=self.adapter_type,
            ) from exc

        if resp.status_code != 200:
            self._handle_http_error(resp, model_id=None)

        try:
            data = resp.json()
        except Exception as exc:
            raise ProviderError(
                "Malformed response from Groq list_models: invalid JSON",
                provider=self.adapter_type,
                code="malformed_response_error",
            ) from exc

        models_data = data.get("data", [])
        return [
            ProviderModelInfo(
                model_id=m["id"],
                display_name=m.get("id"),
                capabilities=["chat"],
                context_window=m.get("context_window"),
                extra={"owned_by": m.get("owned_by")},
            )
            for m in models_data
            if isinstance(m, dict) and "id" in m
        ]

    # ── Error normalization ───────────────────────────────────────────────

    def _handle_http_error(self, resp: httpx.Response, model_id: str | None) -> None:
        """
        Extract error details from Groq's response and raise the corresponding
        ProviderError subclass.
        """
        err_msg = resp.text
        try:
            err_json = resp.json()
            if isinstance(err_json, dict):
                inner = err_json.get("error")
                if isinstance(inner, dict):
                    err_msg = inner.get("message") or err_msg
                elif isinstance(inner, str):
                    err_msg = inner
        except Exception:
            pass

        status_code = resp.status_code

        if status_code == 401:
            raise ProviderAuthError(
                f"Groq authentication failed (401): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
            )
        elif status_code == 429:
            retry_after_hdr = resp.headers.get("retry-after")
            retry_after: float | None = None
            if retry_after_hdr:
                try:
                    retry_after = float(retry_after_hdr)
                except ValueError:
                    pass
            raise ProviderRateLimitError(
                f"Groq rate limit exceeded (429): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
                retry_after_seconds=retry_after,
            )
        elif status_code == 404:
            raise ModelNotFoundError(
                f"Model '{model_id}' not found on Groq (404): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id or "unknown",
            )
        elif status_code in (408, 504):
            raise ProviderTimeoutError(
                f"Groq gateway/request timeout ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
            )
        elif status_code >= 500:
            raise ProviderUnavailableError(
                f"Groq service unavailable ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=status_code,
            )
        else:
            raise ProviderError(
                f"Groq error ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=status_code,
                retryable=False,
            )
