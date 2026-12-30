# Handoff & Decision Log

Newest first. Before stopping any session, record what changed, test results, open decisions, and the exact next step.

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
