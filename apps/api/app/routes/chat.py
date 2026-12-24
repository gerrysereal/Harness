import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import enforce_user_capacity, get_capacity_auth
from app.chat.budget import count_tokens
from app.chat.orchestrator import generate_agent_sse_reply
from app.chat.provider import ChatProvider
from app.chat.service import (
    generate_sse_reply,
    get_chat_provider,
    load_active_messages,
    resolve_model_with_route,
)
from app.chat.sse import SSE_HEADERS, stream_with_keepalive
from app.config import get_settings
from app.db import get_db
from app.files.context import load_attached_images
from app.models import Conversation, Message
from app.models.user import utcnow
from app.schemas.chat import ChatRequest, EditMessageRequest, RegenerateRequest
from app.security.deps import AuthContext
from app.security.guard import guard_cooldown, log_guard_incident

router = APIRouter(prefix="/conversations/{conv_id}", tags=["chat"])


async def _enforce_guard_cooldown(db: AsyncSession, user_id: uuid.UUID) -> None:
    rem = guard_cooldown.check_remaining(user_id)
    if rem > 0:
        await log_guard_incident(
            db,
            user_id=user_id,
            source="web",
            direction="input",
            action="cooldown",
            findings=[],
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"AI Guard cooldown aktif karena deteksi prompt injection berulang ({rem} dtk).",
        )


async def _get_owned_conv(db: AsyncSession, conv_id: uuid.UUID, user_id: uuid.UUID) -> Conversation:
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == conv_id, Conversation.user_id == user_id)
    )
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


@router.post("/chat")
async def stream_chat(
    conv_id: uuid.UUID,
    payload: ChatRequest,
    request: Request,
    auth: AuthContext = Depends(get_capacity_auth),
    db: AsyncSession = Depends(get_db),
    provider: ChatProvider = Depends(get_chat_provider),
) -> StreamingResponse:
    await enforce_user_capacity(db, auth.user)
    await _enforce_guard_cooldown(db, auth.user.id)
    conv = await _get_owned_conv(db, conv_id, auth.user.id)
    imgs = await load_attached_images(db, conv.id, auth.user.id, max_images=1)
    model, route_dec, fb_chain = await resolve_model_with_route(
        db,
        payload.model_id,
        conv.model_id,
        user_id=auth.user.id,
        prompt_text=payload.content,
        has_images=bool(imgs),
        effort=payload.effort,
    )
    conv.model_id = payload.model_id if payload.model_id == "auto" else model.id
    if conv.title in ("Percakapan baru", "New conversation"):
        conv.title = payload.content.strip().splitlines()[0][:80] or conv.title

    user_msg = Message(
        conversation_id=conv.id,
        user_id=auth.user.id,
        role="user",
        content=payload.content,
        token_count=count_tokens(payload.content, model.id),
    )
    conv.updated_at = utcnow()
    db.add(user_msg)
    await db.commit()

    raw_stream = (
        generate_agent_sse_reply(
            db,
            conv,
            auth.user.id,
            model,
            provider,
            effort=payload.effort,
            route_decision=route_dec,
            kb_collection_ids=payload.kb_collection_ids,
        )
        if payload.agent_mode
        else generate_sse_reply(
            db,
            conv,
            auth.user.id,
            model,
            provider,
            user_role=auth.user.role,
            effort=payload.effort,
            route_decision=route_dec,
            fallback_models=fb_chain,
            kb_collection_ids=payload.kb_collection_ids,
        )
    )
    wrapped = stream_with_keepalive(raw_stream, request, get_settings().sse_keepalive_sec)
    return StreamingResponse(wrapped, media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/regenerate")
async def regenerate_reply(
    conv_id: uuid.UUID,
    payload: RegenerateRequest,
    request: Request,
    auth: AuthContext = Depends(get_capacity_auth),
    db: AsyncSession = Depends(get_db),
    provider: ChatProvider = Depends(get_chat_provider),
) -> StreamingResponse:
    await enforce_user_capacity(db, auth.user)
    await _enforce_guard_cooldown(db, auth.user.id)
    conv = await _get_owned_conv(db, conv_id, auth.user.id)
    active = await load_active_messages(db, conv.id, auth.user.id)
    if not active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No messages to retry")
    last_user_text = next((m.content for m in reversed(active) if m.role == "user"), "")
    imgs = await load_attached_images(db, conv.id, auth.user.id, max_images=1)
    model, route_dec, fb_chain = await resolve_model_with_route(
        db,
        payload.model_id,
        conv.model_id,
        user_id=auth.user.id,
        prompt_text=last_user_text,
        has_images=bool(imgs),
        effort=payload.effort,
    )
    if active[-1].role == "assistant":
        active[-1].is_active = False
        await db.commit()

    raw_stream = generate_sse_reply(
        db,
        conv,
        auth.user.id,
        model,
        provider,
        user_role=auth.user.role,
        bypass_cache=True,
        effort=payload.effort,
        route_decision=route_dec,
        fallback_models=fb_chain,
        kb_collection_ids=payload.kb_collection_ids,
    )
    wrapped = stream_with_keepalive(raw_stream, request, get_settings().sse_keepalive_sec)
    return StreamingResponse(wrapped, media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/messages/{msg_id}/edit")
async def edit_and_rerun(
    conv_id: uuid.UUID,
    msg_id: uuid.UUID,
    payload: EditMessageRequest,
    request: Request,
    auth: AuthContext = Depends(get_capacity_auth),
    db: AsyncSession = Depends(get_db),
    provider: ChatProvider = Depends(get_chat_provider),
) -> StreamingResponse:
    await enforce_user_capacity(db, auth.user)
    await _enforce_guard_cooldown(db, auth.user.id)
    conv = await _get_owned_conv(db, conv_id, auth.user.id)
    imgs = await load_attached_images(db, conv.id, auth.user.id, max_images=1)
    model, route_dec, fb_chain = await resolve_model_with_route(
        db,
        payload.model_id,
        conv.model_id,
        user_id=auth.user.id,
        prompt_text=payload.content,
        has_images=bool(imgs),
        effort=payload.effort,
    )
    active = await load_active_messages(db, conv.id, auth.user.id)
    target_idx = next(
        (i for i, m in enumerate(active) if m.id == msg_id and m.role == "user"),
        None,
    )
    if target_idx is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User message not found")

    for msg in active[target_idx:]:
        msg.is_active = False
    edited = Message(
        conversation_id=conv.id,
        user_id=auth.user.id,
        role="user",
        content=payload.content,
        token_count=count_tokens(payload.content, model.id),
    )
    conv.model_id = payload.model_id if payload.model_id == "auto" else model.id
    conv.updated_at = utcnow()
    db.add(edited)
    await db.commit()

    raw_stream = (
        generate_agent_sse_reply(
            db,
            conv,
            auth.user.id,
            model,
            provider,
            effort=payload.effort,
            route_decision=route_dec,
            kb_collection_ids=payload.kb_collection_ids,
        )
        if payload.agent_mode
        else generate_sse_reply(
            db,
            conv,
            auth.user.id,
            model,
            provider,
            user_role=auth.user.role,
            effort=payload.effort,
            route_decision=route_dec,
            fallback_models=fb_chain,
            kb_collection_ids=payload.kb_collection_ids,
        )
    )
    wrapped = stream_with_keepalive(raw_stream, request, get_settings().sse_keepalive_sec)
    return StreamingResponse(wrapped, media_type="text/event-stream", headers=SSE_HEADERS)
