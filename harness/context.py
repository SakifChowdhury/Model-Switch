"""
harness/context.py
------------------
Pillar 2 of the harness:
  - Progressive disclosure: load the lean AGENTS.md map into the system prompt.
  - Trim at the source: cap oversized tool outputs with guidance on fetching more.
  - Compaction: collapse older turns before hitting context/rate limits.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


BASE_SYSTEM_PROMPT = """You are a concise, careful coding assistant running inside the Model Switcher Mini-Harness.
Use the available tools to inspect files before editing them.
Prefer targeted edits (`edit_file`) over full rewrites (`write_file`) when modifying existing files.
If a user denies a gated tool call, respect their decision and ask how they want to proceed.
Never invent file contents or command output — verify with tools."""


def load_project_map(workspace: Path, max_chars: int = 8_000) -> str:
    """
    Read the workspace's AGENTS.md (falling back to CLAUDE.md) if present.

    Keeps the injected map bounded so it never bloats the system prompt.
    """
    for filename in ("AGENTS.md", "CLAUDE.md"):
        candidate = workspace / filename
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8", errors="replace").strip()
            if len(text) > max_chars:
                text = text[:max_chars] + f"\n\n... (truncated; read {filename} directly for more)"
            return f"## Project Map ({filename})\n\n{text}"
    return ""


def build_system_prompt(workspace: Path, extra_instructions: str = "") -> str:
    """Assemble the stable system prompt: base instructions + lean project map."""
    parts = [BASE_SYSTEM_PROMPT]
    project_map = load_project_map(workspace)
    if project_map:
        parts.append(project_map)
    if extra_instructions.strip():
        parts.append(extra_instructions.strip())
    return "\n\n".join(parts)


def trim_tool_output(output: str, max_chars: int = 8_000) -> str:
    """
    Trim huge tool results at the source while preserving both the start and
    tail (errors often appear at the end) plus a note on how to get more.
    """
    if len(output) <= max_chars:
        return output

    head_size = int(max_chars * 0.65)
    tail_size = max_chars - head_size
    omitted = len(output) - max_chars
    return (
        output[:head_size]
        + f"\n\n... [{omitted:,} chars omitted to protect context budget; "
        "use read_file with start_line/end_line or narrower shell filters to inspect more] ...\n\n"
        + output[-tail_size:]
    )


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    """Fast heuristic (~4 chars per token) used when provider usage is absent."""
    total_chars = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total_chars += len(content)
        elif content is not None:
            total_chars += len(json.dumps(content, ensure_ascii=False))
        if msg.get("tool_calls"):
            total_chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False))
    return max(1, total_chars // 4)


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    keep_recent: int = 8,
) -> tuple[list[dict[str, Any]], bool]:
    """
    Compact older conversation turns into a single structured checkpoint message
    while preserving the leading system message(s) and the most recent turns.

    Returns (new_messages, did_compact).
    """
    system_msgs = [m for m in messages if m.get("role") == "system"]
    non_system = [m for m in messages if m.get("role") != "system"]

    if len(non_system) <= keep_recent:
        return messages, False

    older = non_system[:-keep_recent]
    recent = non_system[-keep_recent:]

    # Never start `recent` on an orphaned tool result message.
    while recent and recent[0].get("role") == "tool":
        older.append(recent.pop(0))

    summary_lines: list[str] = [
        "[Compacted conversation history — earlier turns summarized to save context]:"
    ]
    for m in older:
        role = m.get("role", "unknown")
        content = m.get("content") or ""
        if isinstance(content, list):
            content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        snippet = str(content).strip().replace("\n", " ")
        if len(snippet) > 160:
            snippet = snippet[:157] + "..."
        if role == "assistant" and m.get("tool_calls"):
            names = [tc.get("function", {}).get("name", "?") for tc in m["tool_calls"]]
            summary_lines.append(f"- assistant called tools: {', '.join(names)}")
        elif snippet:
            summary_lines.append(f"- {role}: {snippet}")

    checkpoint = {"role": "user", "content": "\n".join(summary_lines)}
    return [*system_msgs, checkpoint, *recent], True
