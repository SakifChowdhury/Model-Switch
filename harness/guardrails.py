"""
harness/guardrails.py
---------------------
Pillar 3 of the harness:
  1. Budget: hard caps on tool-loop steps and total tokens per turn.
  2. ApprovalGate: explicit user confirmation before destructive tools.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Budget:
    """Tracks step and token consumption for a single agent turn."""

    max_steps: int = 25
    max_tokens: int = 150_000
    steps_used: int = 0
    tokens_used: int = 0

    def record_step(self, tokens: int = 0) -> None:
        self.steps_used += 1
        self.tokens_used += max(0, tokens)

    def check_exceeded(self) -> str | None:
        """Return a human-readable reason if a cap is exceeded, else None."""
        if self.steps_used >= self.max_steps:
            return f"Step budget reached ({self.steps_used}/{self.max_steps} steps)."
        if self.tokens_used >= self.max_tokens:
            return f"Token budget reached ({self.tokens_used:,}/{self.max_tokens:,} tokens)."
        return None


# Decision callback returns "y" (allow once), "a" (allow tool for session), or "n" (deny).
PromptFn = Callable[[str, dict[str, Any]], str]


def _default_terminal_prompt(tool_name: str, args: dict[str, Any]) -> str:
    preview = json.dumps(args, ensure_ascii=False)
    if len(preview) > 200:
        preview = preview[:197] + "..."
    answer = input(f"\n[gate] Allow {tool_name}({preview})? [y/N/a(lways)]: ").strip().lower()
    if answer in ("y", "yes"):
        return "y"
    if answer in ("a", "always"):
        return "a"
    return "n"


@dataclass
class ApprovalGate:
    """
    Gates destructive tools behind user confirmation.

    Returns None if approved, or a denial message to hand back to the model
    so it can ask the user what to do instead.
    """

    prompt_fn: PromptFn = _default_terminal_prompt
    auto_approve: bool = False
    always_allowed: set[str] = field(default_factory=set)
    always_allowed_shell_commands: set[str] = field(default_factory=set)

    def check(self, tool_name: str, needs_approval: bool, args: dict[str, Any]) -> str | None:
        if not needs_approval or self.auto_approve:
            return None

        if tool_name == "shell":
            cmd = str(args.get("command", "")).strip()
            if cmd and cmd in self.always_allowed_shell_commands:
                return None
        elif tool_name in self.always_allowed:
            return None

        decision = self.prompt_fn(tool_name, args).strip().lower()
        if decision in ("y", "yes"):
            return None
        if decision in ("a", "always"):
            if tool_name == "shell":
                cmd = str(args.get("command", "")).strip()
                if cmd:
                    self.always_allowed_shell_commands.add(cmd)
            else:
                self.always_allowed.add(tool_name)
            return None

        return (
            f"User denied execution of '{tool_name}'. "
            "Do not retry the exact same action; ask the user what they want to do instead."
        )
