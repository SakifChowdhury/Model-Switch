"""
router/engine.py
----------------
ModelRouter — the orchestrator that ties selection, provider calls,
fallback, and statistics recording together.

This is the single component that:
  1. Loads live candidate data from the database.
  2. Calls the selector to rank them.
  3. Iterates the ranked list, calling the provider adapter for each.
  4. Records every attempt (success or failure) in the database.
  5. Updates aggregate model statistics and circuit-breaker state.
  6. Returns a RouterResponse (or raises AllModelsFailedError).

The router is stateless between requests; all state lives in the database.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.core.exceptions import (
    AllModelsFailedError,
    ConfigurationError,
    NoEligibleModelError,
    ProviderError,
    ProviderRateLimitError,
)
from app.models.db import (
    AttemptStatus,
    Model,
    ModelHealthStatus,
    Provider,
    ProviderStatus,
    RequestAttempt,
    RequestStatus,
    RoutingRequest,
)
from app.providers.base import (
    AdapterRegistry,
    BaseProviderAdapter,
    CompletionRequest,
    NormalizedMessage,
)
from app.router.selector import (
    ModelCandidate,
    extract_required_capabilities,
    select_model,
)
from app.schemas.models import (
    FallbackStep,
    RouterRequest,
    RouterResponse,
    TokenUsage,
)

logger = logging.getLogger(__name__)

# Maximum entries kept in the rolling latency history list.
_LATENCY_HISTORY_WINDOW = 50


class ModelRouter:
    """
    Orchestrates model selection, provider calls, fallback, and telemetry.

    Intended to be used as a FastAPI dependency (one instance per request,
    receiving an injected AsyncSession).

    Usage::

        router = ModelRouter(session=session)
        response = await router.route(request)
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._settings = get_settings()

    # ── Public API ────────────────────────────────────────────────────────

    async def route(self, request: RouterRequest) -> RouterResponse:
        """
        Process a RouterRequest and return a RouterResponse.

        The complete fallback chain is embedded in the response metadata.
        Raises AllModelsFailedError if every candidate fails.
        Raises NoEligibleModelError if no candidate matches the criteria.
        """
        start = time.monotonic()
        request_id = str(uuid.uuid4())

        # 1. Load candidates from database.
        candidates = await self._load_candidates()

        # 2. Rank eligible models.
        ranked = select_model(
            candidates,
            capability=request.capability,
            required_capabilities=request.required_capabilities,
            requirements=request.requirements,
            preferred_provider=request.preferred_provider,
            preferred_model_id=request.preferred_model_id,
        )
        if not ranked:
            caps = extract_required_capabilities(
                capability=request.capability,
                required_capabilities=request.required_capabilities,
                requirements=request.requirements,
            )
            cap_summary = ", ".join(caps) if caps else (request.preferred_model_id or None)
            raise NoEligibleModelError(capability=cap_summary)

        # 3. Create the RoutingRequest audit row.
        caps = extract_required_capabilities(
            capability=request.capability,
            required_capabilities=request.required_capabilities,
            requirements=request.requirements,
        )
        req_cap_label = ", ".join(caps) if caps else (request.preferred_model_id or "chat")
        routing_record = RoutingRequest(
            id=request_id,
            requested_capability=req_cap_label,
            status=RequestStatus.FAILED,  # Optimistically set; updated on success.
        )
        self._session.add(routing_record)
        await self._session.flush()

        # 4. Iterate candidates with fallback.
        fallback_chain: list[FallbackStep] = []
        max_attempts = min(len(ranked), self._settings.max_fallback_attempts)
        winning_response = None
        winning_candidate = None

        for attempt_number, candidate in enumerate(ranked[:max_attempts], start=1):
            comp_request = _build_completion_request(request, candidate.model_id)

            logger.info(
                "[%s] Attempt %d/%d — %s/%s",
                request_id,
                attempt_number,
                max_attempts,
                candidate.provider_name,
                candidate.model_id,
            )

            attempt_start = time.monotonic()
            error_code: str | None = None
            error_message: str | None = None
            attempt_status = AttemptStatus.FAILED
            provider_adapter: BaseProviderAdapter | None = None

            try:
                provider_adapter = await self._get_adapter(candidate)
                response = await provider_adapter.complete(comp_request)
                attempt_latency = (time.monotonic() - attempt_start) * 1000
                attempt_status = AttemptStatus.SUCCESS

                # Record attempt.
                await self._record_attempt(
                    routing_request_id=request_id,
                    model_db_id=candidate.id,
                    attempt_number=attempt_number,
                    status=attempt_status,
                    latency_ms=attempt_latency,
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                )

                # Update model stats (success path).
                await self._update_model_stats_success(
                    model_db_id=candidate.id,
                    latency_ms=attempt_latency,
                    total_tokens=response.usage.total_tokens or 0,
                )

                fallback_chain.append(FallbackStep(
                    attempt_number=attempt_number,
                    provider=candidate.provider_name,
                    model_id=candidate.model_id,
                    status="success",
                    latency_ms=attempt_latency,
                    error_code=None,
                    error_message=None,
                ))

                winning_response = response
                winning_candidate = candidate
                break

            except (ProviderError, ConfigurationError) as exc:
                attempt_latency = (time.monotonic() - attempt_start) * 1000
                error_code = exc.code
                error_message = exc.message
                retryable = getattr(exc, "retryable", False)
                logger.warning(
                    "[%s] Attempt %d failed (%s): %s",
                    request_id,
                    attempt_number,
                    exc.code,
                    exc.message,
                )

                # Record attempt.
                await self._record_attempt(
                    routing_request_id=request_id,
                    model_db_id=candidate.id,
                    attempt_number=attempt_number,
                    status=attempt_status,
                    latency_ms=attempt_latency,
                    error_code=error_code,
                    error_message=error_message,
                )

                # Update model stats (failure path) + maybe open circuit / rate-limit rest.
                retry_after = (
                    exc.retry_after_seconds
                    if isinstance(exc, ProviderRateLimitError)
                    else None
                )
                await self._update_model_stats_failure(
                    model_db_id=candidate.id,
                    retryable=retryable,
                    rate_limit_seconds=retry_after if isinstance(exc, ProviderRateLimitError) else None,
                    is_rate_limit=isinstance(exc, ProviderRateLimitError),
                )

                fallback_chain.append(FallbackStep(
                    attempt_number=attempt_number,
                    provider=candidate.provider_name,
                    model_id=candidate.model_id,
                    status="failed",
                    latency_ms=attempt_latency,
                    error_code=error_code,
                    error_message=error_message,
                ))
            finally:
                if provider_adapter is not None:
                    try:
                        await provider_adapter.close()
                    except Exception:
                        pass

        # 5. Finalise the routing record.
        if winning_response is None:
            routing_record.status = RequestStatus.FAILED
            await self._session.flush()
            # Commit failure telemetry & circuit-breaker updates before raising so
            # the request-scoped session dependency does not roll them back.
            await self._session.commit()
            raise AllModelsFailedError(
                attempted=[f"{c.provider_name}/{c.model_id}" for c in ranked[:max_attempts]]
            )

        fallback_occurred = len(fallback_chain) > 1 or fallback_chain[0].status != "success"
        routing_record.status = (
            RequestStatus.FALLBACK if fallback_occurred else RequestStatus.SUCCESS
        )
        routing_record.winning_model_id = winning_candidate.id  # type: ignore[union-attr]
        routing_record.total_latency_ms = (time.monotonic() - start) * 1000
        routing_record.prompt_tokens = winning_response.usage.prompt_tokens
        routing_record.completion_tokens = winning_response.usage.completion_tokens
        routing_record.total_tokens = winning_response.usage.total_tokens

        await self._session.flush()

        return RouterResponse(
            request_id=request_id,
            provider=winning_candidate.provider_name,  # type: ignore[union-attr]
            model_id=winning_candidate.model_id,       # type: ignore[union-attr]
            model=winning_candidate.model_id,          # type: ignore[union-attr]
            content=winning_response.content,
            generated_text=winning_response.content,
            finish_reason=winning_response.finish_reason,
            usage=TokenUsage(
                prompt_tokens=winning_response.usage.prompt_tokens,
                completion_tokens=winning_response.usage.completion_tokens,
                total_tokens=winning_response.usage.total_tokens,
            ),
            latency_ms=routing_record.total_latency_ms,
            fallback_occurred=fallback_occurred,
            fallback_chain=fallback_chain,
            success=True,
            status="success",
            error=None,
            metadata=request.metadata,
        )

    # ── Private helpers ───────────────────────────────────────────────────

    async def _load_candidates(self) -> list[ModelCandidate]:
        """Load all enabled models belonging to active providers from the database."""
        stmt = (
            select(Model)
            .join(Model.provider)
            .options(selectinload(Model.provider))
            .where(
                Model.is_enabled.is_(True),
                Model.is_available.is_(True),
                Provider.status == ProviderStatus.ACTIVE,
            )
        )
        result = await self._session.execute(stmt)
        rows: list[Model] = list(result.scalars().all())

        return [
            ModelCandidate(
                id=m.id,
                model_id=m.model_id,
                display_name=m.display_name,
                provider_name=m.provider.name,
                capabilities=m.capabilities or [],
                priority=m.priority,
                is_enabled=m.is_enabled,
                health_status=m.health_status,
                circuit_open_until=m.circuit_open_until,
                consecutive_failures=m.consecutive_failures,
                avg_latency_ms=m.avg_latency_ms,
                rate_limited_until=m.rate_limited_until,
                provider_rate_limited_until=getattr(m.provider, "rate_limited_until", None),
                tool_call_score=m.tool_call_score,
            )
            for m in rows
        ]

    async def _get_adapter(self, candidate: ModelCandidate) -> BaseProviderAdapter:
        """Build and return a provider adapter for the given candidate."""
        stmt = select(Provider).where(Provider.name == candidate.provider_name)
        result = await self._session.execute(stmt)
        provider: Provider | None = result.scalar_one_or_none()
        if provider is None:
            from app.core.exceptions import ConfigurationError
            raise ConfigurationError(
                f"Provider '{candidate.provider_name}' not found in database."
            )
        return AdapterRegistry.build(
            adapter_type=provider.adapter_type,
            api_key_env_var=provider.api_key_env_var,
            base_url=provider.base_url,
            extra_config=provider.extra_config,
        )

    async def _record_attempt(
        self,
        *,
        routing_request_id: str,
        model_db_id: str,
        attempt_number: int,
        status: str,
        latency_ms: float | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> None:
        attempt = RequestAttempt(
            routing_request_id=routing_request_id,
            model_id=model_db_id,
            attempt_number=attempt_number,
            status=status,
            latency_ms=latency_ms,
            error_code=error_code,
            error_message=error_message,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )
        self._session.add(attempt)
        await self._session.flush()

    async def _update_model_stats_success(
        self, *, model_db_id: str, latency_ms: float, total_tokens: int
    ) -> None:
        """Increment success counters, update rolling latency average."""
        result = await self._session.execute(select(Model).where(Model.id == model_db_id))
        model: Model | None = result.scalar_one_or_none()
        if model is None:
            return

        model.total_requests += 1
        model.successful_requests += 1
        model.consecutive_failures = 0
        model.health_status = ModelHealthStatus.HEALTHY
        model.circuit_open_until = None
        model.total_tokens_used += total_tokens

        # Rolling average latency.
        history: list[float] = list(model.latency_history or [])
        history.append(latency_ms)
        if len(history) > _LATENCY_HISTORY_WINDOW:
            history = history[-_LATENCY_HISTORY_WINDOW:]
        model.latency_history = history
        model.avg_latency_ms = sum(history) / len(history)

        await self._session.flush()

    async def _update_model_stats_failure(
        self,
        *,
        model_db_id: str,
        retryable: bool,
        rate_limit_seconds: float | None = None,
        is_rate_limit: bool = False,
        rate_limit_scope: str = "model",
    ) -> None:
        """Increment failure counters, apply model/provider rate-limit rest window, and potentially open circuit breaker."""
        result = await self._session.execute(
            select(Model).options(selectinload(Model.provider)).where(Model.id == model_db_id)
        )
        model: Model | None = result.scalar_one_or_none()
        if model is None:
            return

        model.total_requests += 1
        model.failed_requests += 1
        model.consecutive_failures += 1

        if is_rate_limit:
            wait_s = max(1.0, float(rate_limit_seconds or 30.0))
            until = datetime.now(timezone.utc) + timedelta(seconds=wait_s)
            model.rate_limited_until = until
            if rate_limit_scope == "account" and model.provider is not None:
                model.provider.rate_limited_until = until

        settings = get_settings()

        # Trip the circuit breaker if threshold reached.
        if model.consecutive_failures >= settings.failure_threshold:
            model.health_status = ModelHealthStatus.UNHEALTHY
            model.circuit_open_until = datetime.now(timezone.utc) + timedelta(
                seconds=settings.circuit_open_seconds
            )
            logger.warning(
                "Circuit breaker opened for model %s (consecutive_failures=%d). "
                "Will retry after %s.",
                model.model_id,
                model.consecutive_failures,
                model.circuit_open_until.isoformat(),
            )
        elif model.consecutive_failures >= max(1, settings.failure_threshold // 2):
            model.health_status = ModelHealthStatus.DEGRADED

        await self._session.flush()


# ─────────────────────────────────────────────────────────────────────────────
# Utility
# ─────────────────────────────────────────────────────────────────────────────

def _build_completion_request(
    request: RouterRequest, model_id: str
) -> CompletionRequest:
    return CompletionRequest(
        messages=[NormalizedMessage(role=m.role, content=m.content) for m in request.messages],
        model_id=model_id,
        temperature=request.temperature,
        max_tokens=request.max_tokens,
        extra_params=request.extra_params or {},
    )
