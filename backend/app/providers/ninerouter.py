"""
providers/ninerouter.py
-----------------------
Optional adapter for a local 9Router instance (OpenAI-compatible endpoint).
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from app.providers.base import AdapterRegistry
from app.providers.groq import GroqAdapter


@AdapterRegistry.register
class NineRouterAdapter(GroqAdapter):
    """Adapter for local 9Router (default `http://127.0.0.1:20128/v1`)."""

    adapter_type: str = "ninerouter"
    DEFAULT_BASE_URL: str = "http://127.0.0.1:20128/v1"
    DEFAULT_TIMEOUT_SECONDS: float = 60.0
    DEFAULT_MODEL: str = "auto"

    def __init__(
        self,
        api_key_env_var: str = "NINEROUTER_API_KEY",
        base_url: str | None = None,
        extra_config: dict[str, Any] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        resolved_base = (
            base_url
            or os.environ.get("NINEROUTER_BASE_URL")
            or self.DEFAULT_BASE_URL
        )
        super().__init__(
            api_key_env_var=api_key_env_var,
            base_url=resolved_base,
            extra_config=extra_config,
            client=client,
        )

    def _get_api_key(self) -> str:
        # Local 9Router may not require a key; allow empty/placeholder if unset.
        return os.environ.get(self._api_key_env_var) or "local-ninerouter"

    async def list_models(self) -> list[Any]:
        """
        Load models from 9Router's /v1/models endpoint.
        Never labels models as `free` unless the user explicitly marks them free.
        """
        models = await super().list_models()
        for m in models:
            m.capabilities = [c for c in m.capabilities if c.lower() != "free"]
        return models
