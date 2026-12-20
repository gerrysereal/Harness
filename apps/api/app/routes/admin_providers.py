import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.discovery import sync_provider_models
from app.db import get_db
from app.models import ModelConfig, ModelProvider, User
from app.schemas.providers import ProviderCreate, ProviderOut, ProviderSyncOut, ProviderUpdate
from app.security.crypto import encrypt_secret
from app.security.deps import require_admin, require_admin_csrf

router = APIRouter(prefix="/admin/providers", tags=["admin-providers"])


async def _to_out(db: AsyncSession, p: ModelProvider) -> ProviderOut:
    count = int(
        (await db.scalar(select(func.count(ModelConfig.id)).where(ModelConfig.provider_id == p.id)))
        or 0
    )
    return ProviderOut(
        id=p.id,
        name=p.name,
        kind=p.kind,
        base_url=p.base_url,
        has_api_key=bool(p.api_key_encrypted),
        default_concurrency=p.default_concurrency,
        auto_sync=p.auto_sync,
        enabled=p.enabled,
        model_count=count,
        last_synced_at=p.last_synced_at,
        last_error=p.last_error,
    )


@router.get("", response_model=list[ProviderOut])
async def list_providers(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[ProviderOut]:
    rows = (await db.scalars(select(ModelProvider).order_by(ModelProvider.name.asc()))).all()
    return [await _to_out(db, p) for p in rows]


@router.post("", response_model=ProviderSyncOut, status_code=status.HTTP_201_CREATED)
async def create_provider(
    payload: ProviderCreate,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> ProviderSyncOut:
    existing = await db.scalar(
        select(ModelProvider).where(ModelProvider.name == payload.name.strip())
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Provider name already exists"
        )
    provider = ModelProvider(
        name=payload.name.strip(),
        kind=payload.kind,
        base_url=payload.base_url.strip(),
        api_key_encrypted=encrypt_secret(payload.api_key.strip()),
        default_concurrency=payload.default_concurrency,
        auto_sync=payload.auto_sync,
        enabled=True,
    )
    db.add(provider)
    await db.commit()
    await db.refresh(provider)

    res = await sync_provider_models(db, provider)
    await db.refresh(provider)
    return ProviderSyncOut(
        provider=await _to_out(db, provider),
        synced=res.synced,
        added=res.added,
        updated=res.updated,
        disabled=res.disabled,
        error=res.error,
    )


@router.post("/{provider_id}/sync", response_model=ProviderSyncOut)
async def sync_provider(
    provider_id: uuid.UUID,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> ProviderSyncOut:
    provider = await db.get(ModelProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found")
    res = await sync_provider_models(db, provider)
    await db.refresh(provider)
    return ProviderSyncOut(
        provider=await _to_out(db, provider),
        synced=res.synced,
        added=res.added,
        updated=res.updated,
        disabled=res.disabled,
        error=res.error,
    )


@router.patch("/{provider_id}", response_model=ProviderOut)
async def update_provider(
    provider_id: uuid.UUID,
    payload: ProviderUpdate,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> ProviderOut:
    provider = await db.get(ModelProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found")
    for field in ("name", "kind", "base_url", "default_concurrency", "auto_sync", "enabled"):
        val = getattr(payload, field)
        if val is not None:
            setattr(provider, field, val.strip() if isinstance(val, str) else val)
    if payload.api_key is not None:
        provider.api_key_encrypted = encrypt_secret(payload.api_key.strip())
    await db.commit()
    await db.refresh(provider)
    return await _to_out(db, provider)


@router.delete("/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    provider_id: uuid.UUID,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    provider = await db.get(ModelProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found")
    await db.delete(provider)
    await db.commit()
