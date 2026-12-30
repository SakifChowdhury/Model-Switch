"""
harness
-------
Lightweight, readable coding agent harness built on top of Model Switcher
(or any OpenAI-compatible /v1/chat/completions endpoint).

Architecture (3 pillars + clean-context phases):
  - Tools:      tools.py + coding_tools.py
  - Guardrails: guardrails.py (step/token budgets + approval gates)
  - Context:    context.py (AGENTS.md map, output trimming, compaction)
  - Phases:     phases.py (clean-context subagent tool)
  - Loop & CLI: agent.py + cli.py
"""

from harness.config import HarnessConfig

__all__ = ["HarnessConfig"]
