"""Intelligent Model Router & automatic fallback chain (< 1 ms, zero extra LLM calls)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSetting, ModelConfig

RouteTier = Literal["fast", "code", "reasoning", "vision"]

KEY_ROUTER_FAST = "router_fast_model"
KEY_ROUTER_CODE = "router_code_model"
KEY_ROUTER_REASONING = "router_reasoning_model"
KEY_ROUTER_VISION = "router_vision_model"
KEY_ROUTER_FALLBACKS = "router_fallback_models"
ALL_ROUTER_KEYS = (
    KEY_ROUTER_FAST,
    KEY_ROUTER_CODE,
    KEY_ROUTER_REASONING,
    KEY_ROUTER_VISION,
    KEY_ROUTER_FALLBACKS,
)

_CODE_RE = re.compile(
    r"```|\b(def|function|class|import|select\s+.+\s+from|create\s+table|alter\s+table|"
    r"refactor|debug|traceback|exception|typescript|python|rust|golang|php|next\.?js|fastapi|"
    r"docker|kubernetes|nginx|audit|security|keamanan|tls|ssl|csp|cors|sql|api|endpoint|bug|fix)\b",
    re.IGNORECASE,
)
_DEEP_RE = re.compile(
    r"\b(arsitektur|architecture|desain|design|bandingkan|compare|investigasi|analisis|"
    r"analyze|strategi|strategy|roadmap|scalability|migrasi|migration|system\s+design)\b",
    re.IGNORECASE,
)

_TIER_HINTS: dict[RouteTier, tuple[str, ...]] = {
    "vision": ("vision", "-vl", "vl:", "gpt-4o", "gemini", "gemma3", "claude-3", "sonnet"),
    "fast": ("flash", "mini", "haiku", "nano", "lite", "small", "7b", "8b"),
    "code": ("coder", "code", "deepseek-v4-pro", "deepseek", "sonnet", "glm-5", "kimi"),
    "reasoning": ("pro", "r1", "reason", "opus", "sonnet", "o3", "o1", "30b", "70b"),
}


@dataclass(frozen=True)
class RouterSettings:
    fast_model: str = ""
    code_model: str = ""
    reasoning_model: str = ""
    vision_model: str = ""
    fallback_models: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "fast_model": self.fast_model,
            "code_model": self.code_model,
            "reasoning_model": self.reasoning_model,
            "vision_model": self.vision_model,
            "fallback_models": list(self.fallback_models),
        }


@dataclass(frozen=True)
class RouteDecision:
    tier: RouteTier
    reason: str


async def get_router_settings(db: AsyncSession) -> RouterSettings:
    rows = (
        await db.scalars(select(AppSetting).where(AppSetting.key.in_(ALL_ROUTER_KEYS)))
    ).all()
    m = {r.key: r.value.strip() for r in rows}
    raw_fb = m.get(KEY_ROUTER_FALLBACKS, "")
    fallbacks = tuple(x.strip() for x in raw_fb.split(",") if x.strip())
    return RouterSettings(
        fast_model=m.get(KEY_ROUTER_FAST, ""),
        code_model=m.get(KEY_ROUTER_CODE, ""),
        reasoning_model=m.get(KEY_ROUTER_REASONING, ""),
        vision_model=m.get(KEY_ROUTER_VISION, ""),
        fallback_models=fallbacks,
    )


async def update_router_settings(
    db: AsyncSession,
    *,
    fast_model: str | None = None,
    code_model: str | None = None,
    reasoning_model: str | None = None,
    vision_model: str | None = None,
    fallback_models: list[str] | None = None,
) -> RouterSettings:
    updates: dict[str, str | None] = {
        KEY_ROUTER_FAST: None if fast_model is None else fast_model.strip(),
        KEY_ROUTER_CODE: None if code_model is None else code_model.strip(),
        KEY_ROUTER_REASONING: None if reasoning_model is None else reasoning_model.strip(),
        KEY_ROUTER_VISION: None if vision_model is None else vision_model.strip(),
        KEY_ROUTER_FALLBACKS: (
            None
            if fallback_models is None
            else ",".join(x.strip() for x in fallback_models if x.strip())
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
    return await get_router_settings(db)


def classify_prompt_tier(
    prompt_text: str,
    *,
    has_images: bool = False,
    effort: str = "medium",
    context_len: int = 0,
) -> RouteDecision:
    if has_images:
        return RouteDecision("vision", "gambar/screenshot terlampir")
    text = (prompt_text or "").strip()
    if effort == "low" and len(text) < 280 and not _CODE_RE.search(text):
        return RouteDecision("fast", "mode Low & prompt singkat")
    if _CODE_RE.search(text):
        return RouteDecision("code", "sinyal kode/audit terdeteksi")
    if effort == "high" or _DEEP_RE.search(text) or len(text) > 550 or context_len > 3500:
        return RouteDecision("reasoning", "tugas analisis mendalam")
    return RouteDecision("fast", "pertanyaan ringan/cepat")


def _tier_override(cfg: RouterSettings, tier: RouteTier) -> str:
    return {
        "fast": cfg.fast_model,
        "code": cfg.code_model,
        "reasoning": cfg.reasoning_model,
        "vision": cfg.vision_model,
    }[tier]


def pick_routed_model(
    available: list[ModelConfig],
    decision: RouteDecision,
    cfg: RouterSettings,
) -> ModelConfig:
    by_id = {m.id: m for m in available}
    configured_id = _tier_override(cfg, decision.tier)
    if configured_id and configured_id in by_id:
        return by_id[configured_id]

    hints = _TIER_HINTS[decision.tier]
    for hint in hints:
        for m in available:
            hay = f"{m.id} {m.display_name}".lower()
            if hint in hay:
                return m
    return available[0]


def build_fallback_chain(
    primary: ModelConfig,
    available: list[ModelConfig],
    cfg: RouterSettings,
    *,
    max_attempts: int = 3,
) -> list[ModelConfig]:
    by_id = {m.id: m for m in available}
    chain: list[ModelConfig] = [primary]
    seen = {primary.id}
    for fb_id in cfg.fallback_models:
        if len(chain) >= max_attempts:
            break
        if fb_id in by_id and fb_id not in seen:
            chain.append(by_id[fb_id])
            seen.add(fb_id)
    return chain
