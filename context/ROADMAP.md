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
- [x] Require a separate `ADMIN_API_KEY` for provider/model mutations (`POST`/`PATCH`/`DELETE`) and `/providers/sync`.
- [x] Restrict `api_key_env_var` to an explicit allowlist and validate `base_url` hosts (block SSRF / key capture).
- [x] Replace default CORS `*` with explicit allowed origins (`http://localhost:3000`, `http://127.0.0.1:3000`).
- [x] Route all browser dashboard calls through `/api/proxy/[...path]`, enforce `DASHBOARD_PASSWORD` login with `HttpOnly; SameSite=Strict` cookie + CSRF origin checks + strict path allowlist (refuse all proxy requests with `503` if unconfigured when hosted), and narrow `vercel.json` rewrite to `/api/v1/:path*`.
- [x] **Check:** `backend/tests/test_phase2_security.py`, `npm run lint` (0 errors), and `npm run build` all pass.

---

## Phase 3: OpenAI Compatibility, Tool Calls & Streaming
*Goal: Make Model Switcher a drop-in OpenAI-compatible backend for any coding harness.*

- [x] Add `POST /v1/chat/completions` and `GET /v1/models` in standard OpenAI format (`backend/app/api/openai_api.py` + `/v1/:path*` rewrite in `vercel.json`).
- [x] Support `tools`, `tool_choice`, assistant `tool_calls`, `role: "tool"` messages, and list-style content across schemas, Groq, Gemini, OpenRouter, 9Router, and Mock adapters.
- [x] Exclude non-tool-capable models on requests containing `tools`; tag seeded Groq/Gemini models with `"tools"`.
- [x] Support `strict: true` / `X-Router-Strict: true` to refuse silent fallback when naming a specific model.
- [x] Support SSE streaming (`stream: true`) with pre-first-chunk-only fallback; record failed attempt & update model health on mid-stream disconnect without splicing.
- [x] **Check:** `backend/tests/test_phase3_4_openai_and_providers.py` and `backend/tests/test_group_c_routing.py` pass.

---

## Phase 4: Free Model Providers & Rate-Limit Awareness
*Goal: Connect real free model pools (OpenRouter, 9Router, Groq, Gemini).*

- [x] Auto-register `openrouter` whenever `OPENROUTER_API_KEY` is set (including on existing DBs); add admin-only `POST /api/v1/providers/sync` + non-blocking startup sync importing only free + text-output + tools-capable models; mark vanished models `is_available=False` while preserving history, `is_enabled`, and `priority`.
- [x] Distinguish per-model `429` (`model.rate_limited_until`) from account-wide OpenRouter `429` (`provider.rate_limited_until` via `X-RateLimit-Reset` ms).
- [x] Opt-in `ninerouter` registration (`NINEROUTER_ENABLED=true`), load from `/v1/models`, handle unreachable gracefully, never auto-label `free`.
- [ ] **Live Key Check:** Owner has not yet added keys to `backend/.env` — live OpenRouter plain + tool-call check remains unticked until keys are added.

---

## Phase 5: Build the Mini-Harness (`harness/`)
*Goal: Build our lightweight, readable coding agent on top of Model Switcher (`context/HARNESS_SPEC.md`).*

- [x] Core loop, 5 coding tools, guardrails, context compaction, `run_phase` subagent tool.
- [x] Mid-stream break recovery (discard partial reply, retry up to `max_stream_retries`, never run incomplete tool calls, never re-run completed tools).
- [x] Harness security hardening: ignore untrusted workspace `.env`, remove `OPENAI_API_KEY` fallback, strip secrets from `shell` env, block reading `.env`/key files, scope shell "always allow" to exact command, reject invalid JSON / missing required tool args.
- [x] **Check:** `harness/tests/` — 14/14 passing.

---

## Phase 6: Measure Free Models & Evidence-Based Routing
*Goal: Turn measured tool-call reliability into the router's core advantage.*

- [x] Repeatable tool-calling benchmark (`backend/scripts/benchmark_tools.py`): strict mode + `X-Router-Model` verification, `--save-score` via admin API (refused on `--model auto` or incomplete runs), `not_measured` on 429/network errors, pre-run quota confirmation, raw JSON saved in `benchmarks/`.
- [x] Add `models.tool_call_score` column, expose in `ModelRead`/`ModelUpdate`, and rank by `tool_call_score` in `selector.py` when `tools` are present.
- [ ] **Live Benchmark Run:** Remains unticked until owner adds live free API keys to `backend/.env`.

---

## Phase 7: Polish, Deployment & Standalone Windows `.exe`
*Goal: Portfolio-ready repo, complete README, and ready-to-use Windows executable.*

- [x] Write complete `README.md` with architecture, quick start, security, and testing notes.
- [x] Build standalone Windows executable (`launcher.py` -> `dist/model-switcher.exe`) with PyInstaller.
- [ ] Remove legacy `frontend/` duplicate after owner confirms comparison.
- [x] Web Harness at `/harness`: browser-side agent loop and file tools for the Vercel deployment.
- [ ] *(Optional hosted)* Configure persistent Postgres DB if deploying to Vercel.
