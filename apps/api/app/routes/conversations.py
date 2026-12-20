import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Conversation
from app.schemas.conversation import ConversationCreate, ConversationOut, ConversationUpdate
from app.security.deps import AuthContext, get_current_auth, require_csrf

router = APIRouter(prefix="/conversations", tags=["conversations"])


async def _get_owned(db: AsyncSession, conv_id: uuid.UUID, user_id: uuid.UUID) -> Conversation:
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.user_id == user_id)
    )
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    q: str | None = Query(default=None, max_length=120),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ConversationOut]:
    stmt = select(Conversation).where(Conversation.user_id == auth.user.id)
    if q and q.strip():
        stmt = stmt.where(Conversation.title.ilike(f"%{q.strip()}%"))
    rows = (await db.scalars(stmt.order_by(Conversation.updated_at.desc()))).all()
    return [ConversationOut.model_validate(c) for c in rows]


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    payload: ConversationCreate,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ConversationOut:
    conv = Conversation(
        user_id=auth.user.id,
        title=payload.title.strip(),
        model_id=payload.model_id,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return ConversationOut.model_validate(conv)


@router.get("/{conv_id}", response_model=ConversationOut)
async def get_conversation(
    conv_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ConversationOut:
    return ConversationOut.model_validate(await _get_owned(db, conv_id, auth.user.id))


@router.patch("/{conv_id}", response_model=ConversationOut)
async def update_conversation(
    conv_id: uuid.UUID,
    payload: ConversationUpdate,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> ConversationOut:
    conv = await _get_owned(db, conv_id, auth.user.id)
    if payload.title is not None:
        conv.title = payload.title.strip()
    if payload.model_id is not None:
        conv.model_id = payload.model_id
    await db.commit()
    await db.refresh(conv)
    return ConversationOut.model_validate(conv)


@router.delete("/{conv_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conv_id: uuid.UUID,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    conv = await _get_owned(db, conv_id, auth.user.id)
    await db.delete(conv)
    await db.commit()
