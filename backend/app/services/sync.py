"""
services/sync.py
----------------
Live model synchronization for dynamic providers (OpenRouter, 9Router, etc.).

Rules:
  - Never hardcodes model lists; fetches live models via the provider adapter.
  - Preserves user choices (`is_enabled`, `priority`) and telemetry history on
    existing models.
  - Marks models that vanish from the live list as `is_available = False`
    instead of deleting them.
  - Never crashes the server if a provider is unreachable or misconfigured.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db import Model, Provider, ProviderStatus
from app.providers.base import AdapterRegistry, BaseProviderAdapter

logger = logging.getLogger(__name__)

_SYNCABLE_ADAPTERS = {"openrouter", "ninerouter"}


async def sync_provider_models(
    session: AsyncSession,
    provider: Provider,
) -> dict[str, Any]:
    """Sync live models for a single provider. Returns a summary dict."""
    adapter: BaseProviderAdapter | None = None
    try:
        adapter = AdapterRegistry.build(
            adapter_type=provider.adapter_type,
            api_key_env_var=provider.api_key_env_var,
            base_url=provider.base_url,
            extra_config=provider.extra_config,
        )
        if provider.adapter_type == "openrouter":
            live_models = await adapter.list_models(  # type: ignore[call-arg]
                free_only=True, tools_only=True, text_output_only=True
            )
        else:
            live_models = await adapter.list_models()
    except Exception as exc:
        logger.warning("Model sync failed for provider '%s': %s", provider.name, exc)
        return {"provider": provider.name, "error": str(exc)}
    finally:
        if adapter is not None:
            try:
                await adapter.close()
            except Exception:
                pass

    existing_rows = (
        await session.execute(select(Model).where(Model.provider_id == provider.id))
    ).scalars().all()
    existing_by_id = {m.model_id: m for m in existing_rows}

    live_ids: set[str] = set()
    added = 0
    updated = 0
    marked_unavailable = 0

    for info in live_models:
        live_ids.add(info.model_id)
        if info.model_id in existing_by_id:
            row = existing_by_id[info.model_id]
            row.display_name = info.display_name or row.display_name
            if info.context_window is not None:
                row.context_window = info.context_window
            row.is_available = True
            # Merge capabilities without overwriting user-added tags (e.g. "free" on 9Router)
            merged_caps = list(dict.fromkeys([*(row.capabilities or []), *(info.capabilities or [])]))
            row.capabilities = merged_caps
            updated += 1
        else:
            session.add(
                Model(
                    provider_id=provider.id,
                    model_id=info.model_id,
                    display_name=info.display_name or info.model_id,
                    capabilities=list(info.capabilities or ["chat"]),
                    context_window=info.context_window,
                    priority=10,
                    is_enabled=True,
                    is_available=True,
                )
            )
            added += 1

    for mid, row in existing_by_id.items():
        if mid not in live_ids and row.is_available:
            row.is_available = False
            marked_unavailable += 1

    await session.flush()
    return {
        "provider": provider.name,
        "added": added,
        "updated": updated,
        "marked_unavailable": marked_unavailable,
        "live_count": len(live_ids),
    }


async def sync_all_providers(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """Sync all active syncable providers (OpenRouter when key exists, opt-in 9Router)."""
    providers = (
        await session.execute(
            select(Provider).where(Provider.status == ProviderStatus.ACTIVE)
        )
    ).scalars().all()

    results: dict[str, dict[str, Any]] = {}
    for p in providers:
        if p.adapter_type not in _SYNCABLE_ADAPTERS:
            continue
        if p.adapter_type == "openrouter" and not os.environ.get(p.api_key_env_var):
            continue
        results[p.name] = await sync_provider_models(session, p)
    return results
