import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import calculate_cost_usd, enforce_user_capacity, record_usage
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn, count_tokens, fit_context_budget
from app.chat.optimizer import optimize_turns, response_cache, semantic_cache
from app.chat.provider import (
    ChatProvider,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    OpenAICompatibleProvider,
)
from app.chat.service import get_chat_provider, resolve_model_with_route
from app.chat.sse import SSE_HEADERS, stream_with_keepalive
from app.config import get_settings
from app.db import get_db
from app.models import ModelConfig, User
from app.schemas.openai_v1 import OpenAIChatRequest
from app.security.api_keys import get_api_key_user
from app.security.guard import (
    guard_cooldown,
    inspect_text,
    log_guard_incident,
    parse_blocklist,
)
from app.tools.settings import get_guard_settings, get_optimizer_settings

router = APIRouter(prefix="/v1", tags=["openai-v1"])


@router.get("/models")
async def v1_list_models(
    user: User = Depends(get_api_key_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(ModelConfig)
            .where(
                ModelConfig.enabled.is_(True),
                or_(
                    ModelConfig.owner_user_id.is_(None),
                    ModelConfig.owner_user_id == user.id,
                ),
            )
            .order_by(ModelConfig.display_name.asc())
        )
    ).all()
    return {
        "object": "list",
        "data": [
            {
                "id": m.id,
                "object": "model",
                "created": int(m.created_at.timestamp()),
                "owned_by": "harness",
            }
            for m in rows
        ],
    }


def _build_turns(
    payload: OpenAIChatRequest, model: ModelConfig, *, compress: bool = True
) -> tuple[list[ChatTurn], int, int]:
    settings = get_settings()
    sys_parts = [m.content for m in payload.messages if m.role == "system" and m.content]
    history = [
        ChatTurn(role=m.role, content=m.content) for m in payload.messages if m.role != "system"
    ]
    if not history:
        history = [ChatTurn(role="user", content=sys_parts[-1] if sys_parts else "")]
    tokens_saved = 0
    if compress:
        history, tokens_saved = optimize_turns(history, model.id)
    system_prompt = "\n\n".join(sys_parts) if sys_parts else None
    max_out = min(payload.max_tokens or model.max_output, model.max_output)
    budget = (
        fit_context_budget(
            history=history,
            context_limit=model.context_limit,
            max_output=max_out,
            margin=settings.context_margin_tokens,
            system_prompt=system_prompt,
            model_id=model.id,
        )
        if system_prompt
        else fit_context_budget(
            history=history,
            context_limit=model.context_limit,
            max_output=max_out,
            margin=settings.context_margin_tokens,
            model_id=model.id,
        )
    )
    return budget.messages, budget.prompt_tokens, tokens_saved


@router.post("/chat/completions", response_model=None)
async def v1_chat_completions(
    payload: OpenAIChatRequest,
    request: Request,
    user: User = Depends(get_api_key_user),
    db: AsyncSession = Depends(get_db),
    provider: ChatProvider = Depends(get_chat_provider),
) -> StreamingResponse | JSONResponse:
    await enforce_user_capacity(db, user)
    cd_rem = guard_cooldown.check_remaining(user.id)
    if cd_rem > 0:
        await log_guard_incident(
            db,
            user_id=user.id,
            source="api",
            direction="input",
            action="cooldown",
            findings=[],
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"AI Guard cooldown active ({cd_rem}s remaining)",
        )
    last_user_msg = next(
        (m.content for m in reversed(payload.messages) if m.role == "user"), ""
    )
    model, route_dec, _fb = await resolve_model_with_route(
        db,
        payload.model,
        None,
        user_id=user.id,
        prompt_text=last_user_msg,
        effort=payload.reasoning_effort or "medium",
    )
    guard_cfg = await get_guard_settings(db)
    opt_cfg = await get_optimizer_settings(db)
    blocklist_terms = parse_blocklist(guard_cfg.custom_blocklist)
    raw_turns, prompt_est, tokens_saved = _build_turns(
        payload, model, compress=opt_cfg.compress_context
    )
    turns: list[ChatTurn] = []
    for t in raw_turns:
        if t.role == "user":
            rep = inspect_text(
                t.content,
                direction="input",
                redact_secrets=guard_cfg.redact_secrets,
                redact_pii_id=guard_cfg.redact_pii_id,
                check_injection=guard_cfg.injection_mode != "off",
                block_injection=guard_cfg.injection_mode == "block",
                custom_blocklist=blocklist_terms,
            )
            if any(f.category == "prompt_injection" for f in rep.findings):
                guard_cooldown.record_injection(
                    user.id,
                    threshold=guard_cfg.cooldown_threshold,
                    cooldown_sec=guard_cfg.cooldown_sec,
                )
            if not rep.allowed:
                await log_guard_incident(
                    db,
                    user_id=user.id,
                    source="api",
                    direction="input",
                    action="block",
                    findings=rep.findings,
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Blocked by AI Guard policy",
                )
            if rep.findings:
                await log_guard_incident(
                    db,
                    user_id=user.id,
                    source="api",
                    direction="input",
                    action=rep.action,
                    findings=rep.findings,
                )
            turns.append(ChatTurn(role=t.role, content=rep.sanitized_text))
        else:
            turns.append(t)
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created_ts = int(time.time())
    effective_temp = payload.temperature if payload.temperature is not None else model.temperature
    effort_val = payload.reasoning_effort or "medium"
    single_user_v1 = sum(1 for m in payload.messages if m.role == "user") == 1
    cache_eligible = (
        opt_cfg.response_cache and not payload.tools and effective_temp <= 0.4
    )
    cache_key = (
        response_cache.build_key(model.id, turns, effort=effort_val)
        if cache_eligible
        else ""
    )
    cached = response_cache.get(cache_key) if cache_eligible else None
    cache_hit_layer = "exact" if cached is not None else "none"
    if cached is None and cache_eligible and opt_cfg.semantic_cache and single_user_v1:
        sem_hit, _sim = semantic_cache.lookup(model.id, effort_val, last_user_msg)
        if sem_hit is not None:
            cached = sem_hit
            cache_hit_layer = "semantic"

    if cached is not None:
        total_saved = cached.tokens_in + cached.tokens_out + tokens_saved
        await record_usage(
            db,
            user_id=user.id,
            model_id=model.id,
            tokens_in=0,
            tokens_out=0,
            tokens_saved=total_saved,
            cost_usd=0.0,
            cache_layer=cache_hit_layer,
            latency_ms=1,
            status_label="cache_hit",
            source="api",
        )
        cache_headers = {
            "X-Harness-Cache": "HIT",
            "X-Harness-Cache-Layer": cache_hit_layer,
            "X-Harness-Tokens-Saved": str(total_saved),
            "X-Harness-Model": model.id,
        }
        if route_dec:
            cache_headers["X-Harness-Route-Tier"] = route_dec.tier
        if payload.stream:
            async def _cached_sse() -> AsyncIterator[str]:
                chunk_obj = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model.id,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": cached.content},
                            "finish_reason": None,
                        }
                    ],
                }
                yield f"data: {json.dumps(chunk_obj, ensure_ascii=False)}\n\n"
                final_obj = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model.id,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(final_obj)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(
                _cached_sse(),
                media_type="text/event-stream",
                headers={**SSE_HEADERS, **cache_headers},
            )
        return JSONResponse(
            {
                "id": completion_id,
                "object": "chat.completion",
                "created": created_ts,
                "model": model.id,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": cached.content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
            },
            headers=cache_headers,
        )

    miss_headers = {
        "X-Harness-Cache": "MISS",
        "X-Harness-Tokens-Saved": str(tokens_saved),
        "X-Harness-Model": model.id,
    }
    if route_dec:
        miss_headers["X-Harness-Route-Tier"] = route_dec.tier

    if payload.stream:
        async def _sse_source() -> AsyncIterator[str]:
            started = time.monotonic()
            chunks: list[str] = []
            tokens_in = prompt_est
            tokens_out_reported: int | None = None
            cached_tokens = 0
            status_label = "cancelled"
            ticket = model_queue.enqueue(model.id, model.concurrency_limit)
            try:
                async for _pos in ticket.wait_positions():
                    pass
                stream_iter = (
                    provider.stream_chat(
                        model=model,
                        messages=turns,
                        tools=payload.tools,
                        max_tokens_override=payload.max_tokens,
                        reasoning_effort=payload.reasoning_effort,
                    )
                    if isinstance(provider, OpenAICompatibleProvider)
                    else provider.stream_chat(model=model, messages=turns, tools=payload.tools)
                )
                async for ev in stream_iter:
                    if isinstance(ev, DeltaEvent):
                        chunks.append(ev.content)
                        chunk_obj = {
                            "id": completion_id,
                            "object": "chat.completion.chunk",
                            "created": created_ts,
                            "model": model.id,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {"content": ev.content},
                                    "finish_reason": None,
                                }
                            ],
                        }
                        yield f"data: {json.dumps(chunk_obj, ensure_ascii=False)}\n\n"
                    elif isinstance(ev, ErrorEvent):
                        status_label = "error"
                        yield f"data: {json.dumps({'error': {'message': ev.message}})}\n\n"
                        return
                    elif isinstance(ev, DoneEvent):
                        if ev.prompt_tokens is not None:
                            tokens_in = ev.prompt_tokens
                        if ev.completion_tokens is not None:
                            tokens_out_reported = ev.completion_tokens
                        if ev.cached_tokens is not None and ev.cached_tokens > 0:
                            cached_tokens = ev.cached_tokens
                status_label = "ok"
                final_obj = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model.id,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                yield f"data: {json.dumps(final_obj)}\n\n"
                yield "data: [DONE]\n\n"
            finally:
                ticket.release()
                if ticket.granted:
                    full_text = "".join(chunks)
                    t_out = (
                        tokens_out_reported
                        if tokens_out_reported is not None
                        else count_tokens(full_text, model.id)
                    )
                    if status_label == "ok" and full_text and cache_eligible:
                        response_cache.put(
                            cache_key,
                            full_text,
                            tokens_in,
                            t_out,
                            ttl_sec=opt_cfg.cache_ttl_sec,
                        )
                        if opt_cfg.semantic_cache and single_user_v1:
                            semantic_cache.put(
                                model.id,
                                effort_val,
                                last_user_msg,
                                full_text,
                                tokens_in,
                                t_out,
                                ttl_sec=opt_cfg.cache_ttl_sec,
                            )
                    if cached_tokens > 0:
                        response_cache.record_provider_cached(cached_tokens)
                    await record_usage(
                        db,
                        user_id=user.id,
                        model_id=model.id,
                        tokens_in=tokens_in,
                        tokens_out=t_out,
                        cached_tokens=cached_tokens,
                        tokens_saved=tokens_saved,
                        cost_usd=calculate_cost_usd(model, tokens_in, cached_tokens, t_out),
                        cache_layer="provider" if cached_tokens > 0 else "none",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        status_label=status_label,
                        source="api",
                    )

        wrapped = stream_with_keepalive(_sse_source(), request, get_settings().sse_keepalive_sec)
        return StreamingResponse(
            wrapped,
            media_type="text/event-stream",
            headers={**SSE_HEADERS, **miss_headers},
        )

    # Non-streaming completion using the same FIFO queue & usage accounting
    started = time.monotonic()
    chunks: list[str] = []
    tokens_in = prompt_est
    tokens_out_reported: int | None = None
    cached_tokens = 0
    ticket = model_queue.enqueue(model.id, model.concurrency_limit)
    try:
        async for _pos in ticket.wait_positions():
            pass
        stream_iter = (
            provider.stream_chat(
                model=model,
                messages=turns,
                tools=payload.tools,
                max_tokens_override=payload.max_tokens,
                reasoning_effort=payload.reasoning_effort,
            )
            if isinstance(provider, OpenAICompatibleProvider)
            else provider.stream_chat(model=model, messages=turns, tools=payload.tools)
        )
        async for ev in stream_iter:
            if isinstance(ev, DeltaEvent):
                chunks.append(ev.content)
            elif isinstance(ev, ErrorEvent):
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=ev.message)
            elif isinstance(ev, DoneEvent):
                if ev.prompt_tokens is not None:
                    tokens_in = ev.prompt_tokens
                if ev.completion_tokens is not None:
                    tokens_out_reported = ev.completion_tokens
                if ev.cached_tokens is not None and ev.cached_tokens > 0:
                    cached_tokens = ev.cached_tokens
    finally:
        ticket.release()
        if ticket.granted:
            full_text = "".join(chunks)
            t_out = (
                tokens_out_reported
                if tokens_out_reported is not None
                else count_tokens(full_text, model.id)
            )
            if cached_tokens > 0:
                response_cache.record_provider_cached(cached_tokens)
            await record_usage(
                db,
                user_id=user.id,
                model_id=model.id,
                tokens_in=tokens_in,
                tokens_out=t_out,
                cached_tokens=cached_tokens,
                tokens_saved=tokens_saved,
                cost_usd=calculate_cost_usd(model, tokens_in, cached_tokens, t_out),
                cache_layer="provider" if cached_tokens > 0 else "none",
                latency_ms=int((time.monotonic() - started) * 1000),
                status_label="ok",
                source="api",
            )

    content = "".join(chunks)
    if content and guard_cfg.output_filter:
        content = inspect_text(
            content,
            direction="output",
            redact_secrets=guard_cfg.redact_secrets,
            redact_pii_id=guard_cfg.redact_pii_id,
            check_injection=False,
        ).sanitized_text
    final_out = (
        tokens_out_reported if tokens_out_reported is not None else count_tokens(content, model.id)
    )
    if content and cache_eligible:
        response_cache.put(
            cache_key, content, tokens_in, final_out, ttl_sec=opt_cfg.cache_ttl_sec
        )
        if opt_cfg.semantic_cache and single_user_v1:
            semantic_cache.put(
                model.id,
                effort_val,
                last_user_msg,
                content,
                tokens_in,
                final_out,
                ttl_sec=opt_cfg.cache_ttl_sec,
            )
    return JSONResponse(
        {
            "id": completion_id,
            "object": "chat.completion",
            "created": created_ts,
            "model": model.id,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": tokens_in,
                "completion_tokens": final_out,
                "total_tokens": tokens_in + final_out,
            },
        },
        headers=miss_headers,
    )
