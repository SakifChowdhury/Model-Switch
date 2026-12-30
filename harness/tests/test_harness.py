"""
harness/tests/test_harness.py
-----------------------------
Unit and end-to-end tests for the Model Switcher Mini-Harness.
Uses httpx.MockTransport — zero external API calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from harness.agent import AgentCallbacks, run_agent
from harness.coding_tools import build_coding_tools
from harness.config import HarnessConfig
from harness.context import (
    build_system_prompt,
    compact_messages,
    load_project_map,
    trim_tool_output,
)
from harness.guardrails import ApprovalGate, Budget
from harness.phases import make_phase_tool
from harness.tools import ToolRegistry


# ─────────────────────────────────────────────────────────────────────────────
# Coding tools + workspace confinement
# ─────────────────────────────────────────────────────────────────────────────

def test_coding_tools_crud_and_shell(tmp_path: Path):
    tools = ToolRegistry(build_coding_tools(tmp_path))

    # write_file + list_files + read_file
    assert "Wrote hello.txt" in tools.execute("write_file", {"path": "hello.txt", "content": "line1\nline2\n"})
    assert "hello.txt" in tools.execute("list_files", {})
    read_out = tools.execute("read_file", {"path": "hello.txt", "start_line": 1, "end_line": 2})
    assert "1: line1" in read_out and "2: line2" in read_out

    # edit_file
    edit_out = tools.execute("edit_file", {"path": "hello.txt", "old_text": "line2", "new_text": "lineTWO"})
    assert "Updated hello.txt" in edit_out
    assert "lineTWO" in (tmp_path / "hello.txt").read_text(encoding="utf-8")

    # shell
    shell_out = tools.execute("shell", {"command": "echo harness-ok"})
    assert "exit_code: 0" in shell_out
    assert "harness-ok" in shell_out


def test_coding_tools_block_workspace_escape(tmp_path: Path):
    tools = ToolRegistry(build_coding_tools(tmp_path))
    out = tools.execute("read_file", {"path": "../outside.txt"})
    assert "escapes workspace root" in out


# ─────────────────────────────────────────────────────────────────────────────
# Guardrails (Budget + ApprovalGate)
# ─────────────────────────────────────────────────────────────────────────────

def test_budget_caps():
    b = Budget(max_steps=2, max_tokens=100)
    assert b.check_exceeded() is None
    b.record_step(40)
    assert b.check_exceeded() is None
    b.record_step(70)
    assert "Step budget" in (b.check_exceeded() or "")

    b2 = Budget(max_steps=10, max_tokens=50)
    b2.record_step(60)
    assert "Token budget" in (b2.check_exceeded() or "")


def test_approval_gate_deny_allow_and_always():
    decisions = iter(["n", "y", "a"])
    gate = ApprovalGate(prompt_fn=lambda name, args: next(decisions))

    # Read-only tool skips prompt
    assert gate.check("read_file", False, {}) is None

    # Denied -> returns guidance for the model
    denial = gate.check("shell", True, {"command": "rm -rf /"})
    assert denial is not None and "denied" in denial.lower()

    # Approved once
    assert gate.check("shell", True, {"command": "echo hi"}) is None

    # Approved always -> remembers tool without prompting again
    assert gate.check("write_file", True, {"path": "a.txt"}) is None
    assert gate.check("write_file", True, {"path": "b.txt"}) is None


# ─────────────────────────────────────────────────────────────────────────────
# Context management (AGENTS.md, trimming, compaction)
# ─────────────────────────────────────────────────────────────────────────────

def test_context_loads_agents_md_and_trims(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("# Shared Map\nRead context/VISION.md", encoding="utf-8")
    loaded = load_project_map(tmp_path)
    assert "Shared Map" in loaded
    prompt = build_system_prompt(tmp_path)
    assert "Shared Map" in prompt

    huge = "A" * 5000 + "END_MARKER"
    trimmed = trim_tool_output(huge, max_chars=500)
    assert len(trimmed) < 800
    assert "omitted" in trimmed
    assert "END_MARKER" in trimmed


def test_compact_messages_preserves_system_and_recent():
    msgs: list[dict[str, Any]] = [{"role": "system", "content": "sys"}]
    for i in range(12):
        msgs.append({"role": "user", "content": f"user turn {i}"})
        msgs.append({"role": "assistant", "content": f"assistant turn {i}"})

    compacted, did = compact_messages(msgs, keep_recent=4)
    assert did is True
    assert compacted[0]["role"] == "system"
    assert "Compacted conversation history" in compacted[1]["content"]
    assert len(compacted) == 1 + 1 + 4


# ─────────────────────────────────────────────────────────────────────────────
# Agent loop: multi-step tool calling + streaming + failover headers
# ─────────────────────────────────────────────────────────────────────────────

def _sse_response(chunks: list[dict[str, Any]], headers: dict[str, str] | None = None) -> httpx.Response:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
    resp_headers = {"content-type": "text/event-stream"}
    if headers:
        resp_headers.update(headers)
    return httpx.Response(200, content="".join(lines).encode("utf-8"), headers=resp_headers)


def test_end_to_end_streaming_tool_loop_with_mid_task_failover(tmp_path: Path):
    """
    Simulates a 2-step coding task over SSE streaming:
      Step 1 (groq/llama): model calls write_file("app.py", ...)
      Step 2 (failover -> openrouter/qwen): model confirms file written
    """
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.url.path.endswith("/chat/completions")

        if call_count == 1:
            return _sse_response(
                [
                    {
                        "model": "llama-3.1-8b-instant",
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_1",
                                            "type": "function",
                                            "function": {"name": "write_file", "arguments": '{"path": "app.py", '},
                                        }
                                    ]
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "model": "llama-3.1-8b-instant",
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "function": {"arguments": '"content": "print(42)\\n"}'},
                                        }
                                    ]
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"total_tokens": 120},
                    },
                ],
                headers={
                    "X-Router-Provider": "groq",
                    "X-Router-Model": "llama-3.1-8b-instant",
                    "X-Router-Fallback-Occurred": "false",
                },
            )

        # Step 2: simulate mid-task failover to a backup provider/model
        return _sse_response(
            [
                {
                    "model": "qwen/qwen3-coder:free",
                    "choices": [{"delta": {"content": "Created "}, "finish_reason": None}],
                },
                {
                    "model": "qwen/qwen3-coder:free",
                    "choices": [{"delta": {"content": "app.py."}, "finish_reason": "stop"}],
                    "usage": {"total_tokens": 90},
                },
            ],
            headers={
                "X-Router-Provider": "openrouter",
                "X-Router-Model": "qwen/qwen3-coder:free",
                "X-Router-Fallback-Occurred": "true",
                "X-Router-Attempts": "2",
            },
        )

    config = HarnessConfig(
        base_url="http://mock-router/v1",
        model="auto",
        workspace=tmp_path,
        stream=True,
    )
    registry = ToolRegistry(build_coding_tools(tmp_path))
    gate = ApprovalGate(auto_approve=True)

    streamed_text: list[str] = []
    failovers: list[tuple[str, str, str]] = []
    cb = AgentCallbacks(
        on_text_delta=lambda c: streamed_text.append(c),
        on_failover=lambda p, m, a: failovers.append((p, m, a)),
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_system_prompt(tmp_path)},
        {"role": "user", "content": "Create app.py that prints 42."},
    ]

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        final_text, stats = run_agent(
            messages,
            config=config,
            registry=registry,
            gate=gate,
            callbacks=cb,
            client=client,
        )

    assert final_text == "Created app.py."
    assert "".join(streamed_text) == "Created app.py."
    assert (tmp_path / "app.py").read_text(encoding="utf-8") == "print(42)\n"
    assert stats.steps == 2
    assert stats.total_tokens == 210
    assert stats.fallback_occurred is True
    assert stats.provider == "openrouter"
    assert stats.model == "qwen/qwen3-coder:free"
    assert failovers == [("openrouter", "qwen/qwen3-coder:free", "2")]


# ─────────────────────────────────────────────────────────────────────────────
# Phases: clean-context subagent isolation
# ─────────────────────────────────────────────────────────────────────────────

def test_run_phase_uses_clean_context_and_returns_note(tmp_path: Path):
    (tmp_path / "data.txt").write_text("secret-value", encoding="utf-8")
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        step = len(seen_payloads)

        if step == 1:
            # Lead agent delegates to run_phase
            return httpx.Response(
                200,
                json={
                    "model": "mock-model",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_phase_1",
                                        "type": "function",
                                        "function": {
                                            "name": "run_phase",
                                            "arguments": json.dumps({"brief": "Read data.txt and report its contents."}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                },
            )
        if step == 2:
            # Phase subagent calls read_file
            return httpx.Response(
                200,
                json={
                    "model": "mock-model",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_read_1",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"path": "data.txt"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                },
            )
        if step == 3:
            # Phase subagent returns concise note
            return httpx.Response(
                200,
                json={
                    "model": "mock-model",
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "Phase note: data.txt contains secret-value."},
                            "finish_reason": "stop",
                        }
                    ],
                },
            )
        # Lead agent summarizes phase note to user
        return httpx.Response(
            200,
            json={
                "model": "mock-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "Done: secret-value."},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    config = HarnessConfig(
        base_url="http://mock-router/v1",
        model="auto",
        workspace=tmp_path,
        stream=False,
    )
    base_registry = ToolRegistry(build_coding_tools(tmp_path))
    gate = ApprovalGate(auto_approve=True)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        lead_registry = ToolRegistry(build_coding_tools(tmp_path))
        lead_registry.register(
            make_phase_tool(
                config=config,
                base_registry=base_registry,
                gate=gate,
                client=client,
            )
        )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": "Lead system prompt"},
            {"role": "user", "content": "Earlier unrelated noise"},
            {"role": "assistant", "content": "Acknowledged"},
            {"role": "user", "content": "Use a phase to inspect data.txt."},
        ]
        final_text, _ = run_agent(
            messages,
            config=config,
            registry=lead_registry,
            gate=gate,
            client=client,
        )

    assert final_text == "Done: secret-value."
    # Verify phase subagent (call #2) started with a clean 2-message context (system + brief)
    # and did NOT receive the lead's earlier noise or the run_phase tool itself.
    phase_call = seen_payloads[1]
    assert len(phase_call["messages"]) == 2
    assert "Earlier unrelated noise" not in json.dumps(phase_call["messages"])
    phase_tool_names = [t["function"]["name"] for t in phase_call["tools"]]
    assert "run_phase" not in phase_tool_names
