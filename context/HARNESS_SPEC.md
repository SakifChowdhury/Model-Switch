# Mini-Harness Specification (`harness/`)

## Design Philosophy

A coding harness does not need to be a 50,000-line framework. Following first principles:
- **The model only generates language (and tool call requests).**
- **The harness does everything else:** loads `AGENTS.md`, runs the tool loop, enforces guardrails, manages context size, isolates long tasks into clean phases, and displays live model failovers from Model Switcher.

---

## Stack Choice (Open Decision — Default Recommendation: Python)

- **Recommended: Python** (`harness/` using the official `openai` Python SDK + `rich` for clean terminal UX).
  - *Why:* Shares the same Python runtime as `backend/`, directly validates Step 3's OpenAI Python SDK check, and can be bundled with the router into a single Windows `.exe` later if desired.
- **Alternative: TypeScript** (Node 22 + `openai` npm package, like Tejas Kumar's `diy-harness`).
  - *Confirm preference with owner before Phase 5 begins.*

---

## File-by-File Breakdown

### 1. `cli.py` — Outer Loop & Session UX
- Reads user prompts in a `while True` REPL.
- Loads the target workspace's `AGENTS.md` (or `CLAUDE.md` → `AGENTS.md`) as the initial project map in the system prompt.
- Slash commands for the user:
  - `/model <auto|model_id>` — switch between auto-routing and pinning a specific model.
  - `/status` — show session token usage, step count, active model, and failovers so far.
  - `/compact` — manually compact conversation history.
  - `/clear` — reset conversation history.
  - `/exit` — quit cleanly.
- Displays a compact status line after each turn: active `provider/model`, latency, tokens, and a highlighted **failover badge** if `X-Router-Fallback-Occurred: true`.

### 2. `agent.py` — Inner Agent Loop
- Maintains the `messages` list (the harness owns all memory; always append full assistant messages including `tool_calls`).
- Calls `POST /v1/chat/completions` on Model Switcher with `stream=True` and `tools=[...]`.
- Streams text deltas to the terminal in real time; accumulates streamed `tool_calls` deltas cleanly.
- Loop condition:
  - If no tool calls returned (`finish_reason != "tool_calls"`): print final response and return to user.
  - If tool calls returned: check guardrails → execute each tool via `tools.py` → trim output via `context.py` → append `role: "tool"` messages → repeat.
- **Mid-task failover resilience**:
  - If a stream drops mid-response or returns a retryable error from the router, show a clear notice and let the user retry the turn without losing conversation state.

### 3. `tools.py` & `coding_tools.py` — Tool Registry
Clean registry where each tool defines `name`, `description`, JSON Schema `parameters`, `needs_approval: bool`, and `run(args) -> str`.

Initial coding toolkit (5 core tools):
| Tool | Purpose | Approval Gate? |
| :--- | :--- | :--- |
| `list_files` | List files/directories (ignoring `.git`, `node_modules`, `.venv`) | No (read-only) |
| `read_file` | Read file contents with optional `start_line` / `end_line` | No (read-only) |
| `write_file` | Create or overwrite a file | **Yes** (`y/n`) |
| `edit_file` | Targeted find-and-replace edit in an existing file | **Yes** (`y/n`) |
| `bash` / `shell` | Run a PowerShell / shell command in the workspace | **Yes** (`y/n`) |

### 4. `guardrails.py` — Budgets & Approval Gates
- **Budgets** (configurable via env/CLI flags):
  - `MAX_STEPS_PER_TURN` (default: `25`) — prevents runaway tool loops.
  - `MAX_TOKENS_PER_TURN` (default: `150_000`) — prevents blowing through free-tier rate limits.
  - When a budget is hit, stop cleanly and ask the user whether to continue.
- **Gates (`ask_first`)**:
  - Before executing `write_file`, `edit_file`, or `shell`, display the exact path/diff/command and prompt `Allow? [y/N/always-for-session]`.
  - On denial, return a structured tool result to the model: `"User denied this action. Ask the user what they want to do instead."`

### 5. `context.py` — Context Hygiene & Compaction
- **Trim at the source**: Cap any single tool result (e.g., `8,000` chars) with a note telling the model how to read specific line ranges or filter output.
- **Auto-compaction**: When estimated/reported prompt tokens cross `COMPACT_AT` (configurable, e.g., `60%` of the smallest active free model's context window), summarize older turns into a concise checkpoint while keeping `AGENTS.md` + recent turns intact.
- **Progressive disclosure**: Inject only the lean `AGENTS.md` map into the system prompt; let the model call `read_file` to pull deeper docs only when relevant.

### 6. `phases.py` — Clean-Context Subagent Phases
- Exposes a single extra tool to the lead agent: `run_phase(brief: str) -> str`.
- Spawns a fresh `run_agent` call with an **empty message history** (only system prompt + `AGENTS.md` + `brief`), runs the subtask with the same coding tools and guardrails, and returns a concise summary note to the lead agent.
- Keeps free/smaller models sharp on multi-step tasks by preventing context rot.

---

## Verification Check (Phase 5 Done Criteria)

1. Point `harness/` at `http://localhost:8000/v1` with a valid router API key.
2. Give it a real multi-step coding task (e.g., inspect files, write a small module, run pytest, fix a bug).
3. Force the primary model to fail partway through the task (e.g., via mock failure or disabling/rate-limiting it).
4. Confirm:
   - The router switches to the backup model.
   - The harness displays the failover, keeps the conversation intact, respects approval gates, and finishes the task cleanly.
