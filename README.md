# model-switch

A local-first **OpenAI-compatible AI Model Router** paired with a **lightweight coding agent harness** designed to keep coding tasks running on free models — even when a model hits rate limits, vanishes from a free pool, or drops mid-stream.

---

## Screenshots & Demo

> **TODO — Real Dashboard Screenshot:**
> `<!-- Add a real screenshot of the running dashboard here once captured -->`

> **TODO — Live Mid-Task Failover Demo GIF:**
> `<!-- Add a real recording of python -m harness completing a task across a model failover here -->`

---

## What It Actually Does

1. **OpenAI-compatible router (`/v1/chat/completions`, `/v1/models`)**:
   - Supports `model: "auto"` (automatic selection) or naming a specific model.
   - Naming a model falls back to another healthy model by default; pass `"strict": true` in the JSON body or header `X-Router-Strict: true` to return an error (`503`) instead of falling back.
   - Requests containing `tools` are routed **only** to models marked as supporting tools (`"tools"` or `"function_calling"` in `capabilities`).
   - Supports SSE streaming (`stream: true`) with streamed `tool_calls`. Failover happens **only before the first chunk** is sent; if a stream breaks mid-response, the router records the failed attempt, updates model health, emits a `stream_interrupted` SSE error event, and never splices two models' output.
   - Emits `X-Router-Provider`, `X-Router-Model`, `X-Router-Fallback-Occurred`, and `X-Router-Attempts` headers.
2. **Free-model providers & live sync**:
   - **Groq** (`llama-3.1-8b-instant`) and **Google Gemini** (`gemini-2.5-flash`) are seeded on startup with `"tools"` capability.
   - **OpenRouter**: automatically registered whenever `OPENROUTER_API_KEY` is set (including on existing databases). Non-blocking startup sync and admin-only `POST /api/v1/providers/sync` import only models that are **free**, **output text**, and **support `tools`**. Models that disappear from the live list are marked `is_available = false` while keeping their history, `is_enabled`, and `priority`.
   - **9Router (optional)**: registered only when `NINEROUTER_ENABLED=true`. Loads models from `NINEROUTER_BASE_URL/models` (default `http://127.0.0.1:20128/v1`), never crashes when 9Router is offline, and never auto-labels 9Router models as `free`.
   - **Rate limits**: a single-model `429` rests that model until `retry-after`; an account-wide OpenRouter `429` (`X-RateLimit-Reset`) rests all OpenRouter models until reset and moves traffic to another provider.
3. **Lightweight Coding Harness (`harness/`)**:
   - Outer REPL + inner streaming tool loop (`list_files`, `read_file`, `write_file`, `edit_file`, `shell`) + step/token budgets + `y/n` approval gates (with `"always"` on `shell` scoped strictly to that exact command) + `AGENTS.md` progressive disclosure + output trimming + compaction + `run_phase` clean-context subagent tool.
   - Survives mid-stream breaks: discards partial replies, never executes tools from an incomplete reply, never re-runs already-completed tools, and retries the step up to `max_stream_retries`.
   - Security defaults: never reads `.env` from the workspace being edited, never falls back to `OPENAI_API_KEY`, strips secret env vars from child `shell` processes, blocks file tools from reading `.env` and common key files by default, and rejects invalid JSON / missing required tool arguments before running tools.
4. **Repeatable Tool-Calling Benchmark (`backend/scripts/benchmark_tools.py`)**:
   - Tests a named model in strict mode, verifies `X-Router-Model`, treats `429`/network errors as `not_measured` (never a wrong answer), asks confirmation before spending quota, saves raw results to `benchmarks/`, and optionally saves complete scores to the router with `--save-score` (refused with `--model auto` or incomplete runs).

---

## Repo Layout

```text
model-switch/
├── AGENTS.md                  # Shared project map (progressive disclosure)
├── CLAUDE.md                  # Pointer to AGENTS.md
├── context/                   # Vision, architecture, harness spec, roadmap, known issues, log
├── backend/                   # FastAPI + async SQLAlchemy + SQLite router
├── harness/                   # Lightweight Python coding harness (`python -m harness`)
├── app/, components/, lib/    # Next.js 16 observability dashboard (edit this copy)
├── frontend/                  # Legacy duplicate of the dashboard (do not edit)
└── launcher.py                # Entry point for building the standalone Windows .exe
```

---

## Setup & Running Locally (Windows PowerShell)

### 1. Clone the repository
```powershell
git clone https://github.com/SakifChowdhury/model-switch.git
cd model-switch
```

### 2. Configure environment variables
Copy `backend/.env.example` to `backend/.env` and add your own free API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`) plus `ROUTER_API_KEY` and `ADMIN_API_KEY`. Never commit `.env`.

### 3. Run the Backend
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

### 4. Run the Coding Harness
Configure the harness in your user config file (`~/.config/model-switch/.env` or `%LOCALAPPDATA%\ModelSwitcher\.env` — it intentionally ignores `.env` inside the project you are editing):
```powershell
.\backend\.venv\Scripts\python -m harness --base-url http://127.0.0.1:8000/v1 --model auto
```

### 5. Run the Dashboard
```powershell
npm install
$env:BACKEND_API_URL = "http://127.0.0.1:8000"
npm run dev
```
All browser API calls route through `/api/proxy/*` on the Next.js server, keeping `ROUTER_API_KEY` and `ADMIN_API_KEY` out of the browser bundle. When hosted (e.g. Vercel), set `DASHBOARD_PASSWORD` to at least 16 characters — otherwise a hosted copy refuses all proxy requests (`503`).

### 6. Host on Vercel (router + Web Harness)
The dashboard, the Python router and the Web Harness (`/harness`) deploy together. In the Vercel project, set these environment variables, then redeploy:

| Variable | Purpose |
| :--- | :--- |
| `ROUTER_API_KEY` | Long random value. The API will not start without it. |
| `ADMIN_API_KEY` | A different long random value, for changing models and providers. |
| `DASHBOARD_PASSWORD` | At least 16 characters. Protects the website. |
| `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY` | At least one. |

**How the Web Harness differs from `python -m harness`:** its agent loop and file tools run in the browser on files you add, with approval for each change. It has no shell tool, so it cannot run code or tests. Files stay in the browser, except for what the agent sends to the AI provider.

**Hosting limit:** Vercel uses a temporary SQLite file, so request history, model scores and on/off choices reset regularly.

### 7. Standalone Windows Executable (`.exe`)
Prebuilt `model-switcher.exe` binaries are distributed via **GitHub Releases**, not committed to this Git repository. To build one locally from source:
```powershell
.\backend\.venv\Scripts\python -m pip install pyinstaller
.\backend\.venv\Scripts\python -m PyInstaller --noconfirm --clean --onefile --name model-switcher --paths . --paths backend --hidden-import aiosqlite --hidden-import sqlite3 --hidden-import uvicorn.logging --hidden-import uvicorn.loops --hidden-import uvicorn.loops.auto --hidden-import uvicorn.protocols --hidden-import uvicorn.protocols.http --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.websockets --hidden-import uvicorn.protocols.websockets.auto --hidden-import uvicorn.lifespan --hidden-import uvicorn.lifespan.on --collect-submodules app --collect-submodules harness launcher.py
```

---

## Live Benchmark Results

> **TODO — Real Measured Tool-Calling Benchmark Table:**
> Run `python backend/scripts/benchmark_tools.py --model <exact-model-id> --save-score` with live API keys in `backend/.env` and paste the measured results from `benchmarks/` here.
>
> | Model | Provider | Date (UTC) | Passed / Total | Not Measured | Score |
> | :--- | :--- | :--- | :--- | :--- | :--- |
> | *(not yet measured live)* | — | — | — | — | — |

---

## Testing Status (Honest Breakdown)

- **Tested with mocks & real temporary SQLite files (automated):**
  - Backend unit + real-SQLite API tests (`backend/tests/`): circuit breaker cooldown, missing-key fallback, persisted total failures, SQLite capability filtering, Bearer `ROUTER_API_KEY` + `ADMIN_API_KEY`, SSRF/env-var allowlists, Vercel boot guard, OpenAI Python SDK (`/v1/models`, tools, SSE streaming), strict mode, tool gating, account-wide OpenRouter `429` + `X-RateLimit-Reset`, mid-stream failure telemetry, OpenRouter/9Router sync & vanished-model availability, and benchmark `--save-score` / `not_measured` logic.
  - Web Harness core (`npm test`): path and secret blocking, approvals, Stop, broken-stream retry, compaction and zip download.
  - Harness unit + live local Uvicorn/SQLite/SSE failover integration tests (`harness/tests/`): coding tools, workspace confinement, secret-file blocking, sanitized shell env, exact-command shell always-allow, invalid/missing argument rejection, mid-stream discard & retry without re-running completed tools, and `run_phase` isolation.
- **Not yet tested live (requires owner's API keys in `backend/.env`):**
  - Live OpenRouter plain + tool-call requests and live free-model benchmark runs.
