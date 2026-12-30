# Vision & Goals

## One-Sentence Goal

**A reliability layer (Model Switcher) paired with a lightweight coding harness that keeps AI coding tasks running smoothly on free models—even when a model rate-limits, disappears, or fails mid-task.**

---

## Why This Exists (Portfolio Differentiator)

Tools like OpenRouter and 9Router already do basic routing and fallback. Plain routing is not enough. What sets this project apart:

1. **Measured tool-calling reliability**: We benchmark which free models can *actually* call tools reliably (right tool, valid JSON arguments, multi-step chains, abstaining when no tool is needed).
2. **Evidence-based routing**: The router ranks models using real measured tool-call scores + live health/latency, not hand-typed capability labels.
3. **Mid-task survival**: When a model hits 429, times out, or drops mid-session, the router seamlessly fails over to the next healthy model and the coding harness keeps going.
4. **Own the whole stack (Router + Mini-Harness)**:
   - The **Router** speaks standard OpenAI API (`/v1/chat/completions` with streaming + tool calls, `/v1/models`), so *any* coding client (Claude Code, Codex, OpenAI SDK, or our own harness) can plug into it.
   - The **Mini-Harness** is a clean, minimal, readable coding agent (~6 focused files) built from first principles: loop + tools + guardrails + context management + clean-context phases, with native visibility into model failovers.
5. **Observability Dashboard**: Real-time visibility into success rate, latency, failovers, circuit-breaker state, and measured tool-call scores.

---

## Guiding Design Principles

- **Files & folders over bloated frameworks**: Plain Markdown (`AGENTS.md`, `context/*.md`) as the shared context map; no LangChain/crew bloat.
- **Shorten the chain before buying a bigger model**: Use clean-context subagent phases (`run_phase`) so small/free models stay accurate on multi-step tasks.
- **Trim & compact early**: Cap huge tool outputs at the source and compact before hitting context/rate limits.
- **Gate anything destructive**: Require explicit user approval (`y/n`) before running shell commands or destructive writes.
- **Zero vendor lock-in**: Swap between Groq, Gemini, OpenRouter free models, 9Router, or local Ollama models with zero changes to the harness.

---

## Definition of "Finished"

1. Our **Mini-Harness** (and the official OpenAI Python SDK) completes a real multi-step coding task with tool calls through **Model Switcher** while one model is forced to fail partway through.
2. The **Dashboard** accurately displays live model health, latency, failover history, and measured tool-call scores (with proper API authentication).
3. The **README** documents the architecture, setup, harness usage, and **real measured benchmark results** comparing a single free model vs. the router (reported honestly even where the router loses).
4. *(Optional stretch goal)* Packaged as a standalone Windows `.exe` / local launcher so it runs without manual terminal setup.
