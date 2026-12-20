from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import (
    effective_daily_quota,
    effective_user_rpm,
    get_today_tokens_used,
)
from app.db import get_db
from app.models import UsageLog
from app.schemas.usage import ModelUsageSummary, UsageLogOut, UserUsageSummary
from app.security.deps import AuthContext, get_current_auth

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("/me", response_model=UserUsageSummary)
async def get_my_usage(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> UserUsageSummary:
    uid = auth.user.id
    today_used = await get_today_tokens_used(db, uid)

    grouped = (
        await db.execute(
            select(
                UsageLog.model_id,
                func.count(UsageLog.id),
                func.coalesce(func.sum(UsageLog.tokens_in), 0),
                func.coalesce(func.sum(UsageLog.tokens_out), 0),
                func.coalesce(func.avg(UsageLog.latency_ms), 0),
            )
            .where(UsageLog.user_id == uid)
            .group_by(UsageLog.model_id)
            .order_by(UsageLog.model_id.asc())
        )
    ).all()

    by_model = [
        ModelUsageSummary(
            model_id=str(row[0]),
            requests=int(row[1]),
            tokens_in=int(row[2]),
            tokens_out=int(row[3]),
            avg_latency_ms=int(round(float(row[4]))),
        )
        for row in grouped
    ]
    recent_rows = (
        await db.scalars(
            select(UsageLog)
            .where(UsageLog.user_id == uid)
            .order_by(UsageLog.created_at.desc())
            .limit(30)
        )
    ).all()

    return UserUsageSummary(
        today_tokens_used=today_used,
        daily_token_quota=effective_daily_quota(auth.user),
        rate_limit_rpm=effective_user_rpm(auth.user),
        total_requests=sum(m.requests for m in by_model),
        total_tokens_in=sum(m.tokens_in for m in by_model),
        total_tokens_out=sum(m.tokens_out for m in by_model),
        by_model=by_model,
        recent=[UsageLogOut.model_validate(r) for r in recent_rows],
    )
