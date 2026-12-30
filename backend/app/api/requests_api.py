"""
api/requests_api.py
-------------------
Endpoints for inspecting routing request history and telemetry.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import require_router_auth
from app.database import db_session
from app.models.db import RoutingRequest
from app.schemas.models import RoutingRequestRead

router = APIRouter(prefix="/requests", tags=["requests"], dependencies=[Depends(require_router_auth)])


@router.get("", response_model=list[RoutingRequestRead], summary="List recent routing requests")
@router.get("/", response_model=list[RoutingRequestRead], include_in_schema=False)
async def list_requests(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(db_session),
) -> list[RoutingRequestRead]:
    stmt = (
        select(RoutingRequest)
        .options(selectinload(RoutingRequest.attempts))
        .order_by(RoutingRequest.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    records = result.scalars().all()
    return [RoutingRequestRead.model_validate(r) for r in records]


@router.get("/{request_id}", response_model=RoutingRequestRead, summary="Get details for a specific routing request")
async def get_request(
    request_id: str,
    session: AsyncSession = Depends(db_session),
) -> RoutingRequestRead:
    stmt = (
        select(RoutingRequest)
        .where(RoutingRequest.id == request_id)
        .options(selectinload(RoutingRequest.attempts))
    )
    result = await session.execute(stmt)
    record = result.scalar_one_or_none()
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Request '{request_id}' not found.",
        )
    return RoutingRequestRead.model_validate(record)
