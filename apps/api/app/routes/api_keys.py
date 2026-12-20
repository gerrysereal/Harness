import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import ApiKey
from app.models.user import utcnow
from app.schemas.api_keys import ApiKeyCreate, ApiKeyCreated, ApiKeyOut
from app.security.api_keys import generate_api_key
from app.security.deps import AuthContext, get_current_auth, require_csrf

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.get("", response_model=list[ApiKeyOut])
async def list_api_keys(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ApiKeyOut]:
    rows = (
        await db.scalars(
            select(ApiKey)
            .where(ApiKey.user_id == auth.user.id)
            .order_by(ApiKey.created_at.desc())
        )
    ).all()
    return [ApiKeyOut.model_validate(r) for r in rows]


@router.post("", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: ApiKeyCreate,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ApiKeyCreated:
    raw_key, prefix, key_hash = generate_api_key()
    row = ApiKey(
        user_id=auth.user.id,
        name=payload.name.strip(),
        key_prefix=prefix,
        key_hash=key_hash,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return ApiKeyCreated(
        id=row.id,
        name=row.name,
        key_prefix=row.key_prefix,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
        raw_key=raw_key,
    )


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    row = await db.scalar(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == auth.user.id)
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    row.revoked_at = utcnow()
    await db.commit()
