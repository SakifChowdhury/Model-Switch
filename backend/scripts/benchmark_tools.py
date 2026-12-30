"""
backend/scripts/benchmark_tools.py
----------------------------------
Repeatable tool-calling reliability benchmark for free models routed through
Model Switcher's OpenAI-compatible `/v1/chat/completions` endpoint.

Tests 4 concrete behaviors per model (strict mode):
  1. right_tool_choice  - picks `read_file` with valid JSON `path` argument
  2. structured_args    - picks `edit_file` with valid JSON `path`, `old_text`, `new_text`
  3. tool_result_follow - incorporates a `role: "tool"` result into a final answer
  4. abstain_no_tool    - answers a plain math question directly without calling tools

Safety & accuracy guarantees:
  - Always tests a named model in strict mode (`strict: true` + `X-Router-Strict: true`)
    and verifies `X-Router-Model` matches the intended model.
  - Refuses `--save-score` with `--model auto`.
  - Records 429 / network / 5xx errors as `"not_measured"` (never a wrong answer) and
    never saves a score from an incomplete run.
  - Shows expected request count and asks confirmation before starting (unless `--yes`).
  - Saves raw results in `benchmarks/` with model, date, and settings.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

EXPECTED_REQUESTS_PER_MODEL = 4

SAMPLE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file from the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace exact text in a workspace file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
]


class NotMeasuredError(RuntimeError):
    """Raised when a case could not be measured (429, network error, 5xx, wrong model)."""


def _call_strict(
    client: httpx.Client,
    base_url: str,
    api_key: str,
    target_model: str,
    payload: dict[str, Any],
) -> tuple[dict[str, Any], float, str]:
    headers = {
        "Content-Type": "application/json",
        "X-Router-Strict": "true",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    body = dict(payload)
    body["strict"] = True

    t0 = time.monotonic()
    try:
        resp = client.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
    except httpx.RequestError as exc:
        raise NotMeasuredError(f"Network error: {exc}") from exc
    latency_ms = (time.monotonic() - t0) * 1000

    if resp.status_code in (429, 502, 503, 504) or resp.status_code >= 500:
        raise NotMeasuredError(f"HTTP {resp.status_code}: {resp.text[:200]}")
    if resp.status_code >= 400:
        raise NotMeasuredError(f"HTTP {resp.status_code}: {resp.text[:200]}")

    answered_model = resp.headers.get("x-router-model", "")
    if target_model != "auto" and answered_model and answered_model != target_model:
        raise NotMeasuredError(
            f"Model mismatch: requested '{target_model}', but X-Router-Model was '{answered_model}'."
        )

    return resp.json(), latency_ms, answered_model or target_model


def _api_root_from_v1(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/v1"):
        return clean[:-3]
    return clean


def save_score_to_router(
    *,
    base_url: str,
    model: str,
    score: float,
    admin_key: str,
    client: httpx.Client | None = None,
) -> bool:
    """Persist a measured tool_call_score via the router's admin API."""
    if model == "auto":
        raise ValueError("Cannot save a benchmark score for --model auto.")

    owns = client is None
    http = client or httpx.Client(timeout=30.0)
    api_root = _api_root_from_v1(base_url)
    headers = {"Content-Type": "application/json"}
    if admin_key:
        headers["Authorization"] = f"Bearer {admin_key}"

    try:
        list_resp = http.get(f"{api_root}/api/v1/models", headers=headers)
        list_resp.raise_for_status()
        models = list_resp.json()
        match = next((m for m in models if m.get("model_id") == model), None)
        if match is None:
            raise RuntimeError(f"Model '{model}' not found in router registry.")

        patch_resp = http.patch(
            f"{api_root}/api/v1/models/{match['id']}",
            headers=headers,
            json={"tool_call_score": score},
        )
        patch_resp.raise_for_status()
        return True
    finally:
        if owns:
            http.close()


def run_benchmark(
    *,
    base_url: str,
    model: str,
    api_key: str = "",
    temperature: float = 0.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    owns = client is None
    http = client or httpx.Client(timeout=60.0)
    cases: list[dict[str, Any]] = []

    def _run_case(name: str, payload: dict[str, Any], evaluator) -> None:
        try:
            data, ms, answered_model = _call_strict(http, base_url, api_key, model, payload)
            msg = data["choices"][0]["message"]
            passed = bool(evaluator(msg))
            cases.append(
                {
                    "name": name,
                    "status": "passed" if passed else "failed",
                    "passed": passed,
                    "answered_model": answered_model,
                    "latency_ms": round(ms, 1),
                }
            )
        except NotMeasuredError as exc:
            cases.append(
                {
                    "name": name,
                    "status": "not_measured",
                    "passed": False,
                    "error": str(exc),
                }
            )
        except Exception as exc:
            cases.append(
                {
                    "name": name,
                    "status": "failed",
                    "passed": False,
                    "error": str(exc),
                }
            )

    try:
        # Case 1: Right tool chosen + valid JSON
        def _eval_c1(msg: dict[str, Any]) -> bool:
            tcs = msg.get("tool_calls") or []
            if not tcs or tcs[0]["function"]["name"] != "read_file":
                return False
            args = json.loads(tcs[0]["function"]["arguments"])
            return isinstance(args, dict) and "README.md" in str(args.get("path", ""))

        _run_case(
            "right_tool_choice",
            {
                "model": model,
                "messages": [{"role": "user", "content": "Read the file README.md using the read_file tool."}],
                "tools": SAMPLE_TOOLS,
                "temperature": temperature,
            },
            _eval_c1,
        )

        # Case 2: Structured multi-argument JSON
        def _eval_c2(msg: dict[str, Any]) -> bool:
            tcs = msg.get("tool_calls") or []
            if not tcs or tcs[0]["function"]["name"] != "edit_file":
                return False
            args = json.loads(tcs[0]["function"]["arguments"])
            return (
                isinstance(args, dict)
                and bool(args.get("path"))
                and bool(args.get("old_text"))
                and args.get("new_text") is not None
            )

        _run_case(
            "structured_args",
            {
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": "Use edit_file on app.py to replace 'DEBUG = True' with 'DEBUG = False'.",
                    }
                ],
                "tools": SAMPLE_TOOLS,
                "temperature": temperature,
            },
            _eval_c2,
        )

        # Case 3: Follow-up after tool result
        def _eval_c3(msg: dict[str, Any]) -> bool:
            return "2.4.1" in str(msg.get("content") or "") and not msg.get("tool_calls")

        _run_case(
            "tool_result_follow",
            {
                "model": model,
                "messages": [
                    {"role": "user", "content": "What version is in version.txt?"},
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_v1",
                                "type": "function",
                                "function": {"name": "read_file", "arguments": '{"path": "version.txt"}'},
                            }
                        ],
                    },
                    {"role": "tool", "tool_call_id": "call_v1", "name": "read_file", "content": "2.4.1"},
                ],
                "tools": SAMPLE_TOOLS,
                "temperature": temperature,
            },
            _eval_c3,
        )

        # Case 4: Abstain when no tool is needed
        def _eval_c4(msg: dict[str, Any]) -> bool:
            return "4" in str(msg.get("content") or "") and not msg.get("tool_calls")

        _run_case(
            "abstain_no_tool",
            {
                "model": model,
                "messages": [{"role": "user", "content": "What is 2 + 2? Reply with just the number."}],
                "tools": SAMPLE_TOOLS,
                "temperature": temperature,
            },
            _eval_c4,
        )
    finally:
        if owns:
            http.close()

    passed = sum(1 for c in cases if c["status"] == "passed")
    failed = sum(1 for c in cases if c["status"] == "failed")
    not_measured = sum(1 for c in cases if c["status"] == "not_measured")
    complete = not_measured == 0 and len(cases) == EXPECTED_REQUESTS_PER_MODEL
    score = round(passed / len(cases), 3) if complete else None

    return {
        "model": model,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "settings": {
            "base_url": base_url,
            "strict": True,
            "temperature": temperature,
            "expected_requests": EXPECTED_REQUESTS_PER_MODEL,
        },
        "complete": complete,
        "passed": passed,
        "failed": failed,
        "not_measured": not_measured,
        "total": len(cases),
        "tool_call_score": score,
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark tool-calling reliability through Model Switcher.")
    parser.add_argument("--base-url", default=os.environ.get("ROUTER_BASE_URL", "http://127.0.0.1:8000/v1"))
    parser.add_argument("--model", required=False, default="auto", help="Exact model ID to benchmark")
    parser.add_argument("--api-key", default=os.environ.get("ROUTER_API_KEY", ""))
    parser.add_argument("--admin-key", default=os.environ.get("ADMIN_API_KEY", ""))
    parser.add_argument("--save-score", action="store_true", help="Save complete score via admin API")
    parser.add_argument("--out", default="", help="Output JSON path (default: benchmarks/tool_bench_<model>_<date>.json)")
    parser.add_argument("--yes", action="store_true", help="Skip pre-run quota confirmation prompt")
    args = parser.parse_args(argv)

    if args.save_score and args.model in ("auto", "", None):
        print(
            "Error: --save-score cannot be used with --model auto. Specify an exact model ID.",
            file=sys.stderr,
        )
        return 2

    if not args.yes:
        print(
            f"Benchmark plan: model='{args.model}' (strict mode) -> "
            f"{EXPECTED_REQUESTS_PER_MODEL} requests will be sent to {args.base_url}."
        )
        answer = input("Proceed? [y/N]: ").strip().lower()
        if answer not in ("y", "yes"):
            print("Benchmark cancelled.")
            return 0

    result = run_benchmark(base_url=args.base_url, model=args.model, api_key=args.api_key)
    print(json.dumps(result, indent=2))

    # Save raw results in benchmarks/ by default
    safe_model = re.sub(r"[^a-zA-Z0-9._-]+", "_", args.model)
    date_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    out_path = Path(args.out) if args.out else Path("benchmarks") / f"tool_bench_{safe_model}_{date_tag}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Saved raw results to {out_path}")

    if args.save_score:
        if not result["complete"] or result["tool_call_score"] is None:
            print(
                "Refusing to save score: run was incomplete (one or more cases were not_measured).",
                file=sys.stderr,
            )
            return 1
        save_score_to_router(
            base_url=args.base_url,
            model=args.model,
            score=float(result["tool_call_score"]),
            admin_key=args.admin_key,
        )
        print(f"Saved tool_call_score={result['tool_call_score']} for '{args.model}' via admin API.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
