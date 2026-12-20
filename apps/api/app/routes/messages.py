import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.budget import count_tokens
from app.db import get_db
from app.models import Conversation, Message
from app.models.user import utcnow
from app.schemas.conversation import MessageCreate, MessageOut
from app.security.deps import AuthContext, get_current_auth, require_csrf

router = APIRouter(prefix="/conversations/{conv_id}/messages", tags=["messages"])


async def _require_owned_conv(
    db: AsyncSession, conv_id: uuid.UUID, user_id: uuid.UUID
) -> Conversation:
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.user_id == user_id)
    )
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


@router.get("", response_model=list[MessageOut])
async def list_messages(
    conv_id: uuid.UUID,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[MessageOut]:
    await _require_owned_conv(db, conv_id, auth.user.id)
    rows = (
        await db.scalars(
            select(Message)
            .where(
                Message.conversation_id == conv_id,
                Message.user_id == auth.user.id,
                Message.is_active.is_(True),
            )
            .order_by(Message.created_at.asc())
        )
    ).all()
    return [MessageOut.model_validate(m) for m in rows]


@router.post("", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
async def append_message(
    conv_id: uuid.UUID,
    payload: MessageCreate,
    auth: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> MessageOut:
    conv = await _require_owned_conv(db, conv_id, auth.user.id)
    msg = Message(
        conversation_id=conv.id,
        user_id=auth.user.id,
        role=payload.role,
        content=payload.content,
        token_count=count_tokens(payload.content),
    )
    conv.updated_at = utcnow()
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    return MessageOut.model_validate(msg)
