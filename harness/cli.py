"""
harness/cli.py
--------------
Outer REPL loop for the Model Switcher Mini-Harness.

Usage:
    python -m harness
    python -m harness --model auto --base-url http://localhost:8000/v1
    python -m harness --workspace . --no-stream
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from harness.agent import AgentCallbacks, run_agent
from harness.coding_tools import build_coding_tools
from harness.config import HarnessConfig
from harness.context import build_system_prompt, compact_messages, estimate_tokens
from harness.guardrails import ApprovalGate
from harness.phases import LEAD_PHASE_INSTRUCTIONS, make_phase_tool
from harness.tools import ToolRegistry

HELP_TEXT = """Commands:
  /model <auto|id>  Switch target model (default: auto)
  /status           Show active model, endpoint, and session totals
  /compact          Compact conversation history now
  /clear            Reset conversation history
  /help             Show this help
  /exit             Quit the harness"""


def _build_registry(
    config: HarnessConfig,
    gate: ApprovalGate,
    callbacks: AgentCallbacks,
    enable_phases: bool = True,
) -> ToolRegistry:
    base_tools = build_coding_tools(
        config.workspace,
        shell_timeout_seconds=config.shell_timeout_seconds,
    )
    base_registry = ToolRegistry(base_tools)
    if not enable_phases:
        return base_registry

    lead_registry = ToolRegistry(base_tools)
    lead_registry.register(
        make_phase_tool(
            config=config,
            base_registry=base_registry,
            gate=gate,
            callbacks=callbacks,
        )
    )
    return lead_registry


def _make_terminal_callbacks() -> AgentCallbacks:
    def on_text_delta(chunk: str) -> None:
        sys.stdout.write(chunk)
        sys.stdout.flush()

    def on_tool_call(name: str, args: dict[str, Any]) -> None:
        preview = json.dumps(args, ensure_ascii=False)
        if len(preview) > 120:
            preview = preview[:117] + "..."
        print(f"\n  -> {name}({preview})")

    def on_tool_result(name: str, res: str) -> None:
        first_line = res.splitlines()[0] if res else "(empty)"
        if len(first_line) > 100:
            first_line = first_line[:97] + "..."
        print(f"  <- {name}: {first_line}")

    def on_failover(provider: str, model: str, attempts: str) -> None:
        target = f"{provider}/{model}" if provider else model
        extra = f" ({attempts} attempts)" if attempts else ""
        print(f"\n[failover] Router switched to {target}{extra}")

    def on_info(msg: str) -> None:
        print(f"\n{msg}")

    return AgentCallbacks(
        on_text_delta=on_text_delta,
        on_tool_call=on_tool_call,
        on_tool_result=on_tool_result,
        on_failover=on_failover,
        on_info=on_info,
    )


def run_repl(config: HarnessConfig, *, auto_approve: bool = False, enable_phases: bool = True) -> int:
    callbacks = _make_terminal_callbacks()
    gate = ApprovalGate(auto_approve=auto_approve)
    registry = _build_registry(config, gate, callbacks, enable_phases=enable_phases)

    extra = LEAD_PHASE_INSTRUCTIONS if enable_phases else ""
    system_prompt = build_system_prompt(config.workspace, extra_instructions=extra)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    session_tokens = 0
    session_failovers = 0

    print("=" * 64)
    print("  Model Switcher Mini-Harness")
    print("=" * 64)
    print(f"  Endpoint : {config.base_url}")
    print(f"  Model    : {config.model}")
    print(f"  Workspace: {config.workspace}")
    print(f"  Tools    : {', '.join(registry.names())}")
    print("  Type /help for commands, /exit to quit.")
    print("=" * 64)

    while True:
        try:
            user_input = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0

        if not user_input:
            continue

        if user_input.startswith("/"):
            parts = user_input.split(maxsplit=1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit"):
                print("Bye.")
                return 0
            if cmd == "/help":
                print(HELP_TEXT)
                continue
            if cmd == "/model":
                if not arg:
                    print(f"Current model: {config.model}")
                else:
                    config.model = arg
                    print(f"Model set to: {config.model}")
                continue
            if cmd == "/status":
                print(
                    f"Endpoint: {config.base_url} | Model: {config.model} | "
                    f"Messages: {len(messages)} (~{estimate_tokens(messages):,} est. tokens) | "
                    f"Session tokens: {session_tokens:,} | Failovers: {session_failovers}"
                )
                continue
            if cmd == "/compact":
                new_msgs, did = compact_messages(messages, keep_recent=config.keep_recent_messages)
                messages[:] = new_msgs
                print("Compacted conversation history." if did else "Nothing to compact yet.")
                continue
            if cmd == "/clear":
                messages[:] = [{"role": "system", "content": system_prompt}]
                print("Conversation cleared.")
                continue

            print(f"Unknown command '{cmd}'. Type /help.")
            continue

        messages.append({"role": "user", "content": user_input})
        print("\nai> ", end="", flush=True)
        try:
            _, stats = run_agent(
                messages,
                config=config,
                registry=registry,
                gate=gate,
                callbacks=callbacks,
            )
        except Exception as exc:
            print(f"\n[error] {exc}")
            # Remove the failed trailing user turn so history stays clean on retry.
            if messages and messages[-1].get("role") == "user":
                messages.pop()
            continue

        session_tokens += stats.total_tokens
        if stats.fallback_occurred:
            session_failovers += 1

        used = f"{stats.provider}/{stats.model}" if stats.provider else (stats.model or config.model)
        badge = " | FAILOVER" if stats.fallback_occurred else ""
        print(
            f"\n[{used} | {stats.steps} step(s) | {stats.total_tokens:,} tok | "
            f"{stats.latency_ms:.0f} ms{badge}]"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Model Switcher Mini-Harness CLI")
    parser.add_argument("--base-url", default=None, help="OpenAI-compatible base URL (default: http://localhost:8000/v1)")
    parser.add_argument("--model", default=None, help="Model ID or 'auto' (default: auto)")
    parser.add_argument("--workspace", default=None, help="Target workspace directory (default: current directory)")
    parser.add_argument("--no-stream", action="store_true", help="Disable SSE streaming")
    parser.add_argument("--no-phases", action="store_true", help="Disable run_phase subagent tool")
    parser.add_argument("--yes", action="store_true", help="Auto-approve gated tools (use with caution)")
    args = parser.parse_args(argv)

    ws = Path(args.workspace).resolve() if args.workspace else Path.cwd().resolve()
    config = HarnessConfig.from_env(workspace=ws)
    if args.base_url:
        config.base_url = args.base_url.rstrip("/")
    if args.model:
        config.model = args.model
    if args.no_stream:
        config.stream = False

    return run_repl(config, auto_approve=args.yes, enable_phases=not args.no_phases)
