"""
api/providers.py
----------------
CRUD endpoints for managing registered providers.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    require_admin_auth,
    require_router_auth,
    validate_api_key_env_var,
    validate_base_url,
)
from app.database import db_session
from app.models.db import Provider
from app.providers.base import AdapterRegistry
from app.schemas.models import ProviderCreate, ProviderRead, ProviderUpdate

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("", response_model=list[ProviderRead], summary="List all registered providers", dependencies=[Depends(require_router_auth)])
@router.get("/", response_model=list[ProviderRead], include_in_schema=False, dependencies=[Depends(require_router_auth)])
async def list_providers(session: AsyncSession = Depends(db_session)) -> list[ProviderRead]:
    result = await session.execute(select(Provider).order_by(Provider.name))
    providers = result.scalars().all()
    return [ProviderRead.model_validate(p) for p in providers]


@router.post(
    "",
    response_model=ProviderRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new provider",
    dependencies=[Depends(require_admin_auth)],
)
@router.post(
    "/",
    response_model=ProviderRead,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_admin_auth)],
)
async def create_provider(
    payload: ProviderCreate,
    session: AsyncSession = Depends(db_session),
) -> ProviderRead:
    validate_api_key_env_var(payload.api_key_env_var)
    validate_base_url(payload.base_url)

    # Validate that the adapter type is known before writing to DB.
    known = AdapterRegistry.available_types()
    if known and payload.adapter_type not in known:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown adapter_type '{payload.adapter_type}'. "
            f"Registered types: {known}.",
        )

    # Check uniqueness.
    existing = await session.execute(
        select(Provider).where(Provider.name == payload.name)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Provider with name '{payload.name}' already exists.",
        )

    provider = Provider(**payload.model_dump())
    session.add(provider)
    await session.flush()
    await session.refresh(provider)
    return ProviderRead.model_validate(provider)


@router.post(
    "/sync",
    summary="Sync live models for all active dynamic providers (OpenRouter, 9Router)",
    dependencies=[Depends(require_admin_auth)],
)
async def sync_all(session: AsyncSession = Depends(db_session)) -> dict:
    from app.services.sync import sync_all_providers
    results = await sync_all_providers(session)
    return {"synced": results}


@router.post(
    "/{provider_id}/sync",
    summary="Sync live models for a specific provider",
    dependencies=[Depends(require_admin_auth)],
)
async def sync_one(
    provider_id: str, session: AsyncSession = Depends(db_session)
) -> dict:
    from app.services.sync import sync_provider_models
    provider = await _get_or_404(provider_id, session)
    result = await sync_provider_models(session, provider)
    return {"synced": {provider.name: result}}


@router.get("/{provider_id}", response_model=ProviderRead, summary="Get a provider by ID", dependencies=[Depends(require_router_auth)])
async def get_provider(
    provider_id: str, session: AsyncSession = Depends(db_session)
) -> ProviderRead:
    provider = await _get_or_404(provider_id, session)
    return ProviderRead.model_validate(provider)


@router.patch("/{provider_id}", response_model=ProviderRead, summary="Update a provider", dependencies=[Depends(require_admin_auth)])
async def update_provider(
    provider_id: str,
    payload: ProviderUpdate,
    session: AsyncSession = Depends(db_session),
) -> ProviderRead:
    validate_base_url(payload.base_url)
    provider = await _get_or_404(provider_id, session)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(provider, field, value)
    await session.flush()
    await session.refresh(provider)
    return ProviderRead.model_validate(provider)


@router.delete(
    "/{provider_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a provider and all its models",
    dependencies=[Depends(require_admin_auth)],
)
async def delete_provider(
    provider_id: str, session: AsyncSession = Depends(db_session)
) -> None:
    provider = await _get_or_404(provider_id, session)
    await session.delete(provider)
    await session.flush()


@router.get(
    "/adapter-types/available",
    response_model=list[str],
    summary="List registered adapter type slugs",
    dependencies=[Depends(require_router_auth)],
)
async def list_adapter_types() -> list[str]:
    return AdapterRegistry.available_types()


# ─────────────────────────────────────────────────────────────────────────────

async def _get_or_404(provider_id: str, session: AsyncSession) -> Provider:
    result = await session.execute(select(Provider).where(Provider.id == provider_id))
    provider = result.scalar_one_or_none()
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Provider '{provider_id}' not found.",
        )
    return provider
