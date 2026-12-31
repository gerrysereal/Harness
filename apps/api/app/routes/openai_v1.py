import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.diagnostics import record_accounting_failure, record_local_rejection
from app.capacity.limits import (
    calculate_cost_usd,
    effective_daily_quota,
    enforce_user_capacity,
    enforce_user_rate_limit,
    estimate_api_cost_usd,
    get_capacity_api_user,
    get_today_cost_usd,
    get_today_tokens_used,
    record_usage,
)
from app.capacity.queue import model_queue
from app.capacity.retry_guard import api_retry_guard, request_fingerprint
from app.chat.agent_context import compact_agent_turns
from app.chat.budget import ChatTurn, count_tokens, count_turn_tokens
from app.chat.optimizer import optimize_turns, response_cache, semantic_cache
from app.chat.provider import (
    ChatProvider,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    OpenAICompatibleProvider,
    ReasoningDeltaEvent,
    ToolCallDeltaEvent,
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
logger = logging.getLogger(__name__)


class ToolCallValidationError(ValueError):
    """Fixed diagnostic code and message, never reflecting provider content."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _reject_non_json_constant(_value: str) -> Any:
    raise ValueError("Non-JSON constant")


@router.get("/compact/models")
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
    # API clients own the system prompt and tool protocol. Never append the web
    # personality prompt or truncate Cline's tool history silently.
    turns = [
        ChatTurn(
            role=m.role,
            content=m.content,
            tool_calls=tuple(m.tool_calls),
            tool_call_id=m.tool_call_id,
        )
        for m in payload.messages
    ]
    tool_conversation = bool(payload.tools) or any(
        t.tool_calls or t.tool_call_id or t.role == "tool" for t in turns
    )
    saved = 0
    if compress and not tool_conversation:
        turns, saved = optimize_turns(turns, model.id)
    return turns, sum(count_turn_tokens(t, model.id) for t in turns), saved


def _prompt_breakdown(
    turns: list[ChatTurn], model: ModelConfig, payload: OpenAIChatRequest
) -> tuple[int, int, int]:
    system = sum(count_turn_tokens(t, model.id) for t in turns if t.role == "system")
    history = sum(count_turn_tokens(t, model.id) for t in turns if t.role != "system")
    tools = 0
    if payload.tools and model.supports_tools:
        tools = count_tokens(json.dumps(payload.tools, separators=(",", ":")), model.id)
        if payload.tool_choice is not None:
            tools += count_tokens(json.dumps(payload.tool_choice), model.id)
    return system, history, tools


@router.post("/compact/chat/completions", response_model=None)
@router.post("/chat/completions", response_model=None)
async def v1_chat_completions(
    payload: OpenAIChatRequest,
    request: Request,
    user: User = Depends(get_capacity_api_user),
    db: AsyncSession = Depends(get_db),
    provider: ChatProvider = Depends(get_chat_provider),
) -> StreamingResponse | JSONResponse:
    try:
        return await execute_chat_completion(payload, request, user, db, provider)
    except HTTPException as exc:
        if not getattr(request.state, "harness_preflight_complete", False):
            record_local_rejection(request, user.id, exc)
        raise


async def execute_chat_completion(
    payload: OpenAIChatRequest,
    request: Request,
    user: User,
    db: AsyncSession,
    provider: ChatProvider,
    *,
    analysis_namespace: str | None = None,
) -> StreamingResponse | JSONResponse:
    """Shared inference pipeline; internal callers must enforce capacity/auth."""
    if analysis_namespace is not None and (
        payload.stream or payload.tools or payload.tool_choice or payload.model == "auto"
        or len(payload.messages) != 2
        or [m.role for m in payload.messages] != ["system", "user"]
        or any(m.tool_calls or m.tool_call_id for m in payload.messages)
    ):
        raise HTTPException(400, "Analysis requires one tool-free completion")
    enforce_user_rate_limit(user)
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
    last_user_msg = next((m.content for m in reversed(payload.messages) if m.role == "user"), "")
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
    # The separate URL is explicit opt-in; normal /v1 behavior is unchanged.
    compact_mode = analysis_namespace is None and request.url.path.endswith(
        "/compact/chat/completions"
    )
    raw_turns, _, tokens_saved = _build_turns(
        payload, model, compress=opt_cfg.compress_context and not compact_mode
        and analysis_namespace is None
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
            turns.append(replace(t, content=rep.sanitized_text))
        else:
            turns.append(t)
    api_profile = (
        ("compact" if opt_cfg.compress_context else "passthrough") if compact_mode else "standard"
    )
    compact_saved = 0
    # Run Guard on the original messages before replacing any duplicate context.
    if compact_mode and opt_cfg.compress_context:
        turns, compact_saved = compact_agent_turns(turns, model.id)
        tokens_saved += compact_saved
    system_est, history_est, tool_est = _prompt_breakdown(turns, model, payload)
    prompt_est = system_est + history_est + tool_est
    settings = get_settings()
    requested_max = min(payload.max_tokens or model.max_output, model.max_output)
    if settings.api_max_output_tokens > 0:
        requested_max = min(requested_max, settings.api_max_output_tokens)
    include_usage = bool(payload.stream_options and payload.stream_options.include_usage)
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created_ts = int(time.time())
    effective_temp = payload.temperature if payload.temperature is not None else model.temperature
    effort_val = payload.reasoning_effort or "medium"
    single_user_v1 = sum(1 for m in payload.messages if m.role == "user") == 1
    cache_eligible = (
        opt_cfg.response_cache
        and not compact_mode  # Never replay tool-like text from coding agents.
        and not payload.tools
        and effective_temp <= 0.4
        and not any(t.tool_calls or t.tool_call_id or t.role == "tool" for t in turns)
    )
    namespace = json.dumps(
        [
            "api",
            str(user.id),
            user.role,
            str(model.updated_at),
            model.base_url,
            model.effective_upstream_id,
            model.api_key_encrypted,
            model.temperature,
            effective_temp,
            requested_max,
            repr(guard_cfg),
        ],
        separators=(",", ":"),
    )
    if analysis_namespace is not None:
        # Different evidence identities and analysis policy must never share cache entries.
        namespace = json.dumps([namespace, "security-analysis-v1", analysis_namespace])
    semantic_eligible = (
        analysis_namespace is None and opt_cfg.semantic_cache and single_user_v1
        and bool(turns) and turns[-1].role == "user"
    )
    semantic_prompt = turns[-1].content if semantic_eligible else ""
    semantic_namespace = (
        response_cache.build_key(model.id, turns[:-1], effort=effort_val, namespace=namespace)
        if cache_eligible and semantic_eligible
        else ""
    )
    cache_key = (
        response_cache.build_key(model.id, turns, effort=effort_val, namespace=namespace)
        if cache_eligible
        else ""
    )
    cached = response_cache.get(cache_key) if cache_eligible else None
    cache_hit_layer = "exact" if cached is not None else "none"
    if cached is None and cache_eligible and semantic_eligible:
        sem_hit, _sim = semantic_cache.lookup(
            model.id, effort_val, semantic_prompt, namespace=semantic_namespace
        )
        if sem_hit is not None:
            cached = sem_hit
            cache_hit_layer = "semantic"

    def guard_output(text: str) -> str:
        if not guard_cfg.output_filter and analysis_namespace is None:
            return text
        return inspect_text(
            text,
            direction="output",
            redact_secrets=guard_cfg.redact_secrets or analysis_namespace is not None,
            redact_pii_id=guard_cfg.redact_pii_id or analysis_namespace is not None,
            check_injection=False,
        ).sanitized_text

    def merge_call(calls: dict[int, dict[str, str]], ev: ToolCallDeltaEvent) -> None:
        call = calls.setdefault(ev.index, {"id": "", "name": "", "arguments": ""})
        if ev.call_id:
            call["id"] = ev.call_id
        if ev.name:
            call["name"] += ev.name
        call["arguments"] += ev.arguments_delta

    def completed_calls(
        calls: dict[int, dict[str, str]], finish_reason: str
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        allowed_names = {
            tool["function"].get("name")
            for tool in payload.tools or []
            if isinstance(tool.get("function"), dict)
        }
        seen_ids: set[str] = set()
        if finish_reason == "tool_calls" and not calls:
            raise ToolCallValidationError("tool_call_incomplete", "Incomplete upstream tool call")
        for index in sorted(calls):
            call = calls[index]
            if not call["id"].strip() or not call["name"].strip():
                raise ToolCallValidationError(
                    "tool_call_incomplete", "Incomplete upstream tool call"
                )
            if call["id"] in seen_ids:
                raise ToolCallValidationError(
                    "tool_call_duplicate_id", "Duplicate upstream tool call ID"
                )
            seen_ids.add(call["id"])
            if call["name"] not in allowed_names:
                raise ToolCallValidationError(
                    "tool_call_unavailable", "Upstream requested an unavailable tool"
                )
            if any(guard_output(value) != value for value in call.values()):
                # Do not silently modify executable arguments.
                raise ToolCallValidationError(
                    "tool_call_guard_blocked", "AI Guard blocked sensitive tool call output"
                )
            try:
                arguments = json.loads(call["arguments"], parse_constant=_reject_non_json_constant)
            except (ValueError, RecursionError):
                raise ToolCallValidationError(
                    "tool_call_invalid_json", "Invalid upstream tool call JSON"
                ) from None
            if not isinstance(arguments, dict):
                raise ToolCallValidationError(
                    "tool_call_invalid_object", "Upstream tool call arguments must be a JSON object"
                )
            result.append(
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": call["arguments"]},
                }
            )
        return result

    def error_headers(code: str, upstream_status: int | None = None) -> dict[str, str]:
        return {
            "X-Harness-Request-ID": completion_id,
            "X-Harness-Error-Code": code,
            **({"X-Harness-Upstream-Status": str(upstream_status)} if upstream_status else {}),
        }

    def log_failure(label: str, code: str | None, upstream_status: int | None) -> None:
        if label in ("error", "rejected"):
            logger.warning(
                "API completion failed request_id=%s profile=%s status=%s "
                "code=%s upstream_status=%s",
                completion_id,
                api_profile,
                label,
                code,
                upstream_status,
            )

    if cached is not None:
        cached_content = guard_output(cached.content)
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
            usage_kind="cache",
            api_profile=api_profile,
            request_id=completion_id,
            estimated_system_tokens=system_est,
            estimated_history_tokens=history_est,
            estimated_tool_tokens=tool_est,
        )
        cache_headers = {
            "X-Harness-Request-ID": completion_id,
            "X-Harness-Estimated-Input": str(prompt_est),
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
                            "delta": {"content": cached_content},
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
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": "stop",
                        }
                    ],
                }
                yield f"data: {json.dumps(final_obj)}\n\n"
                if include_usage:
                    usage_chunk = {
                        **final_obj,
                        "choices": [],
                        "usage": {
                            "prompt_tokens": 0,
                            "completion_tokens": 0,
                            "total_tokens": 0,
                            "prompt_tokens_details": {"cached_tokens": 0},
                        },
                    }
                    yield f"data: {json.dumps(usage_chunk)}\n\n"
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
                        "message": {"role": "assistant", "content": cached_content},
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

    # Cache hits incur no provider tokens. Enforce limits before any upstream call.
    await enforce_user_capacity(db, user, check_rate=False, check_cost=False)
    context_available = model.context_limit - settings.context_margin_tokens - prompt_est
    if settings.api_max_input_tokens > 0 and prompt_est > settings.api_max_input_tokens:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Estimated input {prompt_est} exceeds API limit {settings.api_max_input_tokens}; "
                "compact the task context or adjust the configured API limit."
            ),
        )
    if context_available < 1:
        raise HTTPException(status_code=400, detail="Estimated prompt exceeds model context limit")
    max_output = min(requested_max, context_available)
    if settings.api_enforce_estimated_quota:
        remaining = effective_daily_quota(user) - await get_today_tokens_used(db, user.id)
        if remaining <= prompt_est:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Daily token quota: {remaining} remaining; estimated input {prompt_est}. "
                    "Compact context or wait for quota reset."
                ),
            )
        max_output = min(max_output, remaining - prompt_est)
    # For priced models, estimate the maximum requested generation before
    # opening the upstream connection. Missing/zero rates are not proof of
    # free inference. Token-only accounts (USD limit = 0) still work as before.
    estimated_cost = estimate_api_cost_usd(
        model, prompt_est, max_output, margin_tokens=settings.context_margin_tokens
    )
    pricing_headers = {
        "X-Harness-Pricing-Status": "configured" if estimated_cost is not None else "unconfigured"
    }
    if estimated_cost is not None:
        pricing_headers["X-Harness-Estimated-Cost-USD"] = format(estimated_cost, "f")
    if user.daily_cost_limit_usd > 0:
        # Usage rows already round cost to 8 decimal places. Avoid binary float
        # artifacts when comparing the stored sum with the requested budget.
        spent = Decimal(str(round(await get_today_cost_usd(db, user.id), 8)))
        cost_remaining = Decimal(str(user.daily_cost_limit_usd)) - spent
        budget_error: tuple[str, str, int] | None = None
        if cost_remaining <= 0:
            budget_error = ("budget_exhausted", "Daily USD budget exhausted", 429)
        elif estimated_cost is None:
            budget_error = (
                "budget_price_unconfigured",
                "USD budget cannot be checked: configure positive input and output model prices",
                400,
            )
        elif estimated_cost > cost_remaining:
            budget_error = (
                "budget_estimate_exceeded",
                "Estimated request cost exceeds remaining daily USD budget; "
                "reduce max_tokens or input context, or wait for daily reset",
                429,
            )
        if budget_error is not None:
            code, detail, http_status = budget_error
            # This request has not contacted a provider: record zero tokens/cost.
            await record_usage(
                db,
                user_id=user.id,
                model_id=model.id,
                tokens_in=0,
                tokens_out=0,
                latency_ms=0,
                status_label="rejected",
                source="api",
                usage_kind="rejected",
                api_profile=api_profile,
                context_saved_estimate=compact_saved if compact_mode else None,
                error_code=code,
                request_id=completion_id,
                estimated_system_tokens=system_est,
                estimated_history_tokens=history_est,
                estimated_tool_tokens=tool_est,
            )
            log_failure("rejected", code, None)
            raise HTTPException(
                status_code=http_status,
                detail=detail,
                headers={**error_headers(code), **pricing_headers},
            )
    # The upstream always uses streaming; downstream response format cannot
    # bypass the brief backoff. Account/model config, profile, body and tool
    # parameters are included, never retained as plaintext in the guard.
    retry_seconds = max(0, min(settings.api_error_retry_cooldown_sec, 60))
    retry_key = ""
    if retry_seconds:
        retry_key = request_fingerprint(
            json.dumps(
                [namespace, model.id, api_profile, opt_cfg.compress_context],
                separators=(",", ":"),
            ),
            json.dumps(
                payload.model_dump(mode="json", exclude={"stream", "stream_options"}),
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
        remaining_retry = api_retry_guard.remaining(retry_key)
        if remaining_retry:
            # A locally suppressed attempt never contacted the provider.
            await record_usage(
                db,
                user_id=user.id,
                model_id=model.id,
                tokens_in=0,
                tokens_out=0,
                latency_ms=0,
                status_label="retry_blocked",
                source="api",
                usage_kind="rejected",
                api_profile=api_profile,
                context_saved_estimate=compact_saved if compact_mode else None,
                error_code="retry_cooldown",
                request_id=completion_id,
                estimated_system_tokens=system_est,
                estimated_history_tokens=history_est,
                estimated_tool_tokens=tool_est,
            )
            logger.info(
                "API retry blocked request_id=%s profile=%s wait_seconds=%s",
                completion_id,
                api_profile,
                remaining_retry,
            )
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Identical request recently failed upstream. Retry after {remaining_retry}s."
                ),
                headers={
                    "Retry-After": str(remaining_retry),
                    **error_headers("retry_cooldown"),
                },
            )

    def mark_upstream_backoff(code: str) -> None:
        # Only the observed category of HTTP-200 error envelopes is targeted.
        # No new retries, no model substitution, no cached error responses.
        if retry_key and code.startswith("upstream_stream_"):
            api_retry_guard.mark(retry_key, retry_seconds)

    # Do not cache incomplete or lower-budget answers under the full-generation cache key.
    cache_eligible = cache_eligible and max_output == requested_max
    miss_headers = {
        "X-Harness-Request-ID": completion_id,
        "X-Harness-Estimated-Input": str(prompt_est),
        "X-Harness-Estimated-System": str(system_est),
        "X-Harness-Estimated-History": str(history_est),
        "X-Harness-Estimated-Tools": str(tool_est),
        "X-Harness-Max-Output": str(max_output),
        "X-Harness-Cache": "MISS",
        "X-Harness-Tokens-Saved": str(tokens_saved),
        "X-Harness-Model": model.id,
        **pricing_headers,
    }
    if compact_mode:
        miss_headers.update(
            {
                "X-Harness-Context-Mode": api_profile,
                "X-Harness-Context-Input-Before": str(prompt_est + compact_saved),
                "X-Harness-Context-Saved-Estimate": str(compact_saved),
            }
        )
    if route_dec:
        miss_headers["X-Harness-Route-Tier"] = route_dec.tier

    # Return the request's preflight connection to the pool before waiting for
    # the model queue or upstream. ORM objects stay loaded (expire_on_commit=False).
    # A pool ping/recycle cannot protect a connection held through a long stream.
    await db.commit()
    usage_sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    request.state.harness_preflight_complete = True

    async def persist_completion_usage(**values: Any) -> bool:
        # The request session is no longer responsible for completion accounting.
        # Get a fresh short transaction; never retry an ambiguous failed commit.
        try:
            async with usage_sessions() as usage_db:
                await record_usage(usage_db, **values)
        except SQLAlchemyError as exc:
            record_accounting_failure(
                user_id=user.id,
                request_id=completion_id,
                route=api_profile,
                tokens_in=values["tokens_in"],
                tokens_out=values["tokens_out"],
                cached_tokens=values.get("cached_tokens", 0),
                usage_kind=values["usage_kind"],
            )
            logger.error(
                "API usage persistence failed request_id=%s profile=%s "
                "tokens_in=%s tokens_out=%s cached_tokens=%s error_type=%s",
                completion_id,
                api_profile,
                values["tokens_in"],
                values["tokens_out"],
                values.get("cached_tokens", 0),
                type(exc).__name__,
            )
            return False
        return True

    if payload.stream:

        async def _sse_source() -> AsyncIterator[str]:
            started = time.monotonic()
            chunks: list[str] = []
            tokens_in = prompt_est
            input_reported = False
            reason_est = 0
            tokens_out_reported: int | None = None
            cached_tokens = 0
            status_label = "cancelled"
            error_code: str | None = None
            upstream_status: int | None = None
            calls: dict[int, dict[str, str]] = {}
            finish_reason = "stop"
            ticket = model_queue.enqueue(model.id, model.concurrency_limit)
            try:
                async for _pos in ticket.wait_positions():
                    pass
                stream_iter = (
                    provider.stream_chat(
                        model=model,
                        messages=turns,
                        tools=payload.tools,
                        max_tokens_override=max_output,
                        reasoning_effort=payload.reasoning_effort,
                        temperature_override=payload.temperature,
                        tool_choice=payload.tool_choice,
                    )
                    if isinstance(provider, OpenAICompatibleProvider)
                    else provider.stream_chat(model=model, messages=turns, tools=payload.tools)
                )
                async for ev in stream_iter:
                    if isinstance(ev, DeltaEvent):
                        chunks.append(ev.content)
                        if guard_cfg.output_filter:
                            continue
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
                    elif isinstance(ev, ReasoningDeltaEvent):
                        reason_est += count_tokens(ev.content, model.id)
                    elif isinstance(ev, ToolCallDeltaEvent):
                        merge_call(calls, ev)
                    elif isinstance(ev, ErrorEvent):
                        status_label = (
                            "rejected"
                            if ev.upstream_rejected
                            and not (
                                chunks
                                or calls
                                or reason_est
                                or input_reported
                                or tokens_out_reported
                            )
                            else "error"
                        )
                        error_code, upstream_status = ev.code, ev.upstream_status
                        mark_upstream_backoff(error_code)
                        error_obj = {
                            "error": {
                                "message": guard_output(ev.message),
                                "code": error_code,
                                "upstream_status": upstream_status,
                                "request_id": completion_id,
                            }
                        }
                        yield f"data: {json.dumps(error_obj)}\n\n"
                        return
                    elif isinstance(ev, DoneEvent):
                        if ev.finish_reason:
                            finish_reason = ev.finish_reason
                        if ev.prompt_tokens is not None:
                            tokens_in = ev.prompt_tokens
                            input_reported = True
                        if ev.completion_tokens is not None:
                            tokens_out_reported = ev.completion_tokens
                        if ev.cached_tokens is not None and ev.cached_tokens > 0:
                            cached_tokens = ev.cached_tokens
                try:
                    safe_calls = completed_calls(calls, finish_reason)
                except ToolCallValidationError as exc:
                    status_label = "error"
                    error_code = exc.code
                    error_obj = {
                        "error": {
                            "message": str(exc),
                            "code": error_code,
                            "request_id": completion_id,
                        }
                    }
                    yield f"data: {json.dumps(error_obj)}\n\n"
                    return
                if guard_cfg.output_filter and chunks:
                    guarded_content = guard_output("".join(chunks))
                    guarded_chunk = {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": model.id,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": guarded_content},
                                "finish_reason": None,
                            }
                        ],
                    }
                    yield f"data: {json.dumps(guarded_chunk, ensure_ascii=False)}\n\n"
                if safe_calls:
                    tool_chunk = {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created_ts,
                        "model": model.id,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {"index": i, **call} for i, call in enumerate(safe_calls)
                                    ]
                                },
                                "finish_reason": None,
                            }
                        ],
                    }
                    yield f"data: {json.dumps(tool_chunk, ensure_ascii=False)}\n\n"
                status_label = "ok"
            except Exception:
                status_label = "error"
                error_code = "gateway_error"
                error_obj = {
                    "error": {
                        "message": "Completion gateway failed",
                        "code": error_code,
                        "request_id": completion_id,
                    }
                }
                yield f"data: {json.dumps(error_obj)}\n\n"
            finally:
                ticket.release()
                if ticket.granted:
                    full_text = guard_output("".join(chunks))
                    t_out = (
                        tokens_out_reported
                        if tokens_out_reported is not None
                        else count_tokens("".join(chunks), model.id)
                        + reason_est
                        + (count_tokens(json.dumps(calls), model.id) if calls else 0)
                    )
                    if status_label == "rejected":
                        tokens_in = 0
                        t_out = 0
                    if cached_tokens > 0:
                        response_cache.record_provider_cached(cached_tokens)
                    if compact_saved and status_label == "ok":
                        response_cache.record_compression_saved(compact_saved)
                    log_failure(status_label, error_code, upstream_status)
                    persisted = await persist_completion_usage(
                        user_id=user.id,
                        model_id=model.id,
                        tokens_in=tokens_in,
                        tokens_out=t_out,
                        cached_tokens=cached_tokens,
                        tokens_saved=(0 if compact_mode and status_label != "ok" else tokens_saved),
                        cost_usd=calculate_cost_usd(model, tokens_in, cached_tokens, t_out),
                        cache_layer="provider" if cached_tokens > 0 else "none",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        status_label=status_label,
                        source="api",
                        usage_kind=(
                            "rejected"
                            if status_label == "rejected"
                            else "reported"
                            if input_reported and tokens_out_reported is not None
                            else "mixed"
                            if input_reported or tokens_out_reported is not None
                            else "estimated"
                        ),
                        estimated_system_tokens=system_est,
                        estimated_history_tokens=history_est,
                        estimated_tool_tokens=tool_est,
                        api_profile=api_profile,
                        context_saved_estimate=compact_saved if compact_mode else None,
                        error_code=error_code,
                        upstream_status=upstream_status,
                        request_id=completion_id,
                    )
                    if not persisted and status_label == "ok":
                        status_label = "accounting_failed"
                    elif (
                        persisted
                        and status_label == "ok"
                        and full_text
                        and cache_eligible
                        and not calls
                        and finish_reason == "stop"
                    ):
                        response_cache.put(
                            cache_key,
                            full_text,
                            tokens_in,
                            t_out,
                            ttl_sec=opt_cfg.cache_ttl_sec,
                        )
                        if semantic_eligible:
                            semantic_cache.put(
                                model.id,
                                effort_val,
                                semantic_prompt,
                                full_text,
                                tokens_in,
                                t_out,
                                ttl_sec=opt_cfg.cache_ttl_sec,
                                namespace=semantic_namespace,
                            )

            if status_label == "accounting_failed":
                error_obj = {
                    "error": {
                        "message": "Completion usage could not be saved",
                        "code": "usage_persist_failed",
                        "request_id": completion_id,
                    }
                }
                yield f"data: {json.dumps(error_obj)}\n\n"
                return
            if status_label == "ok":
                final_obj = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created_ts,
                    "model": model.id,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": "tool_calls" if safe_calls else finish_reason,
                        }
                    ],
                }
                yield f"data: {json.dumps(final_obj)}\n\n"
                if include_usage:
                    out_count = (
                        tokens_out_reported
                        if tokens_out_reported is not None
                        else (
                            count_tokens("".join(chunks), model.id)
                            + reason_est
                            + (count_tokens(json.dumps(calls), model.id) if calls else 0)
                        )
                    )
                    usage_chunk = {
                        **final_obj,
                        "choices": [],
                        "usage": {
                            "prompt_tokens": tokens_in,
                            "completion_tokens": out_count,
                            "total_tokens": tokens_in + out_count,
                            "prompt_tokens_details": {"cached_tokens": cached_tokens},
                        },
                    }
                    yield f"data: {json.dumps(usage_chunk)}\n\n"
                yield "data: [DONE]\n\n"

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
    input_reported = False
    reason_est = 0
    tokens_out_reported: int | None = None
    cached_tokens = 0
    calls: dict[int, dict[str, str]] = {}
    finish_reason = "unknown" if analysis_namespace is not None else "stop"
    provider_done = False
    status_label = "cancelled"
    error_code: str | None = None
    upstream_status: int | None = None
    ticket = model_queue.enqueue(model.id, model.concurrency_limit)
    try:
        async for _pos in ticket.wait_positions():
            pass
        stream_iter = (
            provider.stream_chat(
                model=model,
                messages=turns,
                tools=payload.tools,
                max_tokens_override=max_output,
                reasoning_effort=payload.reasoning_effort,
                temperature_override=payload.temperature,
                tool_choice=payload.tool_choice,
            )
            if isinstance(provider, OpenAICompatibleProvider)
            else provider.stream_chat(model=model, messages=turns, tools=payload.tools)
        )
        async for ev in stream_iter:
            if isinstance(ev, DeltaEvent):
                chunks.append(ev.content)
            elif isinstance(ev, ReasoningDeltaEvent):
                reason_est += count_tokens(ev.content, model.id)
            elif isinstance(ev, ToolCallDeltaEvent):
                merge_call(calls, ev)
            elif isinstance(ev, ErrorEvent):
                status_label = (
                    "rejected"
                    if ev.upstream_rejected
                    and not (chunks or calls or reason_est or input_reported or tokens_out_reported)
                    else "error"
                )
                error_code, upstream_status = ev.code, ev.upstream_status
                mark_upstream_backoff(error_code)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=guard_output(ev.message),
                    headers=error_headers(error_code, upstream_status),
                )
            elif isinstance(ev, DoneEvent):
                provider_done = True
                if ev.finish_reason:
                    finish_reason = ev.finish_reason
                if ev.prompt_tokens is not None:
                    tokens_in = ev.prompt_tokens
                    input_reported = True
                if ev.completion_tokens is not None:
                    tokens_out_reported = ev.completion_tokens
                if ev.cached_tokens is not None and ev.cached_tokens > 0:
                    cached_tokens = ev.cached_tokens
        if analysis_namespace is not None and not provider_done:
            status_label = "error"
            error_code = "upstream_stream_incomplete"
            mark_upstream_backoff(error_code)
            raise HTTPException(
                502, "Incomplete analysis response", headers=error_headers(error_code)
            )
        try:
            safe_calls = completed_calls(calls, finish_reason)
        except ToolCallValidationError as exc:
            status_label = "error"
            error_code = exc.code
            raise HTTPException(
                status_code=502,
                detail=str(exc),
                headers=error_headers(error_code),
            ) from exc
        status_label = "ok"
    except HTTPException:
        raise
    except Exception as exc:
        status_label = "error"
        error_code = "gateway_error"
        raise HTTPException(
            status_code=502,
            detail="Completion gateway failed",
            headers=error_headers(error_code),
        ) from exc
    finally:
        ticket.release()
        if ticket.granted:
            full_text = "".join(chunks)
            t_out = (
                tokens_out_reported
                if tokens_out_reported is not None
                else count_tokens(full_text, model.id)
                + reason_est
                + (count_tokens(json.dumps(calls), model.id) if calls else 0)
            )
            if status_label == "rejected":
                tokens_in = 0
                t_out = 0
            if cached_tokens > 0:
                response_cache.record_provider_cached(cached_tokens)
            if compact_saved and status_label == "ok":
                response_cache.record_compression_saved(compact_saved)
            log_failure(status_label, error_code, upstream_status)
            persisted = await persist_completion_usage(
                user_id=user.id,
                model_id=model.id,
                tokens_in=tokens_in,
                tokens_out=t_out,
                cached_tokens=cached_tokens,
                tokens_saved=(0 if compact_mode and status_label != "ok" else tokens_saved),
                cost_usd=calculate_cost_usd(model, tokens_in, cached_tokens, t_out),
                cache_layer="provider" if cached_tokens > 0 else "none",
                latency_ms=int((time.monotonic() - started) * 1000),
                status_label=status_label,
                source="api",
                usage_kind=(
                    "rejected"
                    if status_label == "rejected"
                    else "reported"
                    if input_reported and tokens_out_reported is not None
                    else "mixed"
                    if input_reported or tokens_out_reported is not None
                    else "estimated"
                ),
                estimated_system_tokens=system_est,
                estimated_history_tokens=history_est,
                estimated_tool_tokens=tool_est,
                api_profile=api_profile,
                context_saved_estimate=compact_saved if compact_mode else None,
                error_code=error_code,
                upstream_status=upstream_status,
                request_id=completion_id,
            )
            if not persisted and status_label == "ok":
                raise HTTPException(
                    status_code=503,
                    detail="Completion usage could not be saved",
                    headers=error_headers("usage_persist_failed"),
                )

    content = "".join(chunks)
    content = guard_output(content)
    final_out = (
        tokens_out_reported
        if tokens_out_reported is not None
        else count_tokens("".join(chunks), model.id)
        + reason_est
        + (count_tokens(json.dumps(calls), model.id) if calls else 0)
    )
    if content and cache_eligible and not calls and finish_reason == "stop":
        response_cache.put(cache_key, content, tokens_in, final_out, ttl_sec=opt_cfg.cache_ttl_sec)
        if semantic_eligible:
            semantic_cache.put(
                model.id,
                effort_val,
                semantic_prompt,
                content,
                tokens_in,
                final_out,
                ttl_sec=opt_cfg.cache_ttl_sec,
                namespace=semantic_namespace,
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
                    "message": {
                        "role": "assistant",
                        "content": content or (None if safe_calls else ""),
                        **({"tool_calls": safe_calls} if safe_calls else {}),
                    },
                    "finish_reason": "tool_calls" if safe_calls else finish_reason,
                }
            ],
            "usage": {
                "prompt_tokens": tokens_in,
                "completion_tokens": final_out,
                "total_tokens": tokens_in + final_out,
                "prompt_tokens_details": {"cached_tokens": cached_tokens},
            },
        },
        headers=miss_headers,
    )
