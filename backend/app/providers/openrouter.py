"""
providers/openrouter.py
-----------------------
Concrete provider adapter for OpenRouter (OpenAI-compatible API).

Dynamically discovers `:free` models via GET /models — never hardcodes model
names. Supports tool calling, SSE streaming, and retry-after rate limits.
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

from app.core.exceptions import (
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers.base import AdapterRegistry, ProviderModelInfo
from app.providers.groq import GroqAdapter


@AdapterRegistry.register
class OpenRouterAdapter(GroqAdapter):
    """Adapter for OpenRouter (`https://openrouter.ai/api/v1`)."""

    adapter_type: str = "openrouter"
    DEFAULT_BASE_URL: str = "https://openrouter.ai/api/v1"
    DEFAULT_TIMEOUT_SECONDS: float = 60.0
    DEFAULT_MODEL: str = "openrouter/free"

    def __init__(
        self,
        api_key_env_var: str = "OPENROUTER_API_KEY",
        base_url: str | None = None,
        extra_config: dict[str, Any] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            api_key_env_var=api_key_env_var,
            base_url=base_url or self.DEFAULT_BASE_URL,
            extra_config=extra_config,
            client=client,
        )

    async def list_models(
        self,
        *,
        free_only: bool = True,
        tools_only: bool = True,
        text_output_only: bool = True,
    ) -> list[ProviderModelInfo]:
        """
        Fetch live models from OpenRouter.

        By default imports only models that are:
          1. Free (`:free` suffix or prompt=0 & completion=0)
          2. Text-outputting (`"text"` in `architecture.output_modalities`)
          3. Tool-capable (`"tools"` in `supported_parameters`)
        """
        client = self._get_client()
        url = f"{self._base_url}/models"
        headers: dict[str, str] = {}
        key = os.environ.get(self._api_key_env_var)
        if key:
            headers["Authorization"] = f"Bearer {key}"

        try:
            resp = await client.get(url, headers=headers)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise ProviderTimeoutError(
                f"OpenRouter list_models timed out: {exc}",
                provider=self.adapter_type,
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailableError(
                f"OpenRouter network error: {exc}",
                provider=self.adapter_type,
            ) from exc

        if resp.status_code != 200:
            self._handle_http_error(resp, model_id=None)

        try:
            data = resp.json()
        except Exception as exc:
            raise ProviderError(
                "Malformed response from OpenRouter list_models: invalid JSON",
                provider=self.adapter_type,
                code="malformed_response_error",
            ) from exc

        results: list[ProviderModelInfo] = []
        for m in data.get("data", []):
            if not isinstance(m, dict) or "id" not in m:
                continue
            mid = str(m["id"])
            pricing = m.get("pricing") or {}
            is_free = mid.endswith(":free") or (
                str(pricing.get("prompt", "")) in ("0", "0.0")
                and str(pricing.get("completion", "")) in ("0", "0.0")
            )
            if free_only and not is_free:
                continue

            arch = m.get("architecture") or {}
            out_mods = arch.get("output_modalities")
            modality_str = str(arch.get("modality") or "")
            if text_output_only:
                if isinstance(out_mods, list):
                    if "text" not in [str(x).lower() for x in out_mods]:
                        continue
                elif modality_str and "->text" not in modality_str.lower():
                    continue

            supported_params = m.get("supported_parameters") or []
            supports_tools = "tools" in supported_params
            if tools_only and not supports_tools:
                continue

            caps = ["chat"]
            if supports_tools:
                caps.append("tools")
            if is_free:
                caps.append("free")

            results.append(
                ProviderModelInfo(
                    model_id=mid,
                    display_name=m.get("name") or mid,
                    capabilities=caps,
                    context_window=m.get("context_length"),
                    extra={"supported_parameters": supported_params},
                )
            )
        return results

    def _handle_http_error(self, resp: httpx.Response, model_id: str | None) -> None:
        """
        Parse OpenRouter 429 errors accurately:
          - Extracts reset timestamp from `X-RateLimit-Reset` (Unix ms) in HTTP
            headers or `error.metadata.headers`, falling back to `Retry-After`.
          - Distinguishes account-wide OpenRouter limits (e.g. free-models-per-day /
            limit_rpd / limit_rpm) from upstream per-model saturation.
        """
        if resp.status_code != 429:
            return super()._handle_http_error(resp, model_id)

        err_msg = resp.text
        meta_headers: dict[str, Any] = {}
        try:
            err_json = resp.json()
            if isinstance(err_json, dict):
                inner = err_json.get("error")
                if isinstance(inner, dict):
                    err_msg = inner.get("message") or err_msg
                    meta = inner.get("metadata")
                    if isinstance(meta, dict) and isinstance(meta.get("headers"), dict):
                        meta_headers = meta["headers"]
        except Exception:
            pass

        retry_after: float | None = None
        reset_raw = (
            resp.headers.get("x-ratelimit-reset")
            or meta_headers.get("X-RateLimit-Reset")
            or meta_headers.get("x-ratelimit-reset")
        )
        if reset_raw is not None:
            try:
                reset_val = float(reset_raw)
                # OpenRouter sends X-RateLimit-Reset in Unix milliseconds
                if reset_val > 1e12:
                    reset_val = reset_val / 1000.0
                delta = reset_val - time.time()
                if delta > 0:
                    retry_after = delta
            except ValueError:
                pass

        if retry_after is None:
            ra_hdr = resp.headers.get("retry-after") or meta_headers.get("Retry-After")
            if ra_hdr is not None:
                try:
                    retry_after = float(ra_hdr)
                except ValueError:
                    pass

        msg_lower = err_msg.lower()
        is_upstream_model_limit = "provider returned error" in msg_lower
        is_account_limit = not is_upstream_model_limit and (
            "free-models-per-day" in msg_lower
            or "limit_rpd" in msg_lower
            or "limit_rpm" in msg_lower
            or "rate limit exceeded" in msg_lower
        )

        raise ProviderRateLimitError(
            f"OpenRouter rate limit exceeded (429): {err_msg}",
            provider=self.adapter_type,
            model_id=model_id,
            retry_after_seconds=retry_after,
            scope="account" if is_account_limit else "model",
        )
