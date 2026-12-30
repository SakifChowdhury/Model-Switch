"""
api/models.py
-------------
CRUD endpoints for managing registered models within a provider.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import require_admin_auth, require_router_auth
from app.database import db_session
from app.models.db import Model, Provider
from app.schemas.models import ModelCreate, ModelRead, ModelUpdate

router = APIRouter(prefix="/models", tags=["models"])


@router.get("", response_model=list[ModelRead], summary="List all registered models", dependencies=[Depends(require_router_auth)])
@router.get("/", response_model=list[ModelRead], include_in_schema=False, dependencies=[Depends(require_router_auth)])
async def list_models(
    provider_id: str | None = None,
    capability: str | None = None,
    enabled_only: bool = False,
    session: AsyncSession = Depends(db_session),
) -> list[ModelRead]:
    stmt = select(Model).options(selectinload(Model.provider)).order_by(
        Model.priority, Model.display_name
    )
    if provider_id:
        stmt = stmt.where(Model.provider_id == provider_id)
    if enabled_only:
        stmt = stmt.where(Model.is_enabled.is_(True))

    result = await session.execute(stmt)
    models = list(result.scalars().all())
    if capability:
        cap_norm = capability.strip().lower()
        models = [
            m
            for m in models
            if any(str(c).strip().lower() == cap_norm for c in (m.capabilities or []))
        ]
    return [ModelRead.from_orm_model(m) for m in models]


@router.post(
    "",
    response_model=ModelRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new model",
    dependencies=[Depends(require_admin_auth)],
)
@router.post(
    "/",
    response_model=ModelRead,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def create_model(
    payload: ModelCreate,
    session: AsyncSession = Depends(db_session),
) -> ModelRead:
    # Verify provider exists.
    provider_result = await session.execute(
        select(Provider).where(Provider.id == payload.provider_id)
    )
    if provider_result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Provider '{payload.provider_id}' not found.",
        )

    # Uniqueness check.
    dup = await session.execute(
        select(Model).where(
            Model.provider_id == payload.provider_id,
            Model.model_id == payload.model_id,
        )
    )
    if dup.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Model '{payload.model_id}' already registered for this provider.",
        )

    model = Model(**payload.model_dump())
    session.add(model)
    await session.flush()
    await session.refresh(model)
    return ModelRead.from_orm_model(model)


@router.get("/{model_db_id}", response_model=ModelRead, summary="Get a model by its DB ID", dependencies=[Depends(require_router_auth)])
async def get_model(
    model_db_id: str, session: AsyncSession = Depends(db_session)
) -> ModelRead:
    model = await _get_or_404(model_db_id, session)
    return ModelRead.from_orm_model(model)


@router.patch("/{model_db_id}", response_model=ModelRead, summary="Update model metadata", dependencies=[Depends(require_admin_auth)])
async def update_model(
    model_db_id: str,
    payload: ModelUpdate,
    session: AsyncSession = Depends(db_session),
) -> ModelRead:
    model = await _get_or_404(model_db_id, session)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(model, field, value)
    await session.flush()
    await session.refresh(model)
    return ModelRead.from_orm_model(model)


@router.delete(
    "/{model_db_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a model",
    dependencies=[Depends(require_admin_auth)],
)
async def delete_model(
    model_db_id: str, session: AsyncSession = Depends(db_session)
) -> None:
    model = await _get_or_404(model_db_id, session)
    await session.delete(model)
    await session.flush()


@router.post(
    "/{model_db_id}/enable",
    response_model=ModelRead,
    summary="Enable a model for routing",
    dependencies=[Depends(require_admin_auth)],
)
async def enable_model(
    model_db_id: str, session: AsyncSession = Depends(db_session)
) -> ModelRead:
    model = await _get_or_404(model_db_id, session)
    model.is_enabled = True
    await session.flush()
    await session.refresh(model)
    return ModelRead.from_orm_model(model)


@router.post(
    "/{model_db_id}/disable",
    response_model=ModelRead,
    summary="Disable a model from routing",
    dependencies=[Depends(require_admin_auth)],
)
async def disable_model(
    model_db_id: str, session: AsyncSession = Depends(db_session)
) -> ModelRead:
    model = await _get_or_404(model_db_id, session)
    model.is_enabled = False
    await session.flush()
    await session.refresh(model)
    return ModelRead.from_orm_model(model)


@router.post(
    "/{model_db_id}/reset-circuit",
    response_model=ModelRead,
    summary="Manually reset a model's circuit breaker",
    dependencies=[Depends(require_admin_auth)],
)
async def reset_circuit(
    model_db_id: str, session: AsyncSession = Depends(db_session)
) -> ModelRead:
    from app.models.db import ModelHealthStatus
    model = await _get_or_404(model_db_id, session)
    model.circuit_open_until = None
    model.consecutive_failures = 0
    model.health_status = ModelHealthStatus.HEALTHY
    await session.flush()
    await session.refresh(model)
    return ModelRead.from_orm_model(model)


# ─────────────────────────────────────────────────────────────────────────────

async def _get_or_404(model_db_id: str, session: AsyncSession) -> Model:
    result = await session.execute(select(Model).where(Model.id == model_db_id))
    model = result.scalar_one_or_none()
    if model is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Model '{model_db_id}' not found.",
        )
    return model
