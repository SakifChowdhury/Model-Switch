"""
api/health.py
-------------
Health and statistics endpoints used by the dashboard.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import require_router_auth
from app.database import db_session
from app.models.db import (
    Model,
    ModelHealthStatus,
    Provider,
    RequestAttempt,
    RequestStatus,
    RoutingRequest,
)
from app.schemas.models import (
    DashboardStats,
    HealthResponse,
    ModelStatsSummary,
    RecentFailure,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["health"])


@router.get("", response_model=HealthResponse, summary="Overall system health check")
@router.get("/", response_model=HealthResponse, include_in_schema=False)
async def health_check(session: AsyncSession = Depends(db_session)) -> HealthResponse:
    try:
        models_result = await session.execute(select(Model))
        models = models_result.scalars().all()
    except Exception as exc:
        logger.error("DB health check failed: %s", exc)
        return HealthResponse(
            status="degraded",
            database="error",
            models_healthy=0,
            models_degraded=0,
            models_unhealthy=0,
            models_disabled=0,
        )

    healthy = sum(1 for m in models if m.health_status == ModelHealthStatus.HEALTHY and m.is_enabled)
    degraded = sum(1 for m in models if m.health_status == ModelHealthStatus.DEGRADED and m.is_enabled)
    unhealthy = sum(1 for m in models if m.health_status == ModelHealthStatus.UNHEALTHY and m.is_enabled)
    disabled = sum(1 for m in models if not m.is_enabled)

    overall = "healthy" if unhealthy == 0 and degraded == 0 else (
        "degraded" if unhealthy == 0 else "unhealthy"
    )

    return HealthResponse(
        status=overall,
        database="connected",
        models_healthy=healthy,
        models_degraded=degraded,
        models_unhealthy=unhealthy,
        models_disabled=disabled,
    )


@router.get(
    "/stats",
    response_model=DashboardStats,
    summary="Aggregated statistics for the dashboard",
    dependencies=[Depends(require_router_auth)],
)
async def dashboard_stats(
    session: AsyncSession = Depends(db_session),
) -> DashboardStats:
    # ── Request-level totals ──────────────────────────────────────────────
    total_result = await session.execute(select(func.count(RoutingRequest.id)))
    total_requests = total_result.scalar() or 0

    success_result = await session.execute(
        select(func.count(RoutingRequest.id)).where(
            RoutingRequest.status.in_([RequestStatus.SUCCESS, RequestStatus.FALLBACK])
        )
    )
    successful_requests = success_result.scalar() or 0

    failed_result = await session.execute(
        select(func.count(RoutingRequest.id)).where(
            RoutingRequest.status == RequestStatus.FAILED
        )
    )
    failed_requests = failed_result.scalar() or 0

    fallback_result = await session.execute(
        select(func.count(RoutingRequest.id)).where(
            RoutingRequest.status == RequestStatus.FALLBACK
        )
    )
    fallback_count = fallback_result.scalar() or 0

    fallback_rate = fallback_count / total_requests if total_requests > 0 else 0.0

    # ── Per-model summaries ───────────────────────────────────────────────
    models_result = await session.execute(
        select(Model).options(selectinload(Model.provider)).order_by(
            Model.priority, Model.display_name
        )
    )
    models = models_result.scalars().all()

    model_summaries = [
        ModelStatsSummary(
            model_id=m.model_id,
            provider_name=m.provider.name,
            display_name=m.display_name,
            health_status=m.health_status,
            total_requests=m.total_requests,
            successful_requests=m.successful_requests,
            failed_requests=m.failed_requests,
            avg_latency_ms=m.avg_latency_ms,
            total_tokens_used=m.total_tokens_used,
        )
        for m in models
    ]

    # ── Recent failures (last 20) ─────────────────────────────────────────
    failures_result = await session.execute(
        select(RequestAttempt)
        .options(
            selectinload(RequestAttempt.model).selectinload(Model.provider)
        )
        .where(RequestAttempt.status == "failed")
        .order_by(RequestAttempt.created_at.desc())
        .limit(20)
    )
    failure_rows = failures_result.scalars().all()

    recent_failures = []
    for a in failure_rows:
        if a.model is None:
            continue
        recent_failures.append(
            RecentFailure(
                routing_request_id=a.routing_request_id,
                model_display_name=a.model.display_name,
                provider_name=a.model.provider.name if a.model.provider else "unknown",
                error_code=a.error_code,
                error_message=a.error_message,
                occurred_at=a.created_at,
            )
        )

    return DashboardStats(
        total_requests=total_requests,
        successful_requests=successful_requests,
        failed_requests=failed_requests,
        fallback_rate=fallback_rate,
        models=model_summaries,
        recent_failures=recent_failures,
    )
