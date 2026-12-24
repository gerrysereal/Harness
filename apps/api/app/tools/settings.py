from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSetting

KEY_CALCULATOR = "tool_calculator_enabled"
KEY_WEB_FETCH = "tool_web_fetch_enabled"
KEY_WEB_SEARCH = "tool_web_search_enabled"
ALL_TOOL_KEYS = (KEY_CALCULATOR, KEY_WEB_FETCH, KEY_WEB_SEARCH)

KEY_GUARD_REDACT = "guard_redact_secrets"
KEY_GUARD_PII_ID = "guard_redact_pii_id"
KEY_GUARD_INJECTION = "guard_injection_mode"
KEY_GUARD_OUTPUT = "guard_output_filter"
KEY_GUARD_BLOCKLIST = "guard_custom_blocklist"
KEY_GUARD_COOLDOWN_THRESHOLD = "guard_cooldown_threshold"
KEY_GUARD_COOLDOWN_SEC = "guard_cooldown_sec"
ALL_GUARD_KEYS = (
    KEY_GUARD_REDACT,
    KEY_GUARD_PII_ID,
    KEY_GUARD_INJECTION,
    KEY_GUARD_OUTPUT,
    KEY_GUARD_BLOCKLIST,
    KEY_GUARD_COOLDOWN_THRESHOLD,
    KEY_GUARD_COOLDOWN_SEC,
)

KEY_OPT_COMPRESS = "opt_compress_context"
KEY_OPT_CACHE = "opt_response_cache"
KEY_OPT_CACHE_TTL = "opt_cache_ttl_sec"
KEY_OPT_SEMANTIC_CACHE = "opt_semantic_cache"
KEY_OPT_TOOL_CACHE = "opt_tool_cache"
ALL_OPT_KEYS = (
    KEY_OPT_COMPRESS,
    KEY_OPT_CACHE,
    KEY_OPT_CACHE_TTL,
    KEY_OPT_SEMANTIC_CACHE,
    KEY_OPT_TOOL_CACHE,
)

InjectionMode = Literal["off", "warn", "block"]


@dataclass(frozen=True)
class OptimizerSettings:
    compress_context: bool = True
    response_cache: bool = True
    cache_ttl_sec: int = 600
    semantic_cache: bool = True
    tool_cache: bool = True


@dataclass(frozen=True)
class GuardSettings:
    redact_secrets: bool = True
    redact_pii_id: bool = True
    injection_mode: InjectionMode = "warn"
    output_filter: bool = True
    custom_blocklist: str = ""
    cooldown_threshold: int = 5
    cooldown_sec: int = 60


@dataclass(frozen=True)
class ToolFlags:
    calculator: bool = False
    web_fetch: bool = False
    web_search: bool = False


async def get_tool_flags(db: AsyncSession) -> ToolFlags:
    rows = (
        await db.scalars(select(AppSetting).where(AppSetting.key.in_(ALL_TOOL_KEYS)))
    ).all()
    mapping = {r.key: r.value.lower() == "true" for r in rows}
    return ToolFlags(
        calculator=mapping.get(KEY_CALCULATOR, False),
        web_fetch=mapping.get(KEY_WEB_FETCH, False),
        web_search=mapping.get(KEY_WEB_SEARCH, False),
    )


async def update_tool_flags(
    db: AsyncSession,
    *,
    calculator: bool | None = None,
    web_fetch: bool | None = None,
    web_search: bool | None = None,
) -> ToolFlags:
    updates = {
        KEY_CALCULATOR: calculator,
        KEY_WEB_FETCH: web_fetch,
        KEY_WEB_SEARCH: web_search,
    }
    for key, val in updates.items():
        if val is None:
            continue
        existing = await db.get(AppSetting, key)
        str_val = "true" if val else "false"
        if existing is None:
            db.add(AppSetting(key=key, value=str_val))
        else:
            existing.value = str_val
    await db.commit()
    return await get_tool_flags(db)


async def get_guard_settings(db: AsyncSession) -> GuardSettings:
    rows = (
        await db.scalars(select(AppSetting).where(AppSetting.key.in_(ALL_GUARD_KEYS)))
    ).all()
    raw_map = {r.key: r.value for r in rows}
    raw_mode = raw_map.get(KEY_GUARD_INJECTION, "warn").strip().lower()
    mode: InjectionMode = (
        raw_mode if raw_mode in ("off", "warn", "block") else "warn"  # type: ignore[assignment]
    )
    try:
        cd_thresh = max(0, min(50, int(raw_map.get(KEY_GUARD_COOLDOWN_THRESHOLD, "5"))))
    except ValueError:
        cd_thresh = 5
    try:
        cd_sec = max(10, min(3600, int(raw_map.get(KEY_GUARD_COOLDOWN_SEC, "60"))))
    except ValueError:
        cd_sec = 60
    return GuardSettings(
        redact_secrets=raw_map.get(KEY_GUARD_REDACT, "true").strip().lower() == "true",
        redact_pii_id=raw_map.get(KEY_GUARD_PII_ID, "true").strip().lower() == "true",
        injection_mode=mode,
        output_filter=raw_map.get(KEY_GUARD_OUTPUT, "true").strip().lower() == "true",
        custom_blocklist=raw_map.get(KEY_GUARD_BLOCKLIST, ""),
        cooldown_threshold=cd_thresh,
        cooldown_sec=cd_sec,
    )


async def update_guard_settings(
    db: AsyncSession,
    *,
    redact_secrets: bool | None = None,
    redact_pii_id: bool | None = None,
    injection_mode: InjectionMode | None = None,
    output_filter: bool | None = None,
    custom_blocklist: str | None = None,
    cooldown_threshold: int | None = None,
    cooldown_sec: int | None = None,
) -> GuardSettings:
    updates: dict[str, str | None] = {
        KEY_GUARD_REDACT: (
            None if redact_secrets is None else ("true" if redact_secrets else "false")
        ),
        KEY_GUARD_PII_ID: (
            None if redact_pii_id is None else ("true" if redact_pii_id else "false")
        ),
        KEY_GUARD_INJECTION: injection_mode,
        KEY_GUARD_OUTPUT: (
            None if output_filter is None else ("true" if output_filter else "false")
        ),
        KEY_GUARD_BLOCKLIST: None if custom_blocklist is None else custom_blocklist.strip()[:2000],
        KEY_GUARD_COOLDOWN_THRESHOLD: (
            None if cooldown_threshold is None else str(max(0, min(50, cooldown_threshold)))
        ),
        KEY_GUARD_COOLDOWN_SEC: (
            None if cooldown_sec is None else str(max(10, min(3600, cooldown_sec)))
        ),
    }
    for key, val in updates.items():
        if val is None:
            continue
        existing = await db.get(AppSetting, key)
        if existing is None:
            db.add(AppSetting(key=key, value=val))
        else:
            existing.value = val
    await db.commit()
    return await get_guard_settings(db)


async def get_optimizer_settings(db: AsyncSession) -> OptimizerSettings:
    rows = (
        await db.scalars(select(AppSetting).where(AppSetting.key.in_(ALL_OPT_KEYS)))
    ).all()
    mapping = {r.key: r.value.strip().lower() for r in rows}
    try:
        ttl = max(30, min(86_400, int(mapping.get(KEY_OPT_CACHE_TTL, "600"))))
    except ValueError:
        ttl = 600
    return OptimizerSettings(
        compress_context=mapping.get(KEY_OPT_COMPRESS, "true") == "true",
        response_cache=mapping.get(KEY_OPT_CACHE, "true") == "true",
        cache_ttl_sec=ttl,
        semantic_cache=mapping.get(KEY_OPT_SEMANTIC_CACHE, "true") == "true",
        tool_cache=mapping.get(KEY_OPT_TOOL_CACHE, "true") == "true",
    )


async def update_optimizer_settings(
    db: AsyncSession,
    *,
    compress_context: bool | None = None,
    response_cache: bool | None = None,
    cache_ttl_sec: int | None = None,
    semantic_cache: bool | None = None,
    tool_cache: bool | None = None,
) -> OptimizerSettings:
    updates: dict[str, str | None] = {
        KEY_OPT_COMPRESS: (
            None if compress_context is None else ("true" if compress_context else "false")
        ),
        KEY_OPT_CACHE: (
            None if response_cache is None else ("true" if response_cache else "false")
        ),
        KEY_OPT_CACHE_TTL: (
            None if cache_ttl_sec is None else str(max(30, min(86_400, cache_ttl_sec)))
        ),
        KEY_OPT_SEMANTIC_CACHE: (
            None if semantic_cache is None else ("true" if semantic_cache else "false")
        ),
        KEY_OPT_TOOL_CACHE: (
            None if tool_cache is None else ("true" if tool_cache else "false")
        ),
    }
    for key, val in updates.items():
        if val is None:
            continue
        existing = await db.get(AppSetting, key)
        if existing is None:
            db.add(AppSetting(key=key, value=val))
        else:
            existing.value = val
    await db.commit()
    return await get_optimizer_settings(db)
