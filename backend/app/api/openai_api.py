"""
api/openai_api.py
-----------------
OpenAI-compatible API surface (`/v1/models` and `/v1/chat/completions`)
for coding harnesses (including our Mini-Harness) and the official OpenAI SDK.

Supports:
  - `model: "auto"` (capability + tool-score + health routing) or explicit model ID
  - `tools`, `tool_choice`, assistant `tool_calls`, `role: "tool"`, list content
  - `stream: true` (SSE `chat.completion.chunk` + `data: [DONE]`), with fallback
    strictly before the first chunk is emitted to the client
  - Transparency headers: X-Router-Provider, X-Router-Model,
    X-Router-Fallback-Occurred, X-Router-Attempts
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import (
    AllModelsFailedError,
    ConfigurationError,
    NoEligibleModelError,
    ProviderError,
    ProviderRateLimitError,
)
from app.core.security import require_router_auth
from app.database import db_session, get_session
from app.models.db import (
    AttemptStatus,
    Model,
    Provider,
    ProviderStatus,
    RequestStatus,
    RoutingRequest,
)
from app.providers.base import (
    BaseProviderAdapter,
    CompletionRequest,
    NormalizedMessage,
    StreamChunk,
)
from app.router.engine import ModelRouter
from app.router.selector import select_model

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["openai-compatible"], dependencies=[Depends(require_router_auth)])


class OpenAIMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    content: str | list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class OpenAIChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = "auto"
    messages: list[OpenAIMessage] = Field(..., min_length=1)
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    stream: bool = False
    strict: bool = False
    temperature: float | None = Field(None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(None, ge=1)
    max_completion_tokens: int | None = Field(None, ge=1)


def _normalize_messages(msgs: list[OpenAIMessage]) -> list[NormalizedMessage]:
    return [
        NormalizedMessage(
            role=m.role,
            content=m.content,
            tool_calls=m.tool_calls,
            tool_call_id=m.tool_call_id,
            name=m.name,
        )
        for m in msgs
    ]


@router.get("/models", summary="List available models in OpenAI format")
async def list_openai_models(session: AsyncSession = Depends(db_session)) -> dict[str, Any]:
    stmt = (
        select(Model)
        .join(Model.provider)
        .options(selectinload(Model.provider))
        .where(
            Model.is_enabled.is_(True),
            Model.is_available.is_(True),
            Provider.status == ProviderStatus.ACTIVE,
        )
        .order_by(Model.priority, Model.display_name)
    )
    rows = (await session.execute(stmt)).scalars().all()
    now_ts = int(time.time())
    data: list[dict[str, Any]] = [
        {
            "id": "auto",
            "object": "model",
            "created": now_ts,
            "owned_by": "model-switcher",
        }
    ]
    for m in rows:
        data.append(
            {
                "id": m.model_id,
                "object": "model",
                "created": int(m.created_at.timestamp()) if m.created_at else now_ts,
                "owned_by": m.provider.name if m.provider else "unknown",
            }
        )
    return {"object": "list", "data": data}


@router.post("/chat/completions", summary="OpenAI-compatible chat completions with tools, streaming & failover")
async def openai_chat_completions(
    payload: OpenAIChatCompletionRequest,
    request: Request,
    session: AsyncSession = Depends(db_session),
) -> Response:
    engine = ModelRouter(session=session)
    candidates = await engine._load_candidates()

    preferred_model = None if payload.model in ("auto", "", None) else payload.model
    is_strict = bool(
        payload.strict
        or request.headers.get("x-router-strict", "").strip().lower() in ("1", "true", "yes")
    )
    has_tools = bool(payload.tools)
    ranked = select_model(
        candidates,
        capability=None if preferred_model else "chat",
        preferred_model_id=preferred_model,
        prefer_tools=has_tools,
        require_tools=has_tools,
        strict_model=is_strict and preferred_model is not None,
    )
    if not ranked:
        raise NoEligibleModelError(capability=preferred_model or ("tools" if has_tools else "chat"))

    max_attempts = min(len(ranked), engine._settings.max_fallback_attempts)
    norm_messages = _normalize_messages(payload.messages)
    resolved_max_tokens = payload.max_tokens or payload.max_completion_tokens
    request_id = str(uuid.uuid4())
    completion_id = f"chatcmpl-{request_id.replace('-', '')[:24]}"
    created_ts = int(time.time())

    routing_record = RoutingRequest(
        id=request_id,
        requested_capability="tools" if has_tools else (preferred_model or "chat"),
        status=RequestStatus.FAILED,
    )
    session.add(routing_record)
    await session.flush()

    if not payload.stream:
        return await _handle_non_streaming(
            engine=engine,
            session=session,
            routing_record=routing_record,
            ranked=ranked[:max_attempts],
            norm_messages=norm_messages,
            payload=payload,
            max_tokens=resolved_max_tokens,
            completion_id=completion_id,
            created_ts=created_ts,
        )

    return await _handle_streaming(
        engine=engine,
        session=session,
        routing_record=routing_record,
        ranked=ranked[:max_attempts],
        norm_messages=norm_messages,
        payload=payload,
        max_tokens=resolved_max_tokens,
        completion_id=completion_id,
        created_ts=created_ts,
    )


async def _handle_non_streaming(
    *,
    engine: ModelRouter,
    session: AsyncSession,
    routing_record: RoutingRequest,
    ranked: list[Any],
    norm_messages: list[NormalizedMessage],
    payload: OpenAIChatCompletionRequest,
    max_tokens: int | None,
    completion_id: str,
    created_ts: int,
) -> JSONResponse:
    start = time.monotonic()
    winning_resp = None
    winning_cand = None
    attempts_made = 0
    exhausted_providers: set[str] = set()

    for candidate in ranked:
        if candidate.provider_name in exhausted_providers:
            continue
        attempts_made += 1
        attempt_number = attempts_made
        attempt_start = time.monotonic()
        adapter: BaseProviderAdapter | None = None
        comp_req = CompletionRequest(
            messages=norm_messages,
            model_id=candidate.model_id,
            temperature=payload.temperature,
            max_tokens=max_tokens,
            tools=payload.tools,
            tool_choice=payload.tool_choice,
            stream=False,
        )
        try:
            adapter = await engine._get_adapter(candidate)
            resp = await adapter.complete(comp_req)
            latency_ms = (time.monotonic() - attempt_start) * 1000

            await engine._record_attempt(
                routing_request_id=routing_record.id,
                model_db_id=candidate.id,
                attempt_number=attempt_number,
                status=AttemptStatus.SUCCESS,
                latency_ms=latency_ms,
                prompt_tokens=resp.usage.prompt_tokens,
                completion_tokens=resp.usage.completion_tokens,
                total_tokens=resp.usage.total_tokens,
            )
            await engine._update_model_stats_success(
                model_db_id=candidate.id,
                latency_ms=latency_ms,
                total_tokens=resp.usage.total_tokens or 0,
            )
            winning_resp = resp
            winning_cand = candidate
            break
        except (ProviderError, ConfigurationError) as exc:
            latency_ms = (time.monotonic() - attempt_start) * 1000
            await engine._record_attempt(
                routing_request_id=routing_record.id,
                model_db_id=candidate.id,
                attempt_number=attempt_number,
                status=AttemptStatus.FAILED,
                latency_ms=latency_ms,
                error_code=exc.code,
                error_message=exc.message,
            )
            rl_scope = exc.scope if isinstance(exc, ProviderRateLimitError) else "model"
            if isinstance(exc, ProviderRateLimitError) and rl_scope == "account":
                exhausted_providers.add(candidate.provider_name)
            await engine._update_model_stats_failure(
                model_db_id=candidate.id,
                retryable=getattr(exc, "retryable", False),
                rate_limit_seconds=(
                    exc.retry_after_seconds if isinstance(exc, ProviderRateLimitError) else None
                ),
                is_rate_limit=isinstance(exc, ProviderRateLimitError),
                rate_limit_scope=rl_scope,
            )
        finally:
            if adapter is not None:
                try:
                    await adapter.close()
                except Exception:
                    pass

    if winning_resp is None or winning_cand is None:
        routing_record.status = RequestStatus.FAILED
        await session.flush()
        await session.commit()
        raise AllModelsFailedError(
            attempted=[f"{c.provider_name}/{c.model_id}" for c in ranked]
        )

    fallback_occurred = attempts_made > 1
    routing_record.status = RequestStatus.FALLBACK if fallback_occurred else RequestStatus.SUCCESS
    routing_record.winning_model_id = winning_cand.id
    routing_record.total_latency_ms = (time.monotonic() - start) * 1000
    routing_record.prompt_tokens = winning_resp.usage.prompt_tokens
    routing_record.completion_tokens = winning_resp.usage.completion_tokens
    routing_record.total_tokens = winning_resp.usage.total_tokens
    await session.flush()

    message_body: dict[str, Any] = {
        "role": "assistant",
        "content": winning_resp.content if winning_resp.content else (None if winning_resp.tool_calls else ""),
    }
    if winning_resp.tool_calls:
        message_body["tool_calls"] = winning_resp.tool_calls

    body = {
        "id": completion_id,
        "object": "chat.completion",
        "created": created_ts,
        "model": winning_cand.model_id,
        "choices": [
            {
                "index": 0,
                "message": message_body,
                "finish_reason": winning_resp.finish_reason
                or ("tool_calls" if winning_resp.tool_calls else "stop"),
            }
        ],
        "usage": {
            "prompt_tokens": winning_resp.usage.prompt_tokens or 0,
            "completion_tokens": winning_resp.usage.completion_tokens or 0,
            "total_tokens": winning_resp.usage.total_tokens or 0,
        },
    }
    headers = {
        "X-Router-Provider": winning_cand.provider_name,
        "X-Router-Model": winning_cand.model_id,
        "X-Router-Fallback-Occurred": "true" if fallback_occurred else "false",
        "X-Router-Attempts": str(attempts_made),
    }
    return JSONResponse(content=body, headers=headers)


async def _handle_streaming(
    *,
    engine: ModelRouter,
    session: AsyncSession,
    routing_record: RoutingRequest,
    ranked: list[Any],
    norm_messages: list[NormalizedMessage],
    payload: OpenAIChatCompletionRequest,
    max_tokens: int | None,
    completion_id: str,
    created_ts: int,
) -> StreamingResponse:
    """
    Start streaming from the first candidate that successfully yields a first
    chunk. Fallback occurs ONLY before any chunk is emitted to the client.
    """
    start = time.monotonic()
    active_adapter: BaseProviderAdapter | None = None
    active_iter: AsyncIterator[StreamChunk] | None = None
    first_chunk: StreamChunk | None = None
    winning_cand = None
    attempts_made = 0
    exhausted_providers: set[str] = set()

    for candidate in ranked:
        if candidate.provider_name in exhausted_providers:
            continue
        attempts_made += 1
        attempt_number = attempts_made
        attempt_start = time.monotonic()
        adapter: BaseProviderAdapter | None = None
        comp_req = CompletionRequest(
            messages=norm_messages,
            model_id=candidate.model_id,
            temperature=payload.temperature,
            max_tokens=max_tokens,
            tools=payload.tools,
            tool_choice=payload.tool_choice,
            stream=True,
        )
        try:
            adapter = await engine._get_adapter(candidate)
            stream_iter = adapter.stream_complete(comp_req)
            chunk = await stream_iter.__anext__()
            active_adapter = adapter
            active_iter = stream_iter
            first_chunk = chunk
            winning_cand = candidate
            break
        except StopAsyncIteration:
            # Empty stream — treat as immediate stop on this candidate.
            active_adapter = adapter
            active_iter = None
            first_chunk = StreamChunk(finish_reason="stop", model_id=candidate.model_id)
            winning_cand = candidate
            break
        except (ProviderError, ConfigurationError) as exc:
            latency_ms = (time.monotonic() - attempt_start) * 1000
            await engine._record_attempt(
                routing_request_id=routing_record.id,
                model_db_id=candidate.id,
                attempt_number=attempt_number,
                status=AttemptStatus.FAILED,
                latency_ms=latency_ms,
                error_code=exc.code,
                error_message=exc.message,
            )
            rl_scope = exc.scope if isinstance(exc, ProviderRateLimitError) else "model"
            if isinstance(exc, ProviderRateLimitError) and rl_scope == "account":
                exhausted_providers.add(candidate.provider_name)
            await engine._update_model_stats_failure(
                model_db_id=candidate.id,
                retryable=getattr(exc, "retryable", False),
                rate_limit_seconds=(
                    exc.retry_after_seconds if isinstance(exc, ProviderRateLimitError) else None
                ),
                is_rate_limit=isinstance(exc, ProviderRateLimitError),
                rate_limit_scope=rl_scope,
            )
            if adapter is not None:
                try:
                    await adapter.close()
                except Exception:
                    pass

    if winning_cand is None or first_chunk is None:
        routing_record.status = RequestStatus.FAILED
        await session.flush()
        await session.commit()
        raise AllModelsFailedError(
            attempted=[f"{c.provider_name}/{c.model_id}" for c in ranked]
        )

    # Commit the routing record and any pre-first-chunk failed attempts before
    # handing off to StreamingResponse (whose generator runs after db_session closes).
    await session.commit()
    routing_request_id = routing_record.id
    winning_model_db_id = winning_cand.id
    winning_model_id = winning_cand.model_id
    fallback_occurred = attempts_made > 1
    headers = {
        "X-Router-Provider": winning_cand.provider_name,
        "X-Router-Model": winning_cand.model_id,
        "X-Router-Fallback-Occurred": "true" if fallback_occurred else "false",
        "X-Router-Attempts": str(attempts_made),
        "Cache-Control": "no-cache",
    }

    def _format_sse(chunk: StreamChunk, include_role: bool = False) -> str:
        delta: dict[str, Any] = {}
        if include_role:
            delta["role"] = "assistant"
        if chunk.content:
            delta["content"] = chunk.content
        if chunk.tool_calls:
            # Ensure OpenAI streaming tool_calls deltas include `index`.
            normalized_tcs = []
            for idx, tc in enumerate(chunk.tool_calls):
                tc_copy = dict(tc)
                tc_copy.setdefault("index", idx)
                normalized_tcs.append(tc_copy)
            delta["tool_calls"] = normalized_tcs

        obj: dict[str, Any] = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created_ts,
            "model": chunk.model_id or winning_cand.model_id,
            "choices": [
                {
                    "index": 0,
                    "delta": delta,
                    "finish_reason": chunk.finish_reason,
                }
            ],
        }
        if chunk.usage is not None:
            obj["usage"] = {
                "prompt_tokens": chunk.usage.prompt_tokens or 0,
                "completion_tokens": chunk.usage.completion_tokens or 0,
                "total_tokens": chunk.usage.total_tokens or 0,
            }
        return f"data: {json.dumps(obj)}\n\n"

    async def event_stream() -> AsyncIterator[str]:
        nonlocal first_chunk
        final_usage = None
        try:
            if first_chunk.usage:
                final_usage = first_chunk.usage
            yield _format_sse(first_chunk, include_role=True)

            if active_iter is not None:
                async for next_chunk in active_iter:
                    if next_chunk.usage:
                        final_usage = next_chunk.usage
                    yield _format_sse(next_chunk, include_role=False)

            yield "data: [DONE]\n\n"

            total_ms = (time.monotonic() - start) * 1000
            async with get_session() as stream_session:
                stream_engine = ModelRouter(session=stream_session)
                await stream_engine._record_attempt(
                    routing_request_id=routing_request_id,
                    model_db_id=winning_model_db_id,
                    attempt_number=attempts_made,
                    status=AttemptStatus.SUCCESS,
                    latency_ms=total_ms,
                    prompt_tokens=final_usage.prompt_tokens if final_usage else None,
                    completion_tokens=final_usage.completion_tokens if final_usage else None,
                    total_tokens=final_usage.total_tokens if final_usage else None,
                )
                await stream_engine._update_model_stats_success(
                    model_db_id=winning_model_db_id,
                    latency_ms=total_ms,
                    total_tokens=(final_usage.total_tokens or 0) if final_usage else 0,
                )
                rec = (
                    await stream_session.execute(
                        select(RoutingRequest).where(RoutingRequest.id == routing_request_id)
                    )
                ).scalar_one_or_none()
                if rec is not None:
                    rec.status = (
                        RequestStatus.FALLBACK if fallback_occurred else RequestStatus.SUCCESS
                    )
                    rec.winning_model_id = winning_model_db_id
                    rec.total_latency_ms = total_ms
                    if final_usage:
                        rec.prompt_tokens = final_usage.prompt_tokens
                        rec.completion_tokens = final_usage.completion_tokens
                        rec.total_tokens = final_usage.total_tokens
        except Exception as exc:
            # Record failed attempt, update model health, mark request failed, and
            # never splice another model mid-stream.
            total_ms = (time.monotonic() - start) * 1000
            try:
                async with get_session() as err_session:
                    err_engine = ModelRouter(session=err_session)
                    await err_engine._record_attempt(
                        routing_request_id=routing_request_id,
                        model_db_id=winning_model_db_id,
                        attempt_number=attempts_made,
                        status=AttemptStatus.FAILED,
                        latency_ms=total_ms,
                        error_code=getattr(exc, "code", "stream_interrupted"),
                        error_message=str(exc),
                    )
                    await err_engine._update_model_stats_failure(
                        model_db_id=winning_model_db_id,
                        retryable=getattr(exc, "retryable", True),
                    )
                    rec = (
                        await err_session.execute(
                            select(RoutingRequest).where(RoutingRequest.id == routing_request_id)
                        )
                    ).scalar_one_or_none()
                    if rec is not None:
                        rec.status = RequestStatus.FAILED
                        rec.total_latency_ms = total_ms
            except Exception as db_exc:
                logger.warning("Failed to record mid-stream failure telemetry: %s", db_exc)

            err_payload = {"error": {"code": "stream_interrupted", "message": str(exc)}}
            yield f"data: {json.dumps(err_payload)}\n\n"
            yield "data: [DONE]\n\n"
        finally:
            if active_adapter is not None:
                try:
                    await active_adapter.close()
                except Exception:
                    pass

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)
