"""
harness/tests/test_stream_recovery.py
-------------------------------------
TDD test for Item 12:
  - When a stream breaks mid-reply (emitting partial text and/or a partial tool call
    before `stream_interrupted`), the harness discards the partial reply, keeps the
    conversation intact, retries the step up to max_stream_retries, never runs a
    tool from an incomplete reply, and never runs a completed tool twice.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from harness.agent import run_agent
from harness.coding_tools import build_coding_tools
from harness.config import HarnessConfig
from harness.guardrails import ApprovalGate
from harness.tools import Tool, ToolRegistry


def _sse(events: list[dict[str, Any]]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def test_harness_recovers_mid_stream_break_without_rerunning_completed_tools(tmp_path: Path):
    executed: list[str] = []

    def _run_counter(args: dict[str, Any]) -> str:
        val = str(args.get("tag", ""))
        executed.append(val)
        return f"ran:{val}"

    registry = ToolRegistry(
        [
            Tool(
                name="record_step",
                description="Record a step tag",
                parameters={"type": "object", "properties": {"tag": {"type": "string"}}, "required": ["tag"]},
                run=_run_counter,
                needs_approval=False,
            )
        ]
    )

    call_num = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_num
        call_num += 1

        if call_num == 1:
            # Step 1 completes a tool call cleanly ("step1")
            return _sse(
                [
                    {
                        "model": "m1",
                        "choices": [
                            {
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_1",
                                            "type": "function",
                                            "function": {"name": "record_step", "arguments": '{"tag": "step1"}'},
                                        }
                                    ]
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                    }
                ]
            )

        if call_num == 2:
            # Step 2 starts streaming partial text AND a partial tool call, then breaks!
            return _sse(
                [
                    {
                        "model": "m1",
                        "choices": [
                            {
                                "delta": {
                                    "content": "PARTIAL_GARBAGE ",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_broken",
                                            "type": "function",
                                            "function": {"name": "record_step", "arguments": '{"tag": "DO_NOT_RUN"}'},
                                        }
                                    ],
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {"error": {"code": "stream_interrupted", "message": "upstream dropped"}},
                ]
            )

        # Call 3 (retry of step 2): succeeds cleanly on backup model
        return _sse(
            [
                {
                    "model": "m2",
                    "choices": [{"delta": {"content": "Clean recovered answer."}, "finish_reason": "stop"}],
                }
            ]
        )

    config = HarnessConfig(
        base_url="http://mock-router/v1",
        model="auto",
        workspace=tmp_path,
        stream=True,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "do step 1 then summarize"},
    ]

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        final_text, stats = run_agent(
            messages,
            config=config,
            registry=registry,
            gate=ApprovalGate(auto_approve=True),
            client=client,
        )

    assert final_text == "Clean recovered answer."
    # Step 1 tool ran ONCE; broken stream's tool NEVER ran!
    assert executed == ["step1"]
    # Partial garbage was NOT appended to conversation history
    assert "PARTIAL_GARBAGE" not in json.dumps(messages)
    assert call_num == 3
