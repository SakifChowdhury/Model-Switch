# Model Switcher + Mini-Harness

A local-first **OpenAI-compatible AI Model Router** paired with a **lightweight coding agent harness** designed to keep coding tasks running on free models — even when a model hits rate limits, times out, or fails mid-task.

---

## Why This Exists

Tools like OpenRouter and 9Router already provide basic model routing. Model Switcher adds:
1. **OpenAI-compatible failover for coding agents**: `/v1/chat/completions` (with `tools`, `tool_choice`, `tool_calls`, `role: "tool"`, and SSE `stream: true`) plus `/v1/models`.
2. **Pre-first-chunk streaming failover + rate-limit rest windows**: Respects `429 Retry-After` per model, opens a SQLite-safe circuit breaker after consecutive failures, and never splices two models' streamed outputs together.
3. **Measured tool-call routing**: Includes a repeatable tool-calling benchmark (`backend/scripts/benchmark_tools.py`) whose `tool_call_score` feeds directly into candidate ranking when `tools` are present.
4. **Built-in Mini-Harness (`harness/`)**: A clean, readable ~7-file coding agent (Tools + Guardrails + Context Compaction + Clean-Context `run_phase` subagents) that displays live failover banners (`X-Router-*` headers) and loads any repo's `AGENTS.md` map.
5. **Standalone Windows `.exe`**: Packaged with PyInstaller (`dist/model-switcher.exe`) so you can start the local router + Mini-Harness without installing Python.

---

## Architecture

```text
model-switcher/
├── AGENTS.md                  # Shared project map (progressive disclosure)
├── CLAUDE.md                  # Pointer to AGENTS.md
├── context/                   # Focused planning, architecture, spec & log docs
├── backend/                   # FastAPI + async SQLAlchemy + SQLite router
│   ├── app/api/openai_api.py  # OpenAI-compatible /v1/chat/completions & /v1/models
│   ├── app/providers/         # Groq, Google Gemini, OpenRouter (:free), 9Router, Mock
│   ├── app/router/            # Selector (tool score + health + latency) & Fallback Engine
│   └── scripts/benchmark_tools.py
├── harness/                   # Lightweight Python coding harness (`python -m harness`)
├── app/, components/, lib/    # Next.js 16 observability dashboard + server auth proxy
└── launcher.py                # Unified entry point for `dist/model-switcher.exe`
```

---

## Quick Start

### Option A: Standalone Windows Executable
1. Copy `backend/.env.example` to `.env` next to `model-switcher.exe` and add your free provider keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`).
2. Run:
   ```powershell
   .\dist\model-switcher.exe            # Starts local router + Mini-Harness CLI
   .\dist\model-switcher.exe serve      # Starts only the router API (http://127.0.0.1:8000)
   .\dist\model-switcher.exe harness    # Runs only the Mini-Harness CLI
   .\dist\model-switcher.exe benchmark  # Runs the tool-calling benchmark
   ```

### Option B: From Source (Windows PowerShell)

**Backend:**
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

**Mini-Harness:**
```powershell
.\backend\.venv\Scripts\python -m harness --base-url http://127.0.0.1:8000/v1 --model auto
```

**Dashboard:**
```powershell
npm install
$env:NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000"
npm run dev
```

---

## Security

- Set `ROUTER_API_KEY` (for `/v1/*` and read endpoints) and a separate `ADMIN_API_KEY` (for provider/model mutations) in `.env`.
- On Vercel, the backend refuses to boot if `ROUTER_API_KEY` is unset.
- `api_key_env_var` and `base_url` are validated against strict allowlists to prevent secret exfiltration and SSRF.
- The Next.js dashboard includes a server-side proxy at `/api/proxy/[...path]` so keys never enter the browser bundle.

---

## Testing & Limitations

- **Backend tests:** `cd backend; .\.venv\Scripts\python -m pytest -q` (74 tests covering real SQLite circuit breaker, auth, SSRF guards, OpenAI Python SDK streaming/tools, rate-limit rest windows, and OpenRouter `:free` discovery).
- **Harness & live integration tests:** `.\backend\.venv\Scripts\python -m pytest harness/tests/ -v` (9 tests including a live Uvicorn + SQLite + SSE failover test).
- **Live provider benchmarks:** Run `backend/scripts/benchmark_tools.py` with your own free API keys in `.env` to record real per-model `tool_call_score` results.
