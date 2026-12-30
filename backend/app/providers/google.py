"""
providers/google.py
-------------------
Concrete provider adapter for Google's Gemini API.

Google offers the Gemini family of models (such as gemini-2.5-flash) accessible
via the Generative Language REST API using an API key (GEMINI_API_KEY).

All provider-specific payload construction, response normalization, and error translation
are encapsulated inside this adapter.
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
class GoogleAdapter(BaseProviderAdapter):
    """
    Adapter for the Google Gemini Generative Language API.

    API Documentation: https://ai.google.dev/api/rest/v1beta/models/generateContent
    Default endpoint: https://generativelanguage.googleapis.com/v1beta
    """

    adapter_type: str = "google"
    DEFAULT_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    DEFAULT_TIMEOUT_SECONDS: float = 30.0
    DEFAULT_MODEL: str = "gemini-2.5-flash"

    def __init__(
        self,
        api_key_env_var: str = "GEMINI_API_KEY",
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
        Send a generateContent request to Google Gemini and return a normalized response.
        """
        api_key = self._get_api_key()
        client = self._get_client()

        model_id = request.model_id or self.DEFAULT_MODEL
        # Normalize model_id prefix if caller passes 'models/gemini-2.5-flash'
        clean_model_id = model_id.removeprefix("models/")

        url = f"{self._base_url}/models/{clean_model_id}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }

        # Build Gemini payload (including OpenAI tool_calls / tool responses)
        contents: list[dict[str, Any]] = []
        system_parts: list[str] = []

        for msg in request.messages:
            if msg.role == "system":
                txt = msg.text_content()
                if txt:
                    system_parts.append(txt)
            elif msg.role == "tool":
                try:
                    parsed_resp = json.loads(msg.text_content())
                    if not isinstance(parsed_resp, dict):
                        parsed_resp = {"result": parsed_resp}
                except Exception:
                    parsed_resp = {"result": msg.text_content()}
                contents.append({
                    "role": "user",
                    "parts": [{
                        "functionResponse": {
                            "name": msg.name or "tool",
                            "response": parsed_resp,
                        }
                    }],
                })
            elif msg.role == "assistant":
                parts_list: list[dict[str, Any]] = []
                txt = msg.text_content()
                if txt:
                    parts_list.append({"text": txt})
                for tc in msg.tool_calls or []:
                    fn = tc.get("function") or {}
                    raw_args = fn.get("arguments", "{}")
                    try:
                        args_obj = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except json.JSONDecodeError:
                        args_obj = {}
                    parts_list.append({
                        "functionCall": {
                            "name": fn.get("name", ""),
                            "args": args_obj,
                        }
                    })
                if parts_list:
                    contents.append({"role": "model", "parts": parts_list})
            else:
                contents.append({
                    "role": "user",
                    "parts": [{"text": msg.text_content()}],
                })

        payload: dict[str, Any] = {"contents": contents}
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

        if request.tools:
            declarations: list[dict[str, Any]] = []
            for t in request.tools:
                fn = t.get("function") if isinstance(t, dict) else None
                if isinstance(fn, dict) and fn.get("name"):
                    decl: dict[str, Any] = {
                        "name": fn["name"],
                        "description": fn.get("description", ""),
                    }
                    if fn.get("parameters"):
                        decl["parameters"] = fn["parameters"]
                    declarations.append(decl)
            if declarations:
                payload["tools"] = [{"functionDeclarations": declarations}]

        generation_config: dict[str, Any] = {}
        if request.temperature is not None:
            generation_config["temperature"] = request.temperature
        if request.max_tokens is not None:
            generation_config["maxOutputTokens"] = request.max_tokens

        if request.extra_params:
            generation_config.update(request.extra_params)

        if generation_config:
            payload["generationConfig"] = generation_config

        start_time = time.monotonic()
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise ProviderTimeoutError(
                f"Google Gemini request timed out: {exc}",
                provider=self.adapter_type,
                model_id=clean_model_id,
            ) from exc
        except (httpx.ConnectError, httpx.NetworkError) as exc:
            raise ProviderUnavailableError(
                f"Google Gemini network error or unreachable: {exc}",
                provider=self.adapter_type,
                model_id=clean_model_id,
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailableError(
                f"Google Gemini HTTP request error: {exc}",
                provider=self.adapter_type,
                model_id=clean_model_id,
            ) from exc

        latency_ms = (time.monotonic() - start_time) * 1000

        if resp.status_code != 200:
            self._handle_http_error(resp, model_id=clean_model_id)

        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ProviderError(
                f"Malformed response from Google Gemini: invalid JSON: {resp.text[:200]}",
                provider=self.adapter_type,
                model_id=clean_model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            ) from exc

        if not isinstance(data, dict):
            raise ProviderError(
                "Malformed response from Google Gemini: expected JSON object",
                provider=self.adapter_type,
                model_id=clean_model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            )

        candidates = data.get("candidates")
        if not candidates or not isinstance(candidates, list) or len(candidates) == 0:
            raise ProviderError(
                "Malformed response from Google Gemini: missing or empty 'candidates'",
                provider=self.adapter_type,
                model_id=clean_model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            )

        first_candidate = candidates[0]
        if not isinstance(first_candidate, dict):
            raise ProviderError(
                "Malformed response from Google Gemini: candidate must be an object",
                provider=self.adapter_type,
                model_id=clean_model_id,
                status_code=resp.status_code,
                retryable=False,
                code="malformed_response_error",
            )

        content_obj = first_candidate.get("content") or {}
        parts = content_obj.get("parts") or []
        text_chunks: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        if isinstance(parts, list):
            for idx, part in enumerate(parts):
                if not isinstance(part, dict):
                    continue
                if isinstance(part.get("text"), str):
                    text_chunks.append(part["text"])
                fc = part.get("functionCall")
                if isinstance(fc, dict) and fc.get("name"):
                    tool_calls.append({
                        "id": f"call_gemini_{idx}",
                        "type": "function",
                        "function": {
                            "name": fc["name"],
                            "arguments": json.dumps(fc.get("args") or {}),
                        },
                    })
        generated_text = "".join(text_chunks)

        finish_reason = "tool_calls" if tool_calls else first_candidate.get("finishReason")

        # Parse token usage from usageMetadata
        usage_metadata = data.get("usageMetadata") or {}
        usage = TokenUsage(
            prompt_tokens=usage_metadata.get("promptTokenCount"),
            completion_tokens=usage_metadata.get("candidatesTokenCount"),
            total_tokens=usage_metadata.get("totalTokenCount"),
        )

        return CompletionResponse(
            content=generated_text,
            model_id=clean_model_id,
            provider=self.adapter_type,
            finish_reason=finish_reason,
            usage=usage,
            latency_ms=latency_ms,
            raw=data,
            success=True,
            error=None,
            tool_calls=tool_calls or None,
        )

    # ── Health check ──────────────────────────────────────────────────────

    async def health_check(self, model_id: str) -> HealthCheckResult:
        """
        Check reachability of Google Gemini and availability of the specified model.
        Issues a lightweight GET /models/{model_id} request.
        """
        start = time.monotonic()
        clean_model_id = model_id.removeprefix("models/")
        try:
            api_key = self._get_api_key()
            client = self._get_client()
            url = f"{self._base_url}/models/{clean_model_id}"
            headers = {"x-goog-api-key": api_key}
            resp = await client.get(url, headers=headers)
            latency_ms = (time.monotonic() - start) * 1000

            if resp.status_code == 200:
                return HealthCheckResult(
                    provider=self.adapter_type,
                    model_id=clean_model_id,
                    healthy=True,
                    latency_ms=latency_ms,
                )
            return HealthCheckResult(
                provider=self.adapter_type,
                model_id=clean_model_id,
                healthy=False,
                latency_ms=latency_ms,
                error=f"HTTP {resp.status_code}: {resp.text[:150]}",
            )
        except Exception as exc:
            latency_ms = (time.monotonic() - start) * 1000
            return HealthCheckResult(
                provider=self.adapter_type,
                model_id=clean_model_id,
                healthy=False,
                latency_ms=latency_ms,
                error=str(exc),
            )

    # ── Model listing ─────────────────────────────────────────────────────

    async def list_models(self) -> list[ProviderModelInfo]:
        """
        Query Google Gemini for currently available models.
        """
        api_key = self._get_api_key()
        client = self._get_client()
        url = f"{self._base_url}/models"
        headers = {"x-goog-api-key": api_key}

        try:
            resp = await client.get(url, headers=headers)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise ProviderTimeoutError(
                f"Google Gemini list_models timed out: {exc}",
                provider=self.adapter_type,
            ) from exc
        except (httpx.ConnectError, httpx.NetworkError) as exc:
            raise ProviderUnavailableError(
                f"Google Gemini network error: {exc}",
                provider=self.adapter_type,
            ) from exc

        if resp.status_code != 200:
            self._handle_http_error(resp, model_id=None)

        try:
            data = resp.json()
        except Exception as exc:
            raise ProviderError(
                "Malformed response from Google Gemini list_models: invalid JSON",
                provider=self.adapter_type,
                code="malformed_response_error",
            ) from exc

        models_data = data.get("models", [])
        results: list[ProviderModelInfo] = []
        for m in models_data:
            if isinstance(m, dict) and "name" in m:
                model_name = m["name"].removeprefix("models/")
                display_name = m.get("displayName", model_name)
                input_limit = m.get("inputTokenLimit")
                results.append(
                    ProviderModelInfo(
                        model_id=model_name,
                        display_name=display_name,
                        capabilities=["chat", "general"],
                        context_window=input_limit,
                        extra={"supported_generation_methods": m.get("supportedGenerationMethods", [])},
                    )
                )
        return results

    # ── Error normalization ───────────────────────────────────────────────

    def _handle_http_error(self, resp: httpx.Response, model_id: str | None) -> None:
        """
        Extract error details from Google's response payload and raise appropriate ProviderError subclass.
        """
        err_msg = resp.text
        status_str = ""
        try:
            err_json = resp.json()
            if isinstance(err_json, dict):
                inner = err_json.get("error")
                if isinstance(inner, dict):
                    err_msg = inner.get("message") or err_msg
                    status_str = inner.get("status") or ""
        except Exception:
            pass

        status_code = resp.status_code

        if (
            status_code in (401, 403)
            or "API key not valid" in err_msg
            or "API_KEY_INVALID" in err_msg
        ):
            raise ProviderAuthError(
                f"Google Gemini authentication failed ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
            )
        elif status_code == 429 or status_str == "RESOURCE_EXHAUSTED":
            retry_after_hdr = resp.headers.get("retry-after")
            retry_after: float | None = None
            if retry_after_hdr:
                try:
                    retry_after = float(retry_after_hdr)
                except ValueError:
                    pass
            raise ProviderRateLimitError(
                f"Google Gemini rate limit exceeded (429): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
                retry_after_seconds=retry_after,
            )
        elif status_code == 404 or status_str == "NOT_FOUND":
            raise ModelNotFoundError(
                f"Model '{model_id}' not found on Google Gemini (404): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id or "unknown",
            )
        elif status_code in (408, 504):
            raise ProviderTimeoutError(
                f"Google Gemini gateway/request timeout ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
            )
        elif status_code >= 500 or status_str in ("UNAVAILABLE", "INTERNAL"):
            raise ProviderUnavailableError(
                f"Google Gemini service unavailable ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=status_code,
            )
        else:
            raise ProviderError(
                f"Google Gemini error ({status_code}): {err_msg}",
                provider=self.adapter_type,
                model_id=model_id,
                status_code=status_code,
                retryable=False,
            )
