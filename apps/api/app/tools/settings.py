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
KEY_GUARD_INJECTION = "guard_injection_mode"
KEY_GUARD_OUTPUT = "guard_output_filter"
ALL_GUARD_KEYS = (KEY_GUARD_REDACT, KEY_GUARD_INJECTION, KEY_GUARD_OUTPUT)

InjectionMode = Literal["off", "warn", "block"]


@dataclass(frozen=True)
class GuardSettings:
    redact_secrets: bool = True
    injection_mode: InjectionMode = "warn"
    output_filter: bool = True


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
    mapping = {r.key: r.value.lower() for r in rows}
    raw_mode = mapping.get(KEY_GUARD_INJECTION, "warn")
    mode: InjectionMode = (
        raw_mode if raw_mode in ("off", "warn", "block") else "warn"  # type: ignore[assignment]
    )
    return GuardSettings(
        redact_secrets=mapping.get(KEY_GUARD_REDACT, "true") == "true",
        injection_mode=mode,
        output_filter=mapping.get(KEY_GUARD_OUTPUT, "true") == "true",
    )


async def update_guard_settings(
    db: AsyncSession,
    *,
    redact_secrets: bool | None = None,
    injection_mode: InjectionMode | None = None,
    output_filter: bool | None = None,
) -> GuardSettings:
    updates: dict[str, str | None] = {
        KEY_GUARD_REDACT: (
            None if redact_secrets is None else ("true" if redact_secrets else "false")
        ),
        KEY_GUARD_INJECTION: injection_mode,
        KEY_GUARD_OUTPUT: (
            None if output_filter is None else ("true" if output_filter else "false")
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
