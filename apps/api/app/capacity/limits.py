import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.diagnostics import record_local_rejection
from app.config import get_settings
from app.models import ModelConfig, UsageLog, User
from app.security.api_keys import get_api_key_user
from app.security.deps import AuthContext, require_csrf
from app.security.rate_limit import SlidingWindowLimiter

user_chat_limiter = SlidingWindowLimiter()
_inflight_users: set[uuid.UUID] = set()


@asynccontextmanager
async def chat_capacity_slot(user_id: uuid.UUID) -> AsyncIterator[None]:
    """Single-worker admission control, held until the streaming response completes."""
    if user_id in _inflight_users:
        raise HTTPException(
            status_code=429,
            detail="Another chat request is still running",
            headers={"Retry-After": "1"},
        )
    if len(_inflight_users) >= max(1, get_settings().max_inflight_chat_requests):
        raise HTTPException(
            status_code=429, detail="Server chat capacity is full", headers={"Retry-After": "1"}
        )
    _inflight_users.add(user_id)
    try:
        yield
    finally:
        _inflight_users.discard(user_id)


async def get_capacity_api_user(
    request: Request, user: User = Depends(get_api_key_user)
) -> AsyncIterator[User]:
    admitted = False
    try:
        async with chat_capacity_slot(user.id):
            admitted = True
            yield user
    except HTTPException as exc:
        if not admitted:
            record_local_rejection(request, user.id, exc)
        raise


async def get_capacity_auth(
    auth: AuthContext = Depends(require_csrf),
) -> AsyncIterator[AuthContext]:
    async with chat_capacity_slot(auth.user.id):
        yield auth


def calculate_cost_usd(
    model: ModelConfig,
    tokens_in: int,
    cached_tokens: int,
    tokens_out: int,
) -> float:
    """Compute USD cost taking provider cached-token discount into account."""
    safe_in = max(0, tokens_in)
    safe_cached = min(safe_in, max(0, cached_tokens))
    billable_uncached = max(0, safe_in - safe_cached)
    cached_rate = (
        model.price_cached_per_1m if model.price_cached_per_1m > 0 else model.price_input_per_1m
    )
    cost = (
        billable_uncached * max(0.0, model.price_input_per_1m)
        + safe_cached * max(0.0, cached_rate)
        + max(0, tokens_out) * max(0.0, model.price_output_per_1m)
    ) / 1_000_000.0
    return round(cost, 8)


def estimate_api_cost_usd(
    model: ModelConfig, prompt_tokens: int, max_output_tokens: int, *, margin_tokens: int = 0
) -> Decimal | None:
    """Project a request without assuming a provider cache discount.

    Existing zero rates are ambiguous (unset or truly free). Require positive
    input and output prices for USD admission; do not guess missing prices.
    The prompt is still a heuristic, not an invoice or a strict upper bound.
    """
    input_rate = Decimal(str(model.price_input_per_1m or 0))
    output_rate = Decimal(str(model.price_output_per_1m or 0))
    cached_rate = Decimal(str(model.price_cached_per_1m or 0))
    if (
        not all(rate.is_finite() for rate in (input_rate, output_rate, cached_rate))
        or input_rate <= 0
        or output_rate <= 0
        or cached_rate < 0
    ):
        return None
    # Never assume a cache hit. If the configured cached rate is unexpectedly
    # higher, use that rate for the projection too. Round upward to log precision.
    cost = (
        (max(0, prompt_tokens) + max(0, margin_tokens)) * max(input_rate, cached_rate)
        + max(0, max_output_tokens) * output_rate
    ) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.00000001"), rounding=ROUND_CEILING)


def effective_user_rpm(user: User) -> int:
    return user.rate_limit_rpm or get_settings().default_user_rpm


def effective_daily_quota(user: User) -> int:
    return user.daily_token_quota or get_settings().default_daily_token_quota


def enforce_user_rate_limit(user: User) -> None:
    user_chat_limiter.check(
        key=f"chat:{user.id}",
        limit=effective_user_rpm(user),
        window_sec=60,
    )


async def get_today_tokens_used(db: AsyncSession, user_id: uuid.UUID) -> int:
    now = datetime.now(UTC)
    day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    total = await db.scalar(
        select(func.coalesce(func.sum(UsageLog.tokens_in + UsageLog.tokens_out), 0)).where(
            UsageLog.user_id == user_id,
            UsageLog.created_at >= day_start,
        )
    )
    return int(total or 0)


async def get_today_cost_usd(db: AsyncSession, user_id: uuid.UUID) -> float:
    now = datetime.now(UTC)
    day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    total = await db.scalar(
        select(func.coalesce(func.sum(UsageLog.cost_usd), 0.0)).where(
            UsageLog.user_id == user_id,
            UsageLog.created_at >= day_start,
        )
    )
    return float(total or 0.0)


async def enforce_user_capacity(
    db: AsyncSession,
    user: User,
    *,
    check_rate: bool = True,
    check_cost: bool = True,
) -> None:
    if check_rate:
        enforce_user_rate_limit(user)
    used = await get_today_tokens_used(db, user.id)
    quota = effective_daily_quota(user)
    if used >= quota:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Daily token quota exceeded",
        )
    if check_cost and user.daily_cost_limit_usd > 0:
        today_cost = await get_today_cost_usd(db, user.id)
        if today_cost >= user.daily_cost_limit_usd:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Daily budget limit exceeded",
            )


async def record_usage(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    model_id: str,
    tokens_in: int,
    tokens_out: int,
    latency_ms: int,
    status_label: str = "ok",
    conversation_id: uuid.UUID | None = None,
    source: str = "web",
    cached_tokens: int = 0,
    tokens_saved: int = 0,
    cost_usd: float = 0.0,
    cache_layer: str = "none",
    usage_kind: str | None = None,
    estimated_system_tokens: int | None = None,
    estimated_history_tokens: int | None = None,
    estimated_tool_tokens: int | None = None,
    api_profile: str | None = None,
    context_saved_estimate: int | None = None,
    error_code: str | None = None,
    upstream_status: int | None = None,
    request_id: str | None = None,
) -> UsageLog:
    row = UsageLog(
        user_id=user_id,
        conversation_id=conversation_id,
        model_id=model_id,
        source=source,
        tokens_in=max(0, tokens_in),
        tokens_out=max(0, tokens_out),
        cached_tokens=max(0, cached_tokens),
        tokens_saved=max(0, tokens_saved),
        usage_kind=usage_kind,
        estimated_system_tokens=estimated_system_tokens,
        estimated_history_tokens=estimated_history_tokens,
        estimated_tool_tokens=estimated_tool_tokens,
        api_profile=api_profile,
        context_saved_estimate=context_saved_estimate,
        error_code=error_code,
        upstream_status=upstream_status,
        request_id=request_id,
        cost_usd=max(0.0, cost_usd),
        cache_layer=cache_layer[:24],
        latency_ms=max(0, latency_ms),
        status=status_label,
    )
    db.add(row)
    await db.commit()
    return row
