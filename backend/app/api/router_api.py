"""
api/router_api.py
-----------------
The primary endpoint callers use to send requests through the model router.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import require_router_auth
from app.database import db_session

from app.router.engine import ModelRouter
from app.schemas.models import RouterRequest, RouterResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["inference"], dependencies=[Depends(require_router_auth)])


@router.post(
    "/chat/completions",
    response_model=RouterResponse,
    summary="Standard harness-agnostic chat completions endpoint",
    operation_id="create_chat_completion",
)
async def route_chat(
    payload: RouterRequest,
    session: AsyncSession = Depends(db_session),
) -> RouterResponse:
    """
    Send a chat request through the model router.

    The router will:
    1. Select the best available model based on capability, priority, and health.
    2. Call the provider adapter.
    3. Fall back to the next eligible model if the selected one fails.
    4. Return the response along with the full fallback chain metadata.
    """
    engine = ModelRouter(session=session)
    return await engine.route(payload)


@router.post(
    "/router/chat",
    response_model=RouterResponse,
    summary="Route a chat/completion request to the best available model (legacy alias)",
    operation_id="route_chat_alias",
)
async def route_chat_alias(
    payload: RouterRequest,
    session: AsyncSession = Depends(db_session),
) -> RouterResponse:
    """
    Backward-compatible alias for /chat/completions.
    """
    return await route_chat(payload=payload, session=session)

