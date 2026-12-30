# Build Roadmap & Progress Checklist

Work through these phases **in order**. Tick a box `[x]` only when its verification check has actually passed.

---

## Phase 1: Fix Core Router Bugs & Dashboard Crash
*Goal: Make the existing router and dashboard actually reliable on a real SQLite file.*

- [x] Fix Bug #1: Timezone-naive `circuit_open_until` crash in `backend/app/router/selector.py`.
- [x] Fix Bug #2: Catch `ConfigurationError` (missing API key) in `backend/app/router/engine.py` so fallback continues to the next model.
- [x] Fix Bug #3: Persist `RoutingRequest`, `RequestAttempt`, and failure counters even when all models fail (don't lose them to session rollback).
- [x] Fix Bug #4: Fix `GET /api/v1/models?capability=...` JSON filtering on SQLite.
- [x] Fix Bug #5 (`.env` catch): Load `backend/.env` into environment on startup so provider adapters find keys.
- [x] Fix additional backend bugs found in audit (`context/KNOWN_ISSUES.md`): inactive providers filtered out, `httpx.AsyncClient` closed per attempt, `FALLBACK` counted as successful in `/health/stats`, slashless `POST /models` & `POST /providers`, Gemini `INVALID_ARGUMENT`/multi-system/multi-part/`retry-after`, duplicate `database_url` validator removed.
- [x] Fix Dashboard schema crash (`lib/api/models.ts` normalizes `ModelRead.stats`, defensive `StatusBadge.tsx`, real health/DB indicators in `app/page.tsx` and `app/providers/page.tsx`).
- [x] **Check:** Real SQLite API tests (`backend/tests/test_phase1_sqlite_bugs.py`) failed before fixes and pass after (68/68 passing).

---

## Phase 2: Secure the API & Dashboard
*Goal: Make the router safe to run locally or hosted without leaking keys or quota.*

- [x] Require `Authorization: Bearer <ROUTER_API_KEY>` on all endpoints except minimal `GET /api/v1/health`. Refuse to boot on Vercel without it.
- [x] Require a separate `ADMIN_API_KEY` for provider/model mutations (`POST`/`PATCH`/`DELETE`).
- [x] Restrict `api_key_env_var` to an explicit allowlist and validate `base_url` hosts (block SSRF / key capture).
- [x] Replace default CORS `*` with explicit allowed origins (`http://localhost:3000`, `http://127.0.0.1:3000`).
- [x] Add Next.js server-side proxy at `app/api/proxy/[...path]/route.ts` (keys stay server-side, never in browser bundle).
- [x] **Check:** `backend/tests/test_phase2_security.py` confirms missing/wrong keys get `401`, normal router key gets `403` on mutations, disallowed env vars/URLs get `422`, and Vercel refuses boot without `ROUTER_API_KEY`.

---

## Phase 3: OpenAI Compatibility, Tool Calls & Streaming
*Goal: Make Model Switcher a drop-in OpenAI-compatible backend for any coding harness.*

- [x] Add `POST /v1/chat/completions` and `GET /v1/models` in standard OpenAI format (`backend/app/api/openai_api.py` + `/v1/:path*` rewrite in `vercel.json`).
- [x] Support `tools`, `tool_choice`, assistant `tool_calls`, `role: "tool"` messages, and list-style content across schemas, Groq, Gemini, OpenRouter, 9Router, and Mock adapters.
- [x] Support SSE streaming (`stream: true`) including streamed tool-call deltas; fallback strictly before the first chunk is emitted.
- [x] Support `model: "auto"` for routing and emit transparency headers (`X-Router-Provider`, `X-Router-Model`, `X-Router-Fallback-Occurred`, `X-Router-Attempts`).
- [x] **Check:** Official OpenAI Python SDK passes `/v1/models`, tool-call, and streaming tests (`backend/tests/test_phase3_4_openai_and_providers.py`).

---

## Phase 4: Free Model Providers & Rate-Limit Awareness
*Goal: Connect real free model pools (OpenRouter, 9Router, Groq, Gemini).*

- [x] Implement `OpenRouterAdapter` with dynamic `:free` model discovery via `GET /models`.
- [x] Respect `retry-after` headers on `429` (`models.rate_limited_until` column + selector rest window).
- [x] Implement optional `NineRouterAdapter` with configurable `NINEROUTER_BASE_URL`.
- [ ] **Live Key Check:** Run a live OpenRouter request once `OPENROUTER_API_KEY` is added to `backend/.env` (offline mock verification passed; no `.env` key present yet).

---

## Phase 5: Build the Mini-Harness (`harness/`)
*Goal: Build our lightweight, readable coding agent on top of Model Switcher (`context/HARNESS_SPEC.md`).*

- [x] Build core loop (`cli.py`, `agent.py`, `config.py`) connected to OpenAI-compatible `/v1/chat/completions` with SSE streaming + failover status banner.
- [x] Build tool registry & 5 coding tools (`list_files`, `read_file`, `write_file`, `edit_file`, `shell`) with workspace confinement.
- [x] Build guardrails (`guardrails.py`): step/token budgets + `y/n/always` approval gates for writes & shell.
- [x] Build context management (`context.py`): `AGENTS.md` injection, source-side output trimming, auto-compaction.
- [x] Build clean-context phases (`phases.py`): `run_phase` subagent tool.
- [x] **Check:** Unit tests + live Uvicorn/SQLite/SSE failover integration test (`harness/tests/test_live_router_integration.py`) — 9/9 passing.

---

## Phase 6: Measure Free Models & Evidence-Based Routing
*Goal: Turn measured tool-call reliability into the router's core advantage.*

- [x] Build repeatable tool-calling benchmark suite (`backend/scripts/benchmark_tools.py` testing right tool, structured JSON args, tool-result follow-up, and abstention).
- [x] Add `models.tool_call_score` column, expose in `ModelRead`/`ModelUpdate`, and rank by `tool_call_score` in `selector.py` when `tools` are present.
- [ ] **Live Benchmark Run:** Run `benchmark_tools.py` against live free providers once API keys are added to `.env`, and record raw results in `benchmarks/`.

---

## Phase 7: Polish, Deployment & Standalone Windows `.exe`
*Goal: Portfolio-ready repo, complete README, and ready-to-use Windows executable.*

- [x] Write complete `README.md` with architecture, quick start, security, and testing notes.
- [x] Build standalone Windows executable (`launcher.py` -> `dist/model-switcher.exe`) with PyInstaller.
- [ ] Remove legacy `frontend/` duplicate after owner confirms comparison.
- [ ] *(Optional hosted)* Configure persistent Postgres DB if deploying to Vercel.
