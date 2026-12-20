import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import UsageLog, User
from app.security.rate_limit import SlidingWindowLimiter

user_chat_limiter = SlidingWindowLimiter()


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


async def enforce_user_capacity(db: AsyncSession, user: User) -> None:
    enforce_user_rate_limit(user)
    used = await get_today_tokens_used(db, user.id)
    quota = effective_daily_quota(user)
    if used >= quota:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Daily token quota exceeded",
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
) -> UsageLog:
    row = UsageLog(
        user_id=user_id,
        conversation_id=conversation_id,
        model_id=model_id,
        source=source,
        tokens_in=max(0, tokens_in),
        tokens_out=max(0, tokens_out),
        latency_ms=max(0, latency_ms),
        status=status_label,
    )
    db.add(row)
    await db.commit()
    return row
