# Known Issues & Code Audit Findings

Updated `2026-12-30` after completing all 27 audit & hardening items (Groups A–F).

---

## Resolved Issues (Verified by Automated Tests)

1. ~~Circuit breaker timezone crash on SQLite~~ — Fixed (`selector.py`; `test_phase1_sqlite_bugs.py`).
2. ~~Missing API key stops fallback~~ — Fixed (`engine.py`; `test_phase1_sqlite_bugs.py`).
3. ~~Total failures rolled back on exception~~ — Fixed (`engine.py`; `test_phase1_sqlite_bugs.py`).
4. ~~SQLite JSON capability filter broken~~ — Fixed (`api/models.py`; `test_phase1_sqlite_bugs.py`).
5. ~~`.env` keys not reaching adapters under uvicorn~~ — Fixed (`main.py`).
6. ~~Unauthenticated API / SSRF / permissive CORS~~ — Fixed (`core/security.py`, `main.py`; `test_phase2_security.py`).
7. ~~Fallback requests undercounted, inactive providers routed, `httpx.AsyncClient` leak, slashless `POST`, Gemini `INVALID_ARGUMENT`/multi-part/`retry-after`, duplicate `database_url` validator~~ — Fixed (`test_phase1_sqlite_bugs.py`).
8. ~~Dashboard `ModelRead.stats` crash, direct browser calls bypassing `/api/proxy`, unauthenticated proxy, `vercel.json` `/api/:path*` catching `/api/proxy`~~ — Fixed (`lib/api/client.ts`, `lib/auth.ts`, `app/api/auth/login/route.ts`, `app/api/proxy/[...path]/route.ts`, `vercel.json`, `next.config.ts`).
9. ~~OpenRouter not auto-registered / no sync / vanished models deleted / 9Router always on~~ — Fixed (`database.py`, `services/sync.py`, `openrouter.py`, `ninerouter.py`; `test_group_b_sync_and_providers.py`).
10. ~~Tool requests reaching non-tool models, no strict mode, account-wide OpenRouter 429 not resting all OpenRouter models, mid-stream failure not recorded~~ — Fixed (`selector.py`, `engine.py`, `openai_api.py`, `openrouter.py`; `test_group_c_routing.py`).
11. ~~Harness mid-stream crash, workspace `.env` hijack, `OPENAI_API_KEY` fallback, unstripped shell env, readable `.env`/key files, broad shell always-allow, unvalidated tool args~~ — Fixed (`harness/*`; `test_stream_recovery.py`, `test_group_e_security.py`).
12. ~~Benchmark missing `--save-score`, strict mode, `not_measured`, and quota confirmation~~ — Fixed (`benchmark_tools.py`; `test_group_d_benchmark.py`).

---

## Remaining Open Items

1. **Legacy `frontend/` duplicate** — Still present in repo pending owner confirmation to delete (ignored by root `eslint.config.mjs`).
2. **Live provider verification & benchmark run** — Pending owner adding free API keys (`OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`) to `backend/.env`.
3. **Minor dashboard cleanup** — `app/requests/page.tsx` still displays `winning_model_id` (DB UUID) and `lib/api/health.ts` still exports unused `getProviderHealthProbe`.
