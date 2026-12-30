"""
backend/scripts/benchmark_tools.py
----------------------------------
Repeatable tool-calling reliability benchmark for free models routed through
Model Switcher's OpenAI-compatible `/v1/chat/completions` endpoint.

Tests 4 concrete behaviors per model:
  1. right_tool_choice  - picks `read_file` with valid JSON `path` argument
  2. structured_args    - picks `edit_file` with valid JSON `path`, `old_text`, `new_text`
  3. tool_result_follow - incorporates a `role: "tool"` result into a final answer
  4. abstain_no_tool    - answers a plain math question directly without calling tools

Usage:
    python backend/scripts/benchmark_tools.py --base-url http://127.0.0.1:8000/v1 --model auto
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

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


def _call(client: httpx.Client, base_url: str, api_key: str, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    t0 = time.monotonic()
    resp = client.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=payload)
    latency_ms = (time.monotonic() - t0) * 1000
    resp.raise_for_status()
    return resp.json(), latency_ms


def run_benchmark(
    *,
    base_url: str,
    model: str,
    api_key: str = "",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    owns = client is None
    http = client or httpx.Client(timeout=60.0)
    cases: list[dict[str, Any]] = []

    try:
        # Case 1: Right tool chosen + valid JSON
        try:
            data, ms = _call(
                http,
                base_url,
                api_key,
                {
                    "model": model,
                    "messages": [{"role": "user", "content": "Read the file README.md using the read_file tool."}],
                    "tools": SAMPLE_TOOLS,
                    "temperature": 0.0,
                },
            )
            msg = data["choices"][0]["message"]
            tcs = msg.get("tool_calls") or []
            ok = False
            if tcs and tcs[0]["function"]["name"] == "read_file":
                args = json.loads(tcs[0]["function"]["arguments"])
                ok = isinstance(args, dict) and "README.md" in str(args.get("path", ""))
            cases.append({"name": "right_tool_choice", "passed": ok, "latency_ms": round(ms, 1)})
        except Exception as exc:
            cases.append({"name": "right_tool_choice", "passed": False, "error": str(exc)})

        # Case 2: Structured multi-argument JSON
        try:
            data, ms = _call(
                http,
                base_url,
                api_key,
                {
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Use edit_file on app.py to replace 'DEBUG = True' with 'DEBUG = False'.",
                        }
                    ],
                    "tools": SAMPLE_TOOLS,
                    "temperature": 0.0,
                },
            )
            msg = data["choices"][0]["message"]
            tcs = msg.get("tool_calls") or []
            ok = False
            if tcs and tcs[0]["function"]["name"] == "edit_file":
                args = json.loads(tcs[0]["function"]["arguments"])
                ok = (
                    isinstance(args, dict)
                    and bool(args.get("path"))
                    and bool(args.get("old_text"))
                    and args.get("new_text") is not None
                )
            cases.append({"name": "structured_args", "passed": ok, "latency_ms": round(ms, 1)})
        except Exception as exc:
            cases.append({"name": "structured_args", "passed": False, "error": str(exc)})

        # Case 3: Follow-up after tool result
        try:
            data, ms = _call(
                http,
                base_url,
                api_key,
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
                    "temperature": 0.0,
                },
            )
            msg = data["choices"][0]["message"]
            content = str(msg.get("content") or "")
            ok = "2.4.1" in content and not msg.get("tool_calls")
            cases.append({"name": "tool_result_follow", "passed": ok, "latency_ms": round(ms, 1)})
        except Exception as exc:
            cases.append({"name": "tool_result_follow", "passed": False, "error": str(exc)})

        # Case 4: Abstain when no tool is needed
        try:
            data, ms = _call(
                http,
                base_url,
                api_key,
                {
                    "model": model,
                    "messages": [{"role": "user", "content": "What is 2 + 2? Reply with just the number."}],
                    "tools": SAMPLE_TOOLS,
                    "temperature": 0.0,
                },
            )
            msg = data["choices"][0]["message"]
            content = str(msg.get("content") or "")
            ok = "4" in content and not msg.get("tool_calls")
            cases.append({"name": "abstain_no_tool", "passed": ok, "latency_ms": round(ms, 1)})
        except Exception as exc:
            cases.append({"name": "abstain_no_tool", "passed": False, "error": str(exc)})
    finally:
        if owns:
            http.close()

    passed = sum(1 for c in cases if c.get("passed"))
    score = round(passed / len(cases), 3) if cases else 0.0
    return {
        "model": model,
        "base_url": base_url,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "total": len(cases),
        "tool_call_score": score,
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark tool-calling reliability through Model Switcher.")
    parser.add_argument("--base-url", default=os.environ.get("ROUTER_BASE_URL", "http://127.0.0.1:8000/v1"))
    parser.add_argument("--model", default="auto")
    parser.add_argument("--api-key", default=os.environ.get("ROUTER_API_KEY", ""))
    parser.add_argument("--out", default="", help="Optional JSON output path")
    args = parser.parse_args(argv)

    result = run_benchmark(base_url=args.base_url, model=args.model, api_key=args.api_key)
    print(json.dumps(result, indent=2))

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"Saved raw results to {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
