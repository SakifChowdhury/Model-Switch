# Known Issues & Code Audit Findings

Confirmed from reading the codebase on `2026-12-30` (base commit `5b7dcd5`).

---

## Critical Router Bugs (Originally Identified)

1. **Circuit breaker crashes after 3 failures** (`backend/app/router/selector.py:79-83`)
   - SQLite returns naive `circuit_open_until` datetimes; `is_circuit_open()` compares against timezone-aware `datetime.now(timezone.utc)`, raising `TypeError` (500 on every subsequent request).
2. **Missing API key stops fallback** (`backend/app/router/engine.py:196`, `backend/app/providers/base.py:152-165`)
   - `_get_api_key()` raises `ConfigurationError`, which is not caught in the fallback loop (only `ProviderError` is caught).
3. **Total failures are not saved** (`backend/app/database.py:162-167`, `backend/app/router/engine.py:236-241`)
   - Raising `AllModelsFailedError` triggers `session.rollback()`, erasing the `RoutingRequest`, `RequestAttempt`s, and failure counts—so the circuit breaker never opens.
4. **Capability filter broken on SQLite** (`backend/app/api/models.py:34-36`)
   - `Model.capabilities.contains([capability])` returns empty results on SQLite.
5. **`.env` keys do not reach provider adapters** (`backend/app/main.py`, `backend/app/providers/base.py:159`)
   - `pydantic-settings` reads `.env` into `Settings`, but adapters read `os.environ` directly; `main.py` never calls `load_dotenv()`.

---

## Security Gaps

6. **No authentication on any endpoint** (`backend/app/api/*`)
   - Anyone can spend AI quota, modify providers/models, or point `base_url` to an attacker server to capture API keys.
7. **Overly permissive CORS** (`backend/app/main.py:77-83`)
   - `allow_origins=["*"]` combined with `allow_credentials=True`.

---

## Additional Backend Bugs (Found in Full Audit)

8. **Fallback requests undercounted in success metrics** (`backend/app/api/health.py:85-90`)
   - `successful_requests` only counts `RequestStatus.SUCCESS`, omitting `RequestStatus.FALLBACK`.
9. **Inactive providers still routed to** (`backend/app/router/engine.py:279-286`)
   - `_load_candidates()` only checks `Model.is_enabled`, ignoring `Provider.status` (`inactive`/`error`).
10. **Trailing-slash mismatch on `POST`** (`backend/app/main.py:73`, `api/models.py:45`, `api/providers.py:30`)
    - `redirect_slashes=False` is set, but `POST "/"` lacks a slashless `""` alias (unlike `GET`).
11. **`httpx.AsyncClient` connection leak** (`backend/app/router/engine.py:141`)
    - A new adapter (and `httpx.AsyncClient`) is built on every attempt and `adapter.close()` is never called.
12. **Gemini adapter edge cases** (`backend/app/providers/google.py`)
    - Line 353: maps any `INVALID_ARGUMENT` error to `ProviderAuthError` (401).
    - Line 111–112: overwrites `systemInstruction` if multiple system messages exist.
    - Line 212: only reads `parts[0]` of multi-part responses.
    - Line 359: does not parse `retry-after` header on 429.
13. **Duplicate `database_url` validator** (`backend/app/config.py:46-54`, `94-103`)
    - Two overlapping `@field_validator("database_url")` methods exist on `Settings`.

---

## Frontend / Dashboard Bugs (Found in Full Audit)

14. **`ModelRead` vs `Model` schema mismatch — crashes Dashboard & Models pages**
    - Backend (`schemas/models.py:113-150`) nests stats under `model.stats.*` and omits `provider`.
    - Frontend (`types/index.ts:13-32`) expects stats flat on `Model` + `model.provider`.
    - `ModelTable.tsx:135` passes `undefined` (`model.health_status`) into `StatusBadge.tsx:10`, which calls `status.toLowerCase()` → runtime `TypeError`.
15. **Misleading hardcoded UI indicators**
    - `app/page.tsx:118-121, 210`: hardcodes `"System Online"` and defaults DB to `"Connected"` even when `getHealth()` fails.
    - `app/providers/page.tsx:183`: hardcodes `"Env Configured"` in green without checking server env vars.
    - `app/requests/page.tsx:196`: displays internal DB UUID (`winning_model_id`) instead of model name.
16. **Dead frontend helper & suppressed TS checks**
    - `lib/api/health.ts:12-23` calls non-existent `/api/v1/health/providers/{id}`.
    - `next.config.ts:4-6` sets `typescript: { ignoreBuildErrors: true }`.
