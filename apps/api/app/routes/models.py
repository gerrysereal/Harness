from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import ModelConfig
from app.schemas.chat import ModelPublic
from app.security.deps import AuthContext, get_current_auth

router = APIRouter(prefix="/models", tags=["models"])


@router.get("", response_model=list[ModelPublic])
async def list_enabled_models(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ModelPublic]:
    rows = (
        await db.scalars(
            select(ModelConfig)
            .where(ModelConfig.enabled.is_(True))
            .order_by(ModelConfig.display_name.asc())
        )
    ).all()
    return [ModelPublic.model_validate(m) for m in rows]
