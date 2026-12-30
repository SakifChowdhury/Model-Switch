"""
harness/tests/test_live_router_integration.py
---------------------------------------------
Full-stack integration test:
  Mini-Harness (`harness.agent.run_agent`)
    -> Real HTTP/SSE over localhost TCP
    -> Live Model Switcher FastAPI + Uvicorn server (`/v1/chat/completions`)
    -> Real temporary SQLite database
    -> Primary failing model -> automatic failover -> Backup working model
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

# Make backend/app importable
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from harness.agent import AgentCallbacks, run_agent  # noqa: E402
from harness.coding_tools import build_coding_tools  # noqa: E402
from harness.config import HarnessConfig  # noqa: E402
from harness.context import build_system_prompt  # noqa: E402
from harness.guardrails import ApprovalGate  # noqa: E402
from harness.tools import ToolRegistry  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_harness_talks_to_live_model_switcher_with_failover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_file = tmp_path / "live_router.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("ROUTER_API_KEY", "live-router-key")
    monkeypatch.setenv("ADMIN_API_KEY", "live-admin-key")
    monkeypatch.setenv("MOCK_API_KEY", "dummy")

    # Reset cached settings & engine singletons so our temp DB is used
    from app import config as cfg_mod
    from app import database as db_mod
    import app.providers  # noqa: F401
    from app.main import create_app

    cfg_mod.get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None
    db_mod._db_initialized = False

    fastapi_app = create_app()
    port = _free_port()
    uv_config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(uv_config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    try:
        # Wait for server ready
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"{base}/api/v1/health", timeout=1.0)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.1)
        else:
            pytest.fail("Uvicorn server did not start in time")

        admin_headers = {"Authorization": "Bearer live-admin-key"}

        # Disable seeded external providers so only our deterministic mock providers run
        existing_models = httpx.get(f"{base}/api/v1/models", headers=admin_headers).json()
        for m in existing_models:
            httpx.post(f"{base}/api/v1/models/{m['id']}/disable", headers=admin_headers)

        # Register failing primary provider + working backup provider with tool call
        p_fail = httpx.post(
            f"{base}/api/v1/providers",
            headers=admin_headers,
            json={
                "name": "primary_fail",
                "display_name": "Primary Fail",
                "adapter_type": "mock",
                "api_key_env_var": "MOCK_API_KEY",
                "extra_config": {"failure": "rate_limit", "retry_after_seconds": 60},
            },
        )
        assert p_fail.status_code == 201, p_fail.text

        p_ok = httpx.post(
            f"{base}/api/v1/providers",
            headers=admin_headers,
            json={
                "name": "backup_coder",
                "display_name": "Backup Coder",
                "adapter_type": "mock",
                "api_key_env_var": "MOCK_API_KEY",
                "extra_config": {
                    "response_text": "All done, hello.py created.",
                    "tool_calls": [
                        {
                            "id": "call_write_1",
                            "type": "function",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps({"path": "hello.py", "content": "print('hi')\n"}),
                            },
                        }
                    ],
                },
            },
        )
        assert p_ok.status_code == 201, p_ok.text

        httpx.post(
            f"{base}/api/v1/models",
            headers=admin_headers,
            json={
                "provider_id": p_fail.json()["id"],
                "model_id": "primary-rl-model",
                "display_name": "Primary RL",
                "capabilities": ["chat", "tools"],
                "priority": 1,
            },
        ).raise_for_status()

        httpx.post(
            f"{base}/api/v1/models",
            headers=admin_headers,
            json={
                "provider_id": p_ok.json()["id"],
                "model_id": "backup-coder-model",
                "display_name": "Backup Coder",
                "capabilities": ["chat", "tools"],
                "priority": 2,
            },
        ).raise_for_status()

        # Now run our real Mini-Harness against http://127.0.0.1:{port}/v1 !
        ws = tmp_path / "workspace"
        ws.mkdir()
        harness_cfg = HarnessConfig(
            base_url=f"{base}/v1",
            api_key="live-router-key",
            model="auto",
            workspace=ws,
            stream=True,
        )
        failover_notices: list[tuple[str, str, str]] = []
        cb = AgentCallbacks(on_failover=lambda p, m, a: failover_notices.append((p, m, a)))
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt(ws)},
            {"role": "user", "content": "Write hello.py"},
        ]

        final_text, stats = run_agent(
            messages,
            config=harness_cfg,
            registry=ToolRegistry(build_coding_tools(ws)),
            gate=ApprovalGate(auto_approve=True),
            callbacks=cb,
        )

        assert final_text == "All done, hello.py created."
        assert (ws / "hello.py").read_text(encoding="utf-8") == "print('hi')\n"
        assert stats.steps == 2
        assert stats.fallback_occurred is True
        assert stats.provider == "backup_coder"
        assert stats.model == "backup-coder-model"
        assert len(failover_notices) == 1
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        cfg_mod.get_settings.cache_clear()
        db_mod._engine = None
        db_mod._session_factory = None
        db_mod._db_initialized = False
