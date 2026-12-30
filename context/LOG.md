# Handoff & Decision Log

Newest first. Before stopping any session, record what changed, test results, open decisions, and the exact next step.

---

## 2026-12-30 (Session 6 — Web Harness and Vercel deployment, by Claude)

- **What changed:** Added the Web Harness (`lib/harness/core.ts`, `app/harness/page.tsx`). The dashboard proxy now finds the router on Vercel, streams replies and forwards `X-Router-*` headers. Vercel cold starts initialise once and wait up to 8s for the model sync. Login sessions expire on the server after 12 hours, and hosted copies refuse passwords under 16 characters.
- **Test results:** Backend 89, Python harness 14, Web Harness 11 passed. Local browser run with fake providers: rate-limited model skipped, edit approved, task finished.
- **Not done:** no live model has been called yet; the hosted database is temporary.
- **Next step:** owner sets the Vercel environment variables, then redeploy and test live.

---

## 2026-12-30 (Session 5 — 27-Item Audit, Hardening & README Accuracy Pass)

- **What changed (small local commits prefixed `Antigravity: `, not pushed):**
  - `e0fc0a3` Group A: Added `openai>=1.50.0` to `backend/requirements.txt` and missing env vars to `backend/.env.example`.
  - `d98b01a` Group B: Auto-register OpenRouter when `OPENROUTER_API_KEY` exists (even on existing DBs), opt-in 9Router (`NINEROUTER_ENABLED=true`, never auto-labeled `free`), admin `POST /api/v1/providers/sync` + non-blocking startup sync filtering free+text+tools, `models.is_available` preserving history/priority/is_enabled.
  - `17032e0` Group C: Enforce tool-capable-only routing on `tools` requests, add `strict: true` / `X-Router-Strict: true`, parse OpenRouter account-wide 429 (`X-RateLimit-Reset` ms) to rest all OpenRouter models, record mid-stream failures in DB, and recover cleanly in `harness/agent.py` without re-running completed tools.
  - `b5b23b6` Group D: Upgraded `benchmark_tools.py` with strict mode + `X-Router-Model` check, `--save-score` (refused on `--model auto` or incomplete runs), `not_measured` on 429/network errors, `benchmarks/` raw JSON output, and pre-run confirmation.
  - `81631ec` Group E: Routed all browser calls through `/api/proxy`, added `DASHBOARD_PASSWORD` login with `HttpOnly; SameSite=Strict` cookie + CSRF origin checks + proxy path allowlist (`503` when hosted without password), narrowed `vercel.json` rewrite to `/api/v1/:path*`, removed `ignoreBuildErrors`, fixed all ESLint errors, and hardened `harness/` (ignore workspace `.env`, remove `OPENAI_API_KEY` fallback, strip shell secrets, block `.env`/key files, exact-command shell always-allow, validate tool args).
  - `51d12a7` Group F: Aligned `README.md` with actual code, clarified mock vs. live testing, added clone/release notes and real media/benchmark placeholders.
- **Test results:**
  - Backend: **86 passed** (verified in fresh venv).
  - Harness: **14 passed** (verified in fresh venv).
  - Dashboard: `npm run lint` (0 errors) and `npm run build` (TypeScript + Turbopack) passed.
  - Standalone `.exe`: Rebuilt and verified responding from a clean temporary folder outside the repo.
- **Live check status:** No `backend/.env` keys present yet; owner asked to add keys directly to `backend/.env` (never in chat) for the live OpenRouter plain + tool-call check.

---

## 2026-12-30 (Session 4 — Phases 1–7 Executed + Windows `.exe` Built)

- **What changed:**
  - **Phase 1:** Fixed all 5 core SQLite/fallback/`.env` bugs + audit bugs (inactive providers, `httpx.AsyncClient` leak, `FALLBACK` success count, slashless `POST`, Gemini `INVALID_ARGUMENT`/multi-part/multi-system/`retry-after`, duplicate `database_url` validator) + Dashboard `ModelRead.stats` crash & hardcoded health/env badges.
  - **Phase 2:** Added `backend/app/core/security.py` (Bearer `ROUTER_API_KEY` + separate `ADMIN_API_KEY`, `api_key_env_var` & `base_url` allowlists, Vercel boot guard, explicit CORS) + Next.js server proxy `app/api/proxy/[...path]/route.ts`.
  - **Phase 3 & 4:** Added OpenAI-compatible `backend/app/api/openai_api.py` (`/v1/models`, `/v1/chat/completions` with `tools`, `tool_calls`, `role: "tool"`, SSE streaming with pre-first-chunk-only fallback, `X-Router-*` headers), `OpenRouterAdapter` (dynamic `:free` discovery), `NineRouterAdapter`, `rate_limited_until` rest window, and `tool_call_score` ranking.
  - **Phase 5 & 6:** Added live Uvicorn/SQLite/SSE failover integration test (`harness/tests/test_live_router_integration.py`, caught & fixed a FastAPI `StreamingResponse` DB session lifecycle bug!) and repeatable benchmark script (`backend/scripts/benchmark_tools.py`).
  - **Phase 7:** Wrote full `README.md` and `launcher.py`, packaged standalone Windows executable `dist/model-switcher.exe` with PyInstaller.
- **Test results:**
  - Backend: **74 passed** (`cd backend; .\.venv\Scripts\python -m pytest -q`).
  - Harness + Live Integration: **9 passed** (`.\backend\.venv\Scripts\python -m pytest harness/tests/ -v`).
- **Remaining live-key items (not faked):**
  - Add free API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`) to `.env` to run live OpenRouter requests and record live `benchmark_tools.py` scores.
  - Confirm before deleting legacy `frontend/` duplicate.

---

## 2026-12-30 (Session 3 — Built Mini-Harness `harness/`)

- **What changed:**
  - Built the lightweight Python coding harness under `harness/`: `config.py`, `tools.py`, `coding_tools.py`, `guardrails.py`, `context.py`, `agent.py`, `phases.py`, `cli.py`, `__main__.py`.
  - Speaks standard OpenAI `/v1/chat/completions` (streaming SSE + streamed `tool_calls` + non-streaming fallback) and reads `X-Router-Provider`, `X-Router-Model`, `X-Router-Fallback-Occurred`, `X-Router-Attempts` headers.
  - Added 8 unit + end-to-end mock-router tests in `harness/tests/test_harness.py`.
- **Test results:** `python -m pytest harness/tests/test_harness.py -v` → **8 passed**.
- **Exact next step:** Start **Phase 1** in `context/ROADMAP.md` (fix the core backend SQLite/fallback/`.env` bugs + dashboard crash), then Phases 2–3 so `python -m harness` can run live against Model Switcher's `/v1/chat/completions`.

---

## 2026-12-30 (Session 2 — Audit + Architecture & Harness Planning)

- **What changed:**
  - Audited the full backend and root Next.js dashboard; found additional backend bugs (client leak, inactive provider routing, fallback success undercount, Gemini `INVALID_ARGUMENT` → 401, slashless `POST`) and a frontend/backend `ModelRead.stats` contract crash.
  - Restructured project docs into a progressive-disclosure layout: lean [AGENTS.md](../AGENTS.md) shared map, [CLAUDE.md](../CLAUDE.md) pointer, and focused planning docs under `context/` (`VISION.md`, `ARCHITECTURE.md`, `HARNESS_SPEC.md`, `ROADMAP.md`, `KNOWN_ISSUES.md`, `LOG.md`).
  - No application code changed yet.
- **Open decisions to confirm with owner before later phases:**
  1. **Phase 2:** Dashboard server-side auth/proxy design.
  2. **Phase 3:** Should naming an explicit `model` be strict (error if unavailable) or soft preference (silently fall back)?
  3. **Phase 5:** Mini-Harness language — **Python** (recommended, shares backend runtime + OpenAI SDK) or **TypeScript**?
- **Exact next step:** Start **Phase 1** in `context/ROADMAP.md` — write failing API tests against a real temporary SQLite file for bugs #1–#5, then fix them.

---

## 2026-12-30 (Session 1 — Initial Code Review)

- **What changed:** Code reviewed and initial `AGENTS.md` written. No code changed.
- **Test results:** 63 existing backend tests passing (using in-memory SQLite and mocks).
