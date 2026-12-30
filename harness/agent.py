"""
harness/agent.py
----------------
Inner agent loop: sends messages + tools to Model Switcher (or any
OpenAI-compatible /v1/chat/completions endpoint), streams responses,
executes tool calls behind guardrails, trims outputs, compacts context,
and surfaces mid-task model failover metadata.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from harness.config import HarnessConfig
from harness.context import compact_messages, estimate_tokens, trim_tool_output
from harness.guardrails import ApprovalGate, Budget
from harness.tools import ToolRegistry


class StreamInterruptedError(RuntimeError):
    """Raised when an SSE stream breaks mid-response so the caller can discard and retry."""


@dataclass
class TurnStats:
    """Telemetry collected over a single `run_agent` invocation."""

    steps: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    provider: str = ""
    model: str = ""
    fallback_occurred: bool = False
    failover_events: list[str] = field(default_factory=list)
    compacted: bool = False
    stopped_reason: str = "completed"


@dataclass
class AgentCallbacks:
    """Optional hooks for streaming UI / indented phase logging."""

    on_text_delta: Callable[[str], None] = lambda chunk: None
    on_tool_call: Callable[[str, dict[str, Any]], None] = lambda name, args: None
    on_tool_result: Callable[[str, str], None] = lambda name, res: None
    on_failover: Callable[[str, str, str], None] = lambda provider, model, attempts: None
    on_info: Callable[[str], None] = lambda msg: None


@dataclass
class _ModelReply:
    content: str
    tool_calls: list[dict[str, Any]]
    finish_reason: str | None
    total_tokens: int
    provider: str
    model: str
    fallback_occurred: bool
    attempts: str


def _parse_headers(headers: httpx.Headers) -> tuple[str, str, bool, str]:
    provider = headers.get("x-router-provider", "")
    model = headers.get("x-router-model", "")
    fallback = headers.get("x-router-fallback-occurred", "").lower() in ("true", "1", "yes")
    attempts = headers.get("x-router-attempts", "")
    return provider, model, fallback, attempts


def _call_model(
    client: httpx.Client,
    config: HarnessConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    callbacks: AgentCallbacks,
) -> _ModelReply:
    """Call /chat/completions (streaming or non-streaming) and normalize the reply."""
    url = f"{config.base_url.rstrip('/')}/chat/completions"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "stream": config.stream,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if config.temperature is not None:
        payload["temperature"] = config.temperature
    if config.max_tokens is not None:
        payload["max_tokens"] = config.max_tokens

    if config.stream:
        return _call_streaming(client, url, headers, payload, callbacks)
    return _call_non_streaming(client, url, headers, payload, callbacks)


def _call_non_streaming(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    callbacks: AgentCallbacks,
) -> _ModelReply:
    resp = client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise RuntimeError(f"Router HTTP {resp.status_code}: {resp.text[:400]}")

    data = resp.json()
    hdr_provider, hdr_model, hdr_fallback, hdr_attempts = _parse_headers(resp.headers)

    # Support both OpenAI `choices[0].message` and Model Switcher legacy `RouterResponse`.
    if "choices" in data and data["choices"]:
        choice = data["choices"][0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        tool_calls = msg.get("tool_calls") or []
        finish_reason = choice.get("finish_reason")
        usage = data.get("usage") or {}
        total_tokens = int(usage.get("total_tokens") or 0)
        model = hdr_model or data.get("model") or ""
        provider = hdr_provider or data.get("provider") or ""
        fallback = hdr_fallback or bool(data.get("fallback_occurred", False))
    else:
        content = data.get("content") or data.get("generated_text") or ""
        tool_calls = []
        finish_reason = data.get("finish_reason") or "stop"
        usage = data.get("usage") or {}
        total_tokens = int(usage.get("total_tokens") or 0)
        model = hdr_model or data.get("model_id") or data.get("model") or ""
        provider = hdr_provider or data.get("provider") or ""
        fallback = hdr_fallback or bool(data.get("fallback_occurred", False))

    if content:
        callbacks.on_text_delta(content)

    return _ModelReply(
        content=content,
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        total_tokens=total_tokens,
        provider=provider,
        model=model,
        fallback_occurred=fallback,
        attempts=hdr_attempts,
    )


def _call_streaming(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    callbacks: AgentCallbacks,
) -> _ModelReply:
    content_parts: list[str] = []
    tool_acc: dict[int, dict[str, Any]] = {}
    finish_reason: str | None = None
    total_tokens = 0
    model = ""

    with client.stream("POST", url, headers=headers, json=payload) as resp:
        if resp.status_code >= 400:
            body = resp.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Router HTTP {resp.status_code}: {body[:400]}")

        hdr_provider, hdr_model, hdr_fallback, hdr_attempts = _parse_headers(resp.headers)
        model = hdr_model

        content_type = resp.headers.get("content-type", "")
        if "text/event-stream" not in content_type and "application/json" in content_type:
            # Server replied with plain JSON despite stream=True; parse gracefully.
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            content = msg.get("content") or data.get("content") or ""
            if content:
                callbacks.on_text_delta(content)
            usage = data.get("usage") or {}
            return _ModelReply(
                content=content,
                tool_calls=msg.get("tool_calls") or [],
                finish_reason=choice.get("finish_reason") or data.get("finish_reason"),
                total_tokens=int(usage.get("total_tokens") or 0),
                provider=hdr_provider or data.get("provider") or "",
                model=hdr_model or data.get("model") or data.get("model_id") or "",
                fallback_occurred=hdr_fallback or bool(data.get("fallback_occurred", False)),
                attempts=hdr_attempts,
            )

        for raw_line in resp.iter_lines():
            line = raw_line.strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[len("data:") :].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            if chunk.get("error"):
                err_msg = (
                    chunk["error"].get("message", str(chunk["error"]))
                    if isinstance(chunk["error"], dict)
                    else str(chunk["error"])
                )
                raise StreamInterruptedError(f"Stream error: {err_msg}")

            if not model and chunk.get("model"):
                model = chunk["model"]

            usage = chunk.get("usage")
            if isinstance(usage, dict) and usage.get("total_tokens"):
                total_tokens = int(usage["total_tokens"])

            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]

            delta = choice.get("delta") or {}
            text_delta = delta.get("content")
            if text_delta:
                content_parts.append(text_delta)
                callbacks.on_text_delta(text_delta)

            for tc_delta in delta.get("tool_calls") or []:
                idx = int(tc_delta.get("index", 0))
                entry = tool_acc.setdefault(
                    idx,
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                if tc_delta.get("id"):
                    entry["id"] = tc_delta["id"]
                fn = tc_delta.get("function") or {}
                if fn.get("name"):
                    entry["function"]["name"] += fn["name"]
                if fn.get("arguments"):
                    entry["function"]["arguments"] += fn["arguments"]

    ordered_tools = [tool_acc[i] for i in sorted(tool_acc.keys())]
    return _ModelReply(
        content="".join(content_parts),
        tool_calls=ordered_tools,
        finish_reason=finish_reason,
        total_tokens=total_tokens,
        provider=hdr_provider,
        model=model,
        fallback_occurred=hdr_fallback,
        attempts=hdr_attempts,
    )


def run_agent(
    messages: list[dict[str, Any]],
    *,
    config: HarnessConfig,
    registry: ToolRegistry,
    gate: ApprovalGate,
    callbacks: AgentCallbacks | None = None,
    client: httpx.Client | None = None,
    budget: Budget | None = None,
) -> tuple[str, TurnStats]:
    """
    Run the inner tool-use loop until the model stops calling tools or a
    guardrail budget is reached.

    Mutates `messages` in-place (the harness owns conversation memory).
    Returns (final_assistant_text, TurnStats).
    """
    cb = callbacks or AgentCallbacks()
    active_budget = budget or Budget(
        max_steps=config.max_steps_per_turn,
        max_tokens=config.max_tokens_per_turn,
    )
    stats = TurnStats()
    start = time.monotonic()

    owns_client = client is None
    http_client = client or httpx.Client(timeout=config.request_timeout_seconds)
    tool_schemas = registry.openai_schemas()
    final_text = ""

    try:
        while True:
            exceeded = active_budget.check_exceeded()
            if exceeded:
                stats.stopped_reason = exceeded
                cb.on_info(f"[guardrail] {exceeded}")
                break

            # Compact before hitting context threshold.
            est = estimate_tokens(messages)
            if est >= config.compact_at_tokens:
                compacted_msgs, did_compact = compact_messages(
                    messages, keep_recent=config.keep_recent_messages
                )
                if did_compact:
                    messages[:] = compacted_msgs
                    stats.compacted = True
                    cb.on_info(
                        f"[context] Compacted history (~{est:,} -> ~{estimate_tokens(messages):,} est. tokens)."
                    )

            reply: _ModelReply | None = None
            max_retries = max(0, getattr(config, "max_stream_retries", 2))
            for retry_attempt in range(max_retries + 1):
                try:
                    reply = _call_model(http_client, config, messages, tool_schemas, cb)
                    break
                except (StreamInterruptedError, httpx.StreamError, httpx.RemoteProtocolError) as exc:
                    if retry_attempt >= max_retries:
                        raise
                    cb.on_info(
                        f"[stream] Interrupted mid-reply ({exc}); discarding partial output "
                        f"and retrying step ({retry_attempt + 1}/{max_retries})..."
                    )
            assert reply is not None
            step_tokens = reply.total_tokens or estimate_tokens(messages)
            active_budget.record_step(step_tokens)

            stats.steps = active_budget.steps_used
            stats.total_tokens = active_budget.tokens_used
            if reply.provider:
                stats.provider = reply.provider
            if reply.model:
                stats.model = reply.model
            if reply.fallback_occurred:
                stats.fallback_occurred = True
                label = f"{reply.provider}/{reply.model}" if reply.provider else reply.model
                stats.failover_events.append(label)
                cb.on_failover(reply.provider, reply.model, reply.attempts)

            # Always append the full assistant message (text + tool_calls).
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": reply.content or "",
            }
            if reply.tool_calls:
                assistant_msg["tool_calls"] = reply.tool_calls
            messages.append(assistant_msg)

            if reply.content:
                final_text = reply.content

            if not reply.tool_calls:
                stats.stopped_reason = reply.finish_reason or "stop"
                break

            # Execute each requested tool call and append tool results.
            for tc in reply.tool_calls:
                tc_id = tc.get("id") or f"call_{active_budget.steps_used}"
                fn = tc.get("function") or {}
                tool_name = fn.get("name", "")
                raw_args = fn.get("arguments", "{}")

                try:
                    parsed_args = (
                        json.loads(raw_args)
                        if isinstance(raw_args, str) and raw_args.strip()
                        else (raw_args if isinstance(raw_args, dict) else {})
                    )
                except json.JSONDecodeError:
                    parsed_args = {}

                cb.on_tool_call(tool_name, parsed_args if isinstance(parsed_args, dict) else {})

                tool_obj = registry.get(tool_name)
                denial = gate.check(
                    tool_name,
                    tool_obj.needs_approval if tool_obj else False,
                    parsed_args if isinstance(parsed_args, dict) else {},
                )

                if denial is not None:
                    result_text = denial
                else:
                    result_text = registry.execute(tool_name, raw_args)

                trimmed = trim_tool_output(result_text, max_chars=config.max_tool_output_chars)
                cb.on_tool_result(tool_name, trimmed)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": tool_name,
                        "content": trimmed,
                    }
                )
    finally:
        stats.latency_ms = (time.monotonic() - start) * 1000
        if owns_client:
            http_client.close()

    return final_text, stats
