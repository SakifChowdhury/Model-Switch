"""Cold-start behaviour on Vercel: one init per process, with an awaited model sync."""

import asyncio

import pytest

from app import database
from app.services import sync


@pytest.fixture
def counted(monkeypatch):
    calls = {"init": 0, "sync": 0}

    async def fake_init():
        calls["init"] += 1
        await asyncio.sleep(0.01)

    async def fake_sync(session):
        calls["sync"] += 1
        return {}

    monkeypatch.setattr(database, "_db_initialized", False)
    monkeypatch.setattr(database, "_init_lock", asyncio.Lock())
    monkeypatch.setattr(database, "init_db", fake_init)
    monkeypatch.setattr(sync, "sync_all_providers", fake_sync)
    return calls


@pytest.mark.asyncio
async def test_parallel_first_requests_initialise_once(monkeypatch, counted):
    monkeypatch.setenv("VERCEL", "1")
    await asyncio.gather(*(database.ensure_db_initialized() for _ in range(5)))
    assert counted == {"init": 1, "sync": 1}


@pytest.mark.asyncio
async def test_local_first_request_does_not_wait_for_sync(monkeypatch, counted):
    monkeypatch.delenv("VERCEL", raising=False)
    await database.ensure_db_initialized()
    assert counted == {"init": 1, "sync": 0}


@pytest.mark.asyncio
async def test_slow_sync_does_not_block_startup(monkeypatch, counted):
    async def hang(session):
        await asyncio.sleep(30)

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setattr(sync, "sync_all_providers", hang)
    monkeypatch.setattr(database, "_SERVERLESS_SYNC_TIMEOUT_SECONDS", 0.05)
    await asyncio.wait_for(database.ensure_db_initialized(), timeout=2)
    assert database._db_initialized
