# Model Switcher + Mini-Harness — Shared Agent Map

Read this file first. Keep it short — it is the **map** of the repo. Load only the files under `context/` that you need for your current task.

Workspace rules in `../GEMINI.md` (commit style, never push, never touch `agent-team/`) also apply here.

## Repo Map

| Path | What lives here | When to read |
| :--- | :--- | :--- |
| `context/VISION.md` | Project goal, why this exists, what "finished" means | When aligning on scope or writing README/demos |
| `context/ARCHITECTURE.md` | Full system architecture (Router + Mini-Harness + Dashboard) | Before changing APIs, schemas, adapters, or harness design |
| `context/HARNESS_SPEC.md` | Detailed spec for our lightweight coding harness (`harness/`) | When designing or building the mini-harness |
| `context/ROADMAP.md` | Ordered build phases & progress checklist (source of truth) | Before starting any step; tick boxes only after checks pass |
| `context/KNOWN_ISSUES.md` | Confirmed backend & frontend bugs from code audit | During Phase 1 bug fixes and dashboard repair |
| `context/LOG.md` | Handoff log & open decisions (newest first) | At start and end of every session |
| `backend/` | FastAPI + async SQLAlchemy + SQLite router | Router backend work |
| `app/`, `components/`, `lib/`, `types/` | Next.js 16 dashboard (repo root — **edit this copy**) | Dashboard work |
| `frontend/` | Legacy duplicate of dashboard (**do not edit**; scheduled for removal) | Only when comparing before deletion |
| `harness/` | Lightweight Python coding agent harness (`python -m harness`) | Harness work |
| `lib/harness/core.ts`, `app/harness/` | Web Harness: browser-side agent loop for the hosted site, no shell tool (`npm test`) | Web Harness work |

## Running Locally (Windows PowerShell)

Backend (from `backend/`):
```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000
```

Dashboard (from repo root):
```powershell
npm install
$env:NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000"
npm run dev
```

*Note:* This Next.js 16 version may differ from older conventions — check `node_modules/next/dist/docs/` before editing dashboard code.

## Non-Negotiable Rules

- **Stay on the current phase** in `context/ROADMAP.md`. Tick a box only when its verification check actually passes.
- **Run tests before and after each change.** Never weaken a test to make it pass.
- **Never invent results** or present mock output as real.
- **Never print, log, or commit API keys.** Keys live only in git-ignored `.env` files.
- **Use only free models** unless the owner explicitly approves spending money.
- **Do not push, deploy, change Vercel settings, or make the repo public** without asking the owner.
- **Edit the root dashboard**, never `frontend/`.
- **Update `context/LOG.md`** before stopping any work session.
