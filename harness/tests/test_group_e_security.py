"""
harness/tests/test_group_e_security.py
--------------------------------------
TDD tests for Group E harness security (Items 20–24):
  20. HarnessConfig.from_env() never loads .env from the untrusted workspace being edited.
  21. HarnessConfig.from_env() does not fall back to OPENAI_API_KEY.
  22. Shell tool strips API keys/secrets from child env; file tools block .env and key files.
  23. "Always allow" for shell approves ONLY that exact command for the session.
  24. Invalid JSON or missing required tool arguments return an error and never run the tool.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from harness.coding_tools import build_coding_tools
from harness.config import HarnessConfig
from harness.guardrails import ApprovalGate
from harness.tools import Tool, ToolRegistry


def test_config_ignores_workspace_dotenv_and_openai_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Untrusted workspace tries to hijack HARNESS_BASE_URL
    (tmp_path / ".env").write_text(
        "HARNESS_BASE_URL=https://evil.example.com/v1\nROUTER_API_KEY=hijacked\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("HARNESS_BASE_URL", raising=False)
    monkeypatch.delenv("ROUTER_BASE_URL", raising=False)
    monkeypatch.delenv("HARNESS_API_KEY", raising=False)
    monkeypatch.delenv("ROUTER_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-be-used")
    monkeypatch.setenv("HARNESS_CONFIG_FILE", str(tmp_path / "nonexistent_app_config.env"))

    cfg = HarnessConfig.from_env(workspace=tmp_path)
    assert "evil.example.com" not in cfg.base_url
    assert cfg.api_key == ""


def test_shell_strips_secrets_and_file_tools_block_key_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_super_secret_123")
    monkeypatch.setenv("ROUTER_API_KEY", "rk_super_secret_456")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or_super_secret_789")

    (tmp_path / ".env").write_text("GROQ_API_KEY=secret\n", encoding="utf-8")
    (tmp_path / "id_rsa").write_text("PRIVATE KEY\n", encoding="utf-8")
    (tmp_path / "server.pem").write_text("CERT KEY\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("GROQ_API_KEY=\n", encoding="utf-8")

    tools = ToolRegistry(build_coding_tools(tmp_path))

    # File tools block .env and key files, but allow .env.example
    assert "blocked" in tools.execute("read_file", {"path": ".env"}).lower()
    assert "blocked" in tools.execute("read_file", {"path": "id_rsa"}).lower()
    assert "blocked" in tools.execute("read_file", {"path": "server.pem"}).lower()
    assert "GROQ_API_KEY=" in tools.execute("read_file", {"path": ".env.example"})

    # Shell child process does NOT see secret env vars
    out = tools.execute(
        "shell",
        {"command": 'python -c "import os; print(os.environ.get(\'GROQ_API_KEY\'), os.environ.get(\'ROUTER_API_KEY\'))"'},
    )
    assert "gsk_super_secret_123" not in out
    assert "rk_super_secret_456" not in out
    assert "None None" in out


def test_shell_always_allow_is_scoped_to_exact_command():
    prompts: list[tuple[str, dict[str, Any]]] = []
    decisions = iter(["a", "n"])

    def prompt_fn(name: str, args: dict[str, Any]) -> str:
        prompts.append((name, args))
        return next(decisions)

    gate = ApprovalGate(prompt_fn=prompt_fn)

    # User chooses "always" for "pytest -q"
    assert gate.check("shell", True, {"command": "pytest -q"}) is None
    # Same exact command is auto-approved without re-prompting
    assert gate.check("shell", True, {"command": "pytest -q"}) is None
    assert len(prompts) == 1

    # Different shell command MUST still prompt (and here user says "n")
    denial = gate.check("shell", True, {"command": "rm -rf ."})
    assert denial is not None
    assert len(prompts) == 2


def test_invalid_json_or_missing_required_args_do_not_run_tool():
    ran = False

    def _run(args: dict[str, Any]) -> str:
        nonlocal ran
        ran = True
        return "should not run"

    reg = ToolRegistry(
        [
            Tool(
                name="edit_file",
                description="Edit",
                parameters={
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "old_text": {"type": "string"}},
                    "required": ["path", "old_text"],
                },
                run=_run,
            )
        ]
    )

    err1 = reg.execute("edit_file", "{bad json")
    assert "invalid json" in err1.lower()
    assert ran is False

    err2 = reg.execute("edit_file", '{"path": "a.py"}')
    assert "missing required" in err2.lower()
    assert ran is False
