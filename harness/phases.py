"""
harness/phases.py
-----------------
Clean-context subagent phases (`run_phase` tool).

Inspired by Tejas Kumar's `phases.ts`: instead of letting a single long loop
accumulate context rot, the lead agent can hand a self-contained subtask to a
fresh `run_agent` call with an empty message history and receive a concise note.
"""

from __future__ import annotations

from typing import Any

import httpx

from harness.agent import AgentCallbacks, run_agent
from harness.config import HarnessConfig
from harness.context import build_system_prompt
from harness.guardrails import ApprovalGate
from harness.tools import Tool, ToolRegistry

LEAD_PHASE_INSTRUCTIONS = (
    "For multi-part tasks, break the work into clean subtasks and delegate each "
    "to `run_phase` with a clear brief (goal, files to inspect, and what done looks like). "
    "Verify each phase note before starting the next phase."
)

SUBAGENT_PHASE_INSTRUCTIONS = (
    "You are executing one focused phase of a larger task with a clean context. "
    "Complete the brief using the available tools, then return a concise summary note "
    "covering what you found, what you changed, and any checks you ran."
)


def _indent_callbacks(parent: AgentCallbacks) -> AgentCallbacks:
    return AgentCallbacks(
        on_text_delta=lambda chunk: parent.on_text_delta(chunk),
        on_tool_call=lambda name, args: parent.on_tool_call(f"  | {name}", args),
        on_tool_result=lambda name, res: parent.on_tool_result(f"  | {name}", res),
        on_failover=parent.on_failover,
        on_info=lambda msg: parent.on_info(f"  | {msg}"),
    )


def make_phase_tool(
    *,
    config: HarnessConfig,
    base_registry: ToolRegistry,
    gate: ApprovalGate,
    callbacks: AgentCallbacks | None = None,
    client: httpx.Client | None = None,
) -> Tool:
    """
    Create the `run_phase` tool.

    Notice that the phase subagent receives `base_registry` (WITHOUT `run_phase`)
    so phases cannot recursively spawn infinite subagents.
    """
    parent_cb = callbacks or AgentCallbacks()
    sub_cb = _indent_callbacks(parent_cb)

    def _run_phase(args: dict[str, Any]) -> str:
        brief = (args.get("brief") or "").strip()
        if not brief:
            return "Error: 'brief' is required."

        phase_messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": build_system_prompt(
                    config.workspace,
                    extra_instructions=SUBAGENT_PHASE_INSTRUCTIONS,
                ),
            },
            {"role": "user", "content": brief},
        ]

        parent_cb.on_info(f"[phase] Starting clean-context phase: {brief[:80]}")
        note, stats = run_agent(
            phase_messages,
            config=config,
            registry=base_registry,
            gate=gate,
            callbacks=sub_cb,
            client=client,
        )
        parent_cb.on_info(
            f"[phase] Finished ({stats.steps} steps, {stats.model or config.model}, {stats.latency_ms:.0f} ms)."
        )
        return note.strip() or "Phase completed without a summary note."

    return Tool(
        name="run_phase",
        description=(
            "Hand one self-contained part of a larger job to a fresh subagent with "
            "an empty context window. Returns a concise summary note."
        ),
        parameters={
            "type": "object",
            "properties": {
                "brief": {
                    "type": "string",
                    "description": "Everything the phase needs: goal, relevant files, and what done looks like.",
                }
            },
            "required": ["brief"],
        },
        run=_run_phase,
        needs_approval=False,
    )
