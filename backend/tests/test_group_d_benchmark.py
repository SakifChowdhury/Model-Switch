"""
tests/test_group_d_benchmark.py
-------------------------------
TDD tests for Group D (Items 13–16):
  13. --save-score persists score via admin API (PATCH /api/v1/models/{id}).
  14. Tests each model in strict mode, checks X-Router-Model matches target,
      and refuses --save-score with --model auto.
  15. 429 / network error is recorded as "not_measured" (not failed), and
      incomplete runs never save a score.
  16. Saves raw results in benchmarks/ with model, date, settings; shows
      expected request count and asks confirmation before running.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.scripts import benchmark_tools as bench  # noqa: E402


def test_refuses_save_score_with_auto_model(capsys):
    rc = bench.main(["--model", "auto", "--save-score", "--yes"])
    assert rc != 0
    captured = capsys.readouterr()
    assert "auto" in (captured.err + captured.out).lower()


def test_benchmark_strict_header_check_and_save_score(tmp_path: Path):
    patched_scores: list[tuple[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/api/v1/models"):
            return httpx.Response(200, json=[{"id": "db-m1", "model_id": "target-m1"}])
        if request.method == "PATCH" and request.url.path.endswith("/api/v1/models/db-m1"):
            assert request.headers.get("authorization") == "Bearer admin-tok"
            body = json.loads(request.content.decode("utf-8"))
            patched_scores.append((request.url.path, body["tool_call_score"]))
            return httpx.Response(200, json={"id": "db-m1"})

        body = json.loads(request.content.decode("utf-8"))
        # Verify strict mode is enforced
        assert body.get("strict") is True
        assert request.headers.get("x-router-strict") == "true"

        user_text = body["messages"][-1]["content"]
        if "README.md" in user_text:
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "README.md"}'}}]}
        elif "DEBUG = True" in user_text:
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "edit_file", "arguments": '{"path": "app.py", "old_text": "DEBUG = True", "new_text": "DEBUG = False"}'}}]}
        elif body["messages"][-1]["role"] == "tool":
            msg = {"role": "assistant", "content": "The version is 2.4.1."}
        else:
            msg = {"role": "assistant", "content": "4"}

        return httpx.Response(
            200,
            json={"model": "target-m1", "choices": [{"message": msg, "finish_reason": "stop"}]},
            headers={"X-Router-Model": "target-m1"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res = bench.run_benchmark(
            base_url="http://router/v1",
            model="target-m1",
            api_key="rk",
            client=client,
        )
        assert res["complete"] is True
        assert res["tool_call_score"] == 1.0
        assert res["settings"]["strict"] is True
        assert res["settings"]["expected_requests"] == 4

        saved = bench.save_score_to_router(
            base_url="http://router/v1",
            model="target-m1",
            score=res["tool_call_score"],
            admin_key="admin-tok",
            client=client,
        )
        assert saved is True
        assert patched_scores == [("/api/v1/models/db-m1", 1.0)]


def test_rate_limit_marked_not_measured_and_incomplete_run_refuses_save():
    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 2:
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        return httpx.Response(
            200,
            json={"model": "target-m1", "choices": [{"message": {"role": "assistant", "content": "4"}}]},
            headers={"X-Router-Model": "target-m1"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res = bench.run_benchmark(
            base_url="http://router/v1",
            model="target-m1",
            client=client,
        )
        assert res["complete"] is False
        assert res["tool_call_score"] is None
        assert res["cases"][1]["status"] == "not_measured"
        assert res["not_measured"] == 1


def test_confirmation_prompt_aborts_when_user_says_no(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    rc = bench.main(["--model", "target-m1"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "4 request" in out.lower()
    assert "cancelled" in out.lower() or "aborted" in out.lower()
