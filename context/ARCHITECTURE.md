# System Architecture

## High-Level Overview

The project has **three cleanly decoupled layers**:

1. **Mini-Harness (`harness/`)**: A lightweight terminal coding agent (or any OpenAI-compatible client). It owns the agent loop, tools, guardrails, context compaction, and clean-context phases—and points its `base_url` at Model Switcher.
2. **Model Switcher Router (`backend/`)**: A FastAPI OpenAI-compatible proxy that selects the best healthy free model, executes fallback + circuit breaking, respects `retry-after` rate limits, translates tool calls & streaming across providers, and logs telemetry to SQLite/Postgres.
3. **Observability Dashboard (`app/`, `components/`, `lib/`)**: A Next.js 16 web UI for inspecting models, providers, tool-call benchmark scores, request/failover traces, and running Playground tests.

```mermaid
flowchart LR
    subgraph Clients["Clients / Harnesses"]
        H["Mini-Harness (harness/)"]
        EXT["External Clients (OpenAI SDK, etc.)"]
    end

    subgraph Router["Model Switcher (backend/ - FastAPI)"]
        AUTH["Auth Middleware (Bearer API + Admin Keys)"]
        OAI["OpenAI API (/v1/chat/completions, /v1/models)"]
        DASHAPI["Dashboard API (/api/v1/*)"]
        SEL["Selector & Ranker (Tool Score + Priority + Health + Latency)"]
        ENG["Fallback Engine + Circuit Breaker + Rate-Limit Rest"]
        DB[(SQLite / Postgres)]
    end

    subgraph Providers["Free Model Providers"]
        OR["OpenRouter (:free models)"]
        GROQ["Groq"]
        GEM["Google Gemini"]
        NINE["9Router (optional local)"]
        MOCK["Mock Adapter (testing)"]
    end

    UI["Next.js Dashboard (app/)"]

    H -->|OpenAI API + tools + stream| AUTH
    EXT -->|OpenAI API| AUTH
    UI -->|Server Proxy / Auth| DASHAPI
    AUTH --> OAI
    OAI --> ENG
    ENG <--> SEL
    ENG <--> DB
    DASHAPI <--> DB
    ENG --> OR
    ENG --> GROQ
    ENG --> GEM
    ENG --> NINE
    ENG --> MOCK
```

---

## Layer 1: Model Switcher Router (`backend/`)

### API Surfaces
- **OpenAI-Compatible Surface (for harnesses & SDKs)**:
  - `POST /v1/chat/completions`: Supports `model: "auto"` (or explicit model), `messages` (including `tool` role, assistant `tool_calls`, and list-style content), `tools`, `tool_choice`, and `stream: true` (SSE including streamed tool-call deltas).
  - `GET /v1/models`: Returns enabled models + `"auto"` in OpenAI list format.
  - Custom response headers for harness transparency: `X-Router-Provider`, `X-Router-Model`, `X-Router-Fallback-Occurred`, `X-Router-Attempts`.
- **Dashboard & Admin Surface (existing `/api/v1/*`)**:
  - Kept working for the web UI, protected by router API key (read/chat) and separate admin key (create/update/delete providers & models).
  - Minimal unauthenticated `GET /api/v1/health` (status only, no internal details).

### Routing & Resilience Rules
- **Candidate Loading**: Only `Model.is_enabled == True` AND `Provider.status == "active"`.
- **Eligibility Filtering**:
  - Exclude models whose `circuit_open_until` (timezone-normalized UTC) is in the future.
  - Exclude models whose `rate_limited_until` (from `retry-after`) is in the future.
  - If `tools` are present in the request, prefer/filter models that support tool calling (using measured benchmark scores).
- **Ranking Order**:
  1. Explicit model preference (strict vs. soft fallback — to be finalized with owner).
  2. Measured tool-call reliability score (when tools are used).
  3. Configured priority (lower = higher priority).
  4. Fewer consecutive failures.
  5. Lower rolling average latency.
- **Streaming Failover Rule**:
  - Fall back **only before the first chunk is emitted** to the client.
  - Once streaming starts, never splice two models' outputs together; emit a clear SSE error event if the stream breaks mid-generation.
- **Failure Persistence**:
  - Commit routing request, attempt records, and model failure/circuit updates even when all models fail (separate commit before raising `AllModelsFailedError`).
- **Resource Safety**:
  - Reuse or properly close `httpx.AsyncClient` instances (no per-request client leaks).
  - Allowlist permitted `api_key_env_var` names and `base_url` hosts (prevent SSRF & key exfiltration).

---

## Layer 2: Mini-Harness (`harness/`)

Designed directly from the **3-pillar harness architecture** (Tools, Context, Guardrails) + **clean-context phases**:

```text
harness/
├── cli.py              # Outer REPL loop (terminal I/O, session commands, failover banner)
├── agent.py            # Inner tool-use loop (calls Router via OpenAI SDK, streams tokens)
├── tools.py            # Tool registry & dispatcher (schema + execution wrapper)
├── coding_tools.py     # Coding toolkit: list_files, read_file, write_file, edit_file, bash
├── guardrails.py       # Budgets (max steps, max tokens) + y/n approval gates for risky tools
├── context.py          # Source-side output trimming, AGENTS.md injection, compaction, token/cost log
└── phases.py           # Clean-context subagent tool (run_phase) for long multi-step tasks
```

*(See `context/HARNESS_SPEC.md` for full details on every file and behavior.)*

---

## Layer 3: Observability Dashboard (`app/`, `components/`, `lib/`, `types/`)

- Align `types/index.ts` and `ModelTable.tsx` with the backend's `ModelRead` schema (fixing the current runtime crash).
- Add a Next.js server-side proxy/auth boundary so neither the router API key nor admin key ever enters the browser bundle (`NEXT_PUBLIC_` stays key-free).
- Display measured tool-call benchmark scores alongside latency, success rate, and failover traces.
