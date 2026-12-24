import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.capacity.limits import (
    effective_daily_quota,
    effective_user_rpm,
    get_today_tokens_used,
)
from app.db import get_db
from app.models import GuardIncident, ModelConfig, UsageLog, User
from app.routes.my_models import BatchAddUserModelsRequest, detect_model_group
from app.schemas.admin import (
    AdminGuardSettingsOut,
    AdminGuardSettingsUpdate,
    AdminModelCreate,
    AdminModelDiscoverRequest,
    AdminModelDiscoverResponse,
    AdminModelOut,
    AdminModelUpdate,
    AdminToolFlagsOut,
    AdminToolFlagsUpdate,
    AdminUsageSummary,
    AdminUserOut,
    AdminUserUpdate,
    GuardIncidentOut,
    GuardIncidentSummaryOut,
)
from app.schemas.usage import ModelUsageSummary, UsageLogOut
from app.security.crypto import encrypt_secret
from app.security.deps import require_admin, require_admin_csrf
from app.tools.settings import (
    get_guard_settings,
    get_tool_flags,
    update_guard_settings,
    update_tool_flags,
)

router = APIRouter(prefix="/admin", tags=["admin"])


def _to_admin_model(m: ModelConfig) -> AdminModelOut:
    return AdminModelOut(
        id=m.id,
        display_name=m.display_name,
        provider_name=m.provider_name,
        base_url=m.base_url,
        has_api_key=bool(m.api_key_encrypted),
        context_limit=m.context_limit,
        max_output=m.max_output,
        temperature=m.temperature,
        supports_tools=m.supports_tools,
        concurrency_limit=m.concurrency_limit,
        price_input_per_1m=m.price_input_per_1m,
        price_cached_per_1m=m.price_cached_per_1m,
        price_output_per_1m=m.price_output_per_1m,
        enabled=m.enabled,
    )


@router.get("/users", response_model=list[AdminUserOut])
async def admin_list_users(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[AdminUserOut]:
    users = (await db.scalars(select(User).order_by(User.created_at.desc()))).all()
    out: list[AdminUserOut] = []
    for u in users:
        out.append(
            AdminUserOut(
                id=u.id,
                email=u.email,
                display_name=u.display_name,
                role=u.role,
                is_active=u.is_active,
                daily_token_quota=effective_daily_quota(u),
                daily_cost_limit_usd=float(u.daily_cost_limit_usd or 0.0),
                rate_limit_rpm=effective_user_rpm(u),
                today_tokens_used=await get_today_tokens_used(db, u.id),
                created_at=u.created_at,
            )
        )
    return out


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def admin_update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdate,
    admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> AdminUserOut:
    target = await db.scalar(select(User).where(User.id == user_id))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if target.id == admin.id and payload.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot disable your own account"
        )
    if payload.is_active is not None:
        target.is_active = payload.is_active
    if payload.role is not None:
        target.role = payload.role
    if payload.daily_token_quota is not None:
        target.daily_token_quota = payload.daily_token_quota
    if payload.daily_cost_limit_usd is not None:
        target.daily_cost_limit_usd = payload.daily_cost_limit_usd
    if payload.rate_limit_rpm is not None:
        target.rate_limit_rpm = payload.rate_limit_rpm
    await db.commit()
    await db.refresh(target)
    return AdminUserOut(
        id=target.id,
        email=target.email,
        display_name=target.display_name,
        role=target.role,
        is_active=target.is_active,
        daily_token_quota=effective_daily_quota(target),
        rate_limit_rpm=effective_user_rpm(target),
        today_tokens_used=await get_today_tokens_used(db, target.id),
        created_at=target.created_at,
    )


@router.get("/models", response_model=list[AdminModelOut])
async def admin_list_models(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> list[AdminModelOut]:
    rows = (
        await db.scalars(
            select(ModelConfig)
            .where(ModelConfig.owner_user_id.is_(None))
            .order_by(ModelConfig.provider_name.asc(), ModelConfig.display_name.asc())
        )
    ).all()
    return [_to_admin_model(m) for m in rows]


@router.post(
    "/models/batch", response_model=list[AdminModelOut], status_code=status.HTTP_201_CREATED
)
async def admin_batch_create_models(
    payload: BatchAddUserModelsRequest,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> list[AdminModelOut]:
    base_url = payload.base_url.strip().rstrip("/")
    enc_key = encrypt_secret(payload.api_key.strip())
    saved: list[ModelConfig] = []
    for item in payload.models:
        mid = item.id.strip()
        grp = (
            item.group_name.strip()
            or payload.group_name.strip()
            or detect_model_group(mid)
        )[:120]
        display = (item.display_name.strip() or mid)[:160]
        existing = await db.scalar(
            select(ModelConfig).where(
                ModelConfig.id == mid, ModelConfig.owner_user_id.is_(None)
            )
        )
        if existing is not None:
            existing.base_url = base_url
            if payload.api_key.strip():
                existing.api_key_encrypted = enc_key
            existing.display_name = display
            existing.provider_name = grp
            existing.context_limit = item.context_limit
            existing.max_output = min(item.max_output, max(512, item.context_limit // 2))
            existing.supports_tools = item.supports_tools
            existing.enabled = True
            saved.append(existing)
        else:
            row = ModelConfig(
                id=mid,
                display_name=display,
                provider_name=grp,
                base_url=base_url,
                api_key_encrypted=enc_key,
                context_limit=item.context_limit,
                max_output=min(item.max_output, max(512, item.context_limit // 2)),
                temperature=0.3,
                supports_tools=item.supports_tools,
                concurrency_limit=5,
                enabled=True,
            )
            db.add(row)
            saved.append(row)
    await db.commit()
    for row in saved:
        await db.refresh(row)
    return [_to_admin_model(r) for r in saved]


@router.post("/models/discover", response_model=AdminModelDiscoverResponse)
async def admin_discover_models(
    payload: AdminModelDiscoverRequest,
    _admin: User = Depends(require_admin_csrf),
) -> AdminModelDiscoverResponse:
    url = f"{payload.base_url.strip().rstrip('/')}/models"
    key = payload.api_key.strip()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not reach endpoint: {exc.__class__.__name__}",
        ) from exc
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Endpoint returned HTTP {resp.status_code}",
        )
    data = resp.json()
    items = data.get("data", []) if isinstance(data, dict) else []
    ids = [str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")]
    return AdminModelDiscoverResponse(models=sorted(set(ids)))


@router.post("/models", response_model=AdminModelOut, status_code=status.HTTP_201_CREATED)
async def admin_create_model(
    payload: AdminModelCreate,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> AdminModelOut:
    existing = await db.scalar(select(ModelConfig).where(ModelConfig.id == payload.id))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Model id already exists")
    model = ModelConfig(
        id=payload.id.strip(),
        display_name=payload.display_name.strip(),
        base_url=payload.base_url.strip(),
        api_key_encrypted=encrypt_secret(payload.api_key.strip()),
        context_limit=payload.context_limit,
        max_output=payload.max_output,
        temperature=payload.temperature,
        supports_tools=payload.supports_tools,
        concurrency_limit=payload.concurrency_limit,
        price_input_per_1m=payload.price_input_per_1m,
        price_cached_per_1m=payload.price_cached_per_1m,
        price_output_per_1m=payload.price_output_per_1m,
        enabled=payload.enabled,
    )
    db.add(model)
    await db.commit()
    await db.refresh(model)
    return _to_admin_model(model)


@router.patch("/models/{model_id}", response_model=AdminModelOut)
async def admin_update_model(
    model_id: str,
    payload: AdminModelUpdate,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> AdminModelOut:
    model = await db.scalar(select(ModelConfig).where(ModelConfig.id == model_id))
    if model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    for field in (
        "display_name",
        "base_url",
        "context_limit",
        "max_output",
        "temperature",
        "supports_tools",
        "concurrency_limit",
        "price_input_per_1m",
        "price_cached_per_1m",
        "price_output_per_1m",
        "enabled",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(model, field, val.strip() if isinstance(val, str) else val)
    if payload.api_key is not None:
        model.api_key_encrypted = encrypt_secret(payload.api_key.strip())
    await db.commit()
    await db.refresh(model)
    return _to_admin_model(model)


@router.delete("/models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_model(
    model_id: str,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> None:
    model = await db.scalar(select(ModelConfig).where(ModelConfig.id == model_id))
    if model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    await db.delete(model)
    await db.commit()


@router.get("/usage", response_model=AdminUsageSummary)
async def admin_usage_summary(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUsageSummary:
    total_users = int((await db.scalar(select(func.count(User.id)))) or 0)
    active_users = int(
        (await db.scalar(select(func.count(User.id)).where(User.is_active.is_(True)))) or 0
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
            )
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
            cost_usd=round(float(row[6]), 6),
            avg_latency_ms=int(round(float(row[7]))),
        )
        for row in grouped
    ]
    recent = (
        await db.scalars(select(UsageLog).order_by(UsageLog.created_at.desc()).limit(50))
    ).all()
    return AdminUsageSummary(
        total_users=total_users,
        active_users=active_users,
        total_requests=sum(m.requests for m in by_model),
        total_tokens_in=sum(m.tokens_in for m in by_model),
        total_tokens_out=sum(m.tokens_out for m in by_model),
        total_cached_tokens=sum(m.cached_tokens for m in by_model),
        total_tokens_saved=sum(m.tokens_saved for m in by_model),
        total_cost_usd=round(sum(m.cost_usd for m in by_model), 6),
        by_model=by_model,
        recent=[UsageLogOut.model_validate(r) for r in recent],
    )


@router.get("/tools", response_model=AdminToolFlagsOut)
async def admin_get_tools(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminToolFlagsOut:
    flags = await get_tool_flags(db)
    return AdminToolFlagsOut(
        calculator=flags.calculator,
        web_fetch=flags.web_fetch,
        web_search=flags.web_search,
    )


@router.patch("/tools", response_model=AdminToolFlagsOut)
async def admin_update_tools(
    payload: AdminToolFlagsUpdate,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> AdminToolFlagsOut:
    flags = await update_tool_flags(
        db,
        calculator=payload.calculator,
        web_fetch=payload.web_fetch,
        web_search=payload.web_search,
    )
    return AdminToolFlagsOut(
        calculator=flags.calculator,
        web_fetch=flags.web_fetch,
        web_search=flags.web_search,
    )


@router.get("/guard", response_model=AdminGuardSettingsOut)
async def admin_get_guard(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminGuardSettingsOut:
    gs = await get_guard_settings(db)
    return AdminGuardSettingsOut(
        redact_secrets=gs.redact_secrets,
        redact_pii_id=gs.redact_pii_id,
        injection_mode=gs.injection_mode,
        output_filter=gs.output_filter,
        custom_blocklist=gs.custom_blocklist,
        cooldown_threshold=gs.cooldown_threshold,
        cooldown_sec=gs.cooldown_sec,
    )


@router.patch("/guard", response_model=AdminGuardSettingsOut)
async def admin_update_guard(
    payload: AdminGuardSettingsUpdate,
    _admin: User = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_db),
) -> AdminGuardSettingsOut:
    gs = await update_guard_settings(
        db,
        redact_secrets=payload.redact_secrets,
        redact_pii_id=payload.redact_pii_id,
        injection_mode=payload.injection_mode,
        output_filter=payload.output_filter,
        custom_blocklist=payload.custom_blocklist,
        cooldown_threshold=payload.cooldown_threshold,
        cooldown_sec=payload.cooldown_sec,
    )
    return AdminGuardSettingsOut(
        redact_secrets=gs.redact_secrets,
        redact_pii_id=gs.redact_pii_id,
        injection_mode=gs.injection_mode,
        output_filter=gs.output_filter,
        custom_blocklist=gs.custom_blocklist,
        cooldown_threshold=gs.cooldown_threshold,
        cooldown_sec=gs.cooldown_sec,
    )


@router.get("/guard/incidents", response_model=GuardIncidentSummaryOut)
async def admin_guard_incidents(
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> GuardIncidentSummaryOut:
    total = int((await db.scalar(select(func.count(GuardIncident.id)))) or 0)
    blocked = int(
        (
            await db.scalar(
                select(func.count(GuardIncident.id)).where(
                    GuardIncident.action.in_(("block", "cooldown"))
                )
            )
        )
        or 0
    )
    redacted = int(
        (
            await db.scalar(
                select(func.count(GuardIncident.id)).where(GuardIncident.action == "redact")
            )
        )
        or 0
    )
    warned = int(
        (
            await db.scalar(
                select(func.count(GuardIncident.id)).where(GuardIncident.action == "warn")
            )
        )
        or 0
    )
    recent = (
        await db.scalars(
            select(GuardIncident).order_by(GuardIncident.created_at.desc()).limit(50)
        )
    ).all()
    return GuardIncidentSummaryOut(
        total=total,
        blocked=blocked,
        redacted=redacted,
        warned=warned,
        recent=[GuardIncidentOut.model_validate(r) for r in recent],
    )
