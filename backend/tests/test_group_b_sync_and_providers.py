"""
tests/test_group_b_sync_and_providers.py
----------------------------------------
TDD tests for Group B (Items 3–7):
  3. OpenRouter auto-registered when OPENROUTER_API_KEY is set, even on existing DBs.
  4. Admin-only POST /api/v1/providers/sync + non-blocking startup sync; imports only
     OpenRouter models that are free, output text, and support tools.
  5. Vanished models are marked is_available=False (excluded from /v1/models & routing)
     while preserving history, is_enabled, and priority.
  6. 9Router registered only when NINEROUTER_ENABLED=true; loads from /v1/models;
     never crashes when unreachable; never auto-labels models as free.
  7. Seeded Groq and Gemini models include "tools" capability.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.providers  # noqa: F401
from app import database as db_mod
from app.database import db_session, seed_default_providers_if_empty
from app.main import create_app
from app.models.db import Base, Model, Provider, ProviderStatus
from app.providers.openrouter import OpenRouterAdapter


@pytest.mark.asyncio
async def test_openrouter_filters_free_text_output_and_tools():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "good/coder:free",
                        "name": "Good Coder Free",
                        "context_length": 64000,
                        "pricing": {"prompt": "0", "completion": "0"},
                        "architecture": {"output_modalities": ["text"]},
                        "supported_parameters": ["tools", "temperature"],
                    },
                    {
                        "id": "no-tools/chat:free",
                        "name": "No Tools Free",
                        "pricing": {"prompt": "0", "completion": "0"},
                        "architecture": {"output_modalities": ["text"]},
                        "supported_parameters": ["temperature"],
                    },
                    {
                        "id": "image-only/gen:free",
                        "name": "Image Only Free",
                        "pricing": {"prompt": "0", "completion": "0"},
                        "architecture": {"output_modalities": ["image"]},
                        "supported_parameters": ["tools"],
                    },
                    {
                        "id": "paid/coder",
                        "name": "Paid Coder",
                        "pricing": {"prompt": "0.001", "completion": "0.002"},
                        "architecture": {"output_modalities": ["text"]},
                        "supported_parameters": ["tools"],
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = OpenRouterAdapter(client=client)
        models = await adapter.list_models(free_only=True, tools_only=True, text_output_only=True)
        assert [m.model_id for m in models] == ["good/coder:free"]


@pytest.mark.asyncio
async def test_openrouter_registered_on_existing_db_and_ninerouter_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_file = tmp_path / "existing.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(db_mod, "_engine", engine)
    monkeypatch.setattr(db_mod, "_session_factory", factory)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NINEROUTER_ENABLED", raising=False)

    # Initial seed: only groq & google, both tagged with "tools"
    await seed_default_providers_if_empty()
    async with factory() as s:
        names = [p.name for p in (await s.execute(select(Provider))).scalars().all()]
        assert set(names) == {"groq", "google"}
        models = (await s.execute(select(Model))).scalars().all()
        for m in models:
            assert "tools" in (m.capabilities or [])

    # Now set OPENROUTER_API_KEY on an ALREADY populated DB -> OpenRouter gets added, 9Router still absent
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-dummy-key")
    await seed_default_providers_if_empty()
    async with factory() as s:
        names = [p.name for p in (await s.execute(select(Provider))).scalars().all()]
        assert "openrouter" in names
        assert "ninerouter" not in names

    # Now opt in to 9Router -> ninerouter gets added
    monkeypatch.setenv("NINEROUTER_ENABLED", "true")
    await seed_default_providers_if_empty()
    async with factory() as s:
        names = [p.name for p in (await s.execute(select(Provider))).scalars().all()]
        assert "ninerouter" in names

    await engine.dispose()


@pytest.mark.asyncio
async def test_admin_sync_endpoint_vanished_models_and_ninerouter_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("ROUTER_API_KEY", "rk-1")
    monkeypatch.setenv("ADMIN_API_KEY", "ak-1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-dummy")
    monkeypatch.setenv("NINEROUTER_ENABLED", "true")
    monkeypatch.setenv("NINEROUTER_BASE_URL", "http://127.0.0.1:19999/v1")

    db_file = tmp_path / "sync_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(db_mod, "_engine", engine)
    monkeypatch.setattr(db_mod, "_session_factory", factory)
    await seed_default_providers_if_empty()

    async def _override():
        async with factory() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    fastapi_app = create_app()
    fastapi_app.dependency_overrides[db_session] = _override

    # Mock OpenRouter live model list: first sync has m1 + m2; second sync drops m1
    live_sets = [
        [
            {"id": "or/m1:free", "name": "M1", "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"output_modalities": ["text"]}, "supported_parameters": ["tools"]},
            {"id": "or/m2:free", "name": "M2", "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"output_modalities": ["text"]}, "supported_parameters": ["tools"]},
        ],
        [
            {"id": "or/m2:free", "name": "M2", "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"output_modalities": ["text"]}, "supported_parameters": ["tools"]},
        ],
    ]
    call_idx = 0

    async def fake_or_list_models(self, **kwargs):
        nonlocal call_idx
        from app.providers.base import ProviderModelInfo
        items = live_sets[min(call_idx, len(live_sets) - 1)]
        call_idx += 1
        return [
            ProviderModelInfo(model_id=x["id"], display_name=x["name"], capabilities=["chat", "tools", "free"])
            for x in items
        ]

    monkeypatch.setattr(OpenRouterAdapter, "list_models", fake_or_list_models)

    async with AsyncClient(transport=ASGITransport(app=fastapi_app), base_url="http://test") as client:
        # Non-admin gets 403 on sync
        r_forbid = await client.post("/api/v1/providers/sync", headers={"Authorization": "Bearer rk-1"})
        assert r_forbid.status_code == 403

        # Admin sync #1 succeeds even though 9Router on 19999 is unreachable
        r_sync1 = await client.post("/api/v1/providers/sync", headers={"Authorization": "Bearer ak-1"})
        assert r_sync1.status_code == 200, r_sync1.text
        body1 = r_sync1.json()
        assert body1["synced"]["openrouter"]["added"] == 2
        assert "error" in body1["synced"]["ninerouter"]  # unreachable handled gracefully

        # User customizes m1: priority=1, is_enabled=False
        async with factory() as s:
            m1 = (await s.execute(select(Model).where(Model.model_id == "or/m1:free"))).scalar_one()
            m1.priority = 1
            m1.is_enabled = False
            m1.total_requests = 42
            await s.commit()

        # Admin sync #2: m1 vanished -> marked is_available=False, history/priority/is_enabled preserved
        r_sync2 = await client.post("/api/v1/providers/sync", headers={"Authorization": "Bearer ak-1"})
        assert r_sync2.status_code == 200
        assert r_sync2.json()["synced"]["openrouter"]["marked_unavailable"] == 1

        async with factory() as s:
            m1 = (await s.execute(select(Model).where(Model.model_id == "or/m1:free"))).scalar_one()
            assert m1.is_available is False
            assert m1.is_enabled is False
            assert m1.priority == 1
            assert m1.total_requests == 42

        # /v1/models includes m2 but NOT vanished m1
        oai_models = await client.get("/v1/models", headers={"Authorization": "Bearer rk-1"})
        ids = [m["id"] for m in oai_models.json()["data"]]
        assert "or/m2:free" in ids
        assert "or/m1:free" not in ids

    fastapi_app.dependency_overrides.clear()
    await engine.dispose()
