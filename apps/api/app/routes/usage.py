from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Response
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.diagnostics import recent_diagnostics
from app.capacity.limits import (
    effective_daily_quota,
    effective_user_rpm,
)
from app.db import get_db
from app.models import UsageLog
from app.schemas.usage import (
    ModelUsageSummary,
    OutcomeUsageSummary,
    ProfileUsageSummary,
    SourceUsageSummary,
    UsageLogOut,
    UserUsageSummary,
)
from app.security.deps import AuthContext, get_current_auth

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("/me", response_model=UserUsageSummary)
async def get_my_usage(
    response: Response,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> UserUsageSummary:
    response.headers["Cache-Control"] = "private, no-store"
    uid = auth.user.id
    # Capture one server UTC window for all today's values, including the quota
    # bar. A midnight reset between separate queries must not mix periods.
    now = datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)

    # Zero recorded cost can mean missing pricing, a free tier, or rounding.
    # Do not call it free or try to infer past pricing from the current model.
    zero_cost_tokens = func.coalesce(
        func.sum(case((UsageLog.cost_usd == 0, UsageLog.tokens_in + UsageLog.tokens_out), else_=0)),
        0,
    )
    grouped = (
        await db.execute(
            select(
                UsageLog.model_id,
                func.count(UsageLog.id),
                func.coalesce(func.sum(UsageLog.tokens_in), 0),
                func.coalesce(func.sum(UsageLog.tokens_out), 0),
                func.coalesce(func.sum(UsageLog.cached_tokens), 0),
                func.coalesce(func.sum(UsageLog.tokens_saved), 0),
                func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                func.coalesce(func.avg(UsageLog.latency_ms), 0),
                zero_cost_tokens,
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
            cached_tokens=int(row[4]),
            tokens_saved=int(row[5]),
            cost_usd=round(float(row[6]), 8),
            avg_latency_ms=int(round(float(row[7]))),
        )
        for row in grouped
    ]
    # Bound the new dimensions to known categories rather than individual
    # request IDs or error messages; aggregate in SQL, not from recent rows.
    profile = case(
        (UsageLog.api_profile.in_(("standard", "compact", "passthrough")), UsageLog.api_profile),
        else_="unknown",
    )
    outcome = case(
        (
            (UsageLog.status == "rejected")
            & UsageLog.error_code.in_(
                ("budget_exhausted", "budget_price_unconfigured", "budget_estimate_exceeded")
            )
            & UsageLog.upstream_status.is_(None),
            "local_rejected",
        ),
        (
            (UsageLog.status == "rejected")
            & (UsageLog.error_code == "upstream_http")
            & UsageLog.upstream_status.is_not(None),
            "upstream_rejected",
        ),
        (
            UsageLog.status.in_(
                ("ok", "cache_hit", "error", "cancelled", "rejected", "retry_blocked")
            ),
            UsageLog.status,
        ),
        else_="other",
    )
    today_rows = (
        await db.execute(
            select(
                UsageLog.source,
                UsageLog.model_id,
                UsageLog.usage_kind,
                func.count(UsageLog.id),
                func.coalesce(func.sum(UsageLog.tokens_in), 0),
                func.coalesce(func.sum(UsageLog.tokens_out), 0),
                func.coalesce(func.sum(UsageLog.cached_tokens), 0),
                func.coalesce(func.sum(UsageLog.tokens_saved), 0),
                func.coalesce(func.sum(UsageLog.cost_usd), 0.0),
                func.coalesce(func.sum(UsageLog.latency_ms), 0),
                zero_cost_tokens,
                profile,
                outcome,
                func.coalesce(func.sum(UsageLog.context_saved_estimate), 0),
            )
            .where(
                UsageLog.user_id == uid,
                UsageLog.created_at >= day_start,
                UsageLog.created_at < day_end,
            )
            .group_by(UsageLog.source, UsageLog.model_id, UsageLog.usage_kind, profile, outcome)
        )
    ).all()
    by_source: dict[str, SourceUsageSummary] = {}
    day_models: dict[str, ModelUsageSummary] = {}
    model_latency: dict[str, int] = {}
    kind_tokens: dict[str, int] = {}
    profiles: dict[str, ProfileUsageSummary] = {}
    today_used = 0
    today_cost = 0.0
    today_zero_cost = 0
    for row in today_rows:
        (
            source, model_id, kind, count, tin, tout, cached, saved, cost, latency,
            zero, profile_name, result, context_estimate,
        ) = row
        tokens = int(tin) + int(tout)
        today_used += tokens
        today_cost += float(cost)
        today_zero_cost += int(zero)
        label = kind or "unknown"
        kind_tokens[label] = kind_tokens.get(label, 0) + int(tin) + int(tout)
        src = by_source.setdefault(
            source, SourceUsageSummary(source=source, requests=0, tokens_in=0, tokens_out=0)
        )
        src.requests += int(count)
        src.tokens_in += int(tin)
        src.tokens_out += int(tout)
        src.cached_tokens += int(cached)
        mdl = day_models.setdefault(
            model_id,
            ModelUsageSummary(
                model_id=model_id, requests=0, tokens_in=0, tokens_out=0, avg_latency_ms=0
            ),
        )
        mdl.requests += int(count)
        mdl.tokens_in += int(tin)
        mdl.tokens_out += int(tout)
        mdl.cached_tokens += int(cached)
        mdl.tokens_saved += int(saved)
        mdl.cost_usd += float(cost)
        model_latency[model_id] = model_latency.get(model_id, 0) + int(latency)
        if source == "api":
            item = profiles.setdefault(profile_name, ProfileUsageSummary(profile=profile_name))
            item.requests += int(count)
            item.tokens_in += int(tin)
            item.tokens_out += int(tout)
            item.cached_tokens += int(cached)
            item.cost_usd += float(cost)
            result_summary = item.outcomes.setdefault(result, OutcomeUsageSummary())
            result_summary.requests += int(count)
            result_summary.tokens += tokens
            item.usage_kind_tokens[label] = item.usage_kind_tokens.get(label, 0) + tokens
            if result == "cache_hit":
                # Existing saved estimate on a hit may include local optimization.
                item.cache_hit_saved_estimate += int(saved)
            if result == "ok":
                item.context_saved_estimate += int(context_estimate)
            else:
                item.context_other_estimate += int(context_estimate)
    for model_id, mdl in day_models.items():
        mdl.avg_latency_ms = round(model_latency[model_id] / max(mdl.requests, 1))
    for item in profiles.values():
        item.cost_usd = round(item.cost_usd, 8)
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
        today_cost_usd=round(today_cost, 8),
        daily_cost_limit_usd=float(auth.user.daily_cost_limit_usd or 0.0),
        rate_limit_rpm=effective_user_rpm(auth.user),
        total_requests=sum(m.requests for m in by_model),
        total_tokens_in=sum(m.tokens_in for m in by_model),
        total_tokens_out=sum(m.tokens_out for m in by_model),
        total_cached_tokens=sum(m.cached_tokens for m in by_model),
        total_tokens_saved=sum(m.tokens_saved for m in by_model),
        total_cost_usd=round(sum(m.cost_usd for m in by_model), 8),
        total_zero_cost_tokens=sum(int(row[8]) for row in grouped),
        today_zero_cost_tokens=today_zero_cost,
        by_model=by_model,
        recent=[UsageLogOut.model_validate(r) for r in recent_rows],
        gateway_diagnostics=recent_diagnostics(uid),
        today_by_source=sorted(by_source.values(), key=lambda x: x.source),
        today_by_model=sorted(day_models.values(), key=lambda x: x.model_id),
        today_usage_kind_tokens=kind_tokens,
        today_by_profile=[
            profiles[name]
            for name in ("standard", "compact", "passthrough", "unknown")
            if name in profiles
        ],
        quota_window_start=day_start,
        quota_window_end=day_end,
        as_of=now,
    )
