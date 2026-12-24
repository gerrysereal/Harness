"""Intelligent Model Router, runtime health circuit-breaker, and auto-fallback chain."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSetting, ModelConfig

RouteTier = Literal["fast", "code", "reasoning", "vision"]

KEY_ROUTER_FAST = "router_fast_model"
KEY_ROUTER_CODE = "router_code_model"
KEY_ROUTER_REASONING = "router_reasoning_model"
KEY_ROUTER_VISION = "router_vision_model"
KEY_ROUTER_FALLBACKS = "router_fallback_models"
KEY_ROUTER_AUTO_FALLBACK = "router_auto_fallback"
KEY_ROUTER_QUEUE_SPILLOVER = "router_queue_spillover"
ALL_ROUTER_KEYS = (
    KEY_ROUTER_FAST,
    KEY_ROUTER_CODE,
    KEY_ROUTER_REASONING,
    KEY_ROUTER_VISION,
    KEY_ROUTER_FALLBACKS,
    KEY_ROUTER_AUTO_FALLBACK,
    KEY_ROUTER_QUEUE_SPILLOVER,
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


@dataclass
class _ModelHealthState:
    consecutive_failures: int = 0
    total_successes: int = 0
    total_failures: int = 0
    avg_latency_ms: float = 0.0
    cooldown_until: float = 0.0
    last_error: str = ""


class ModelHealthTracker:
    """Lightweight in-process circuit-breaker & stability scorer for upstream models."""

    def __init__(self, cooldown_sec: float = 180.0) -> None:
        self._cooldown_sec = cooldown_sec
        self._states: dict[str, _ModelHealthState] = {}

    def record_success(self, model_id: str, latency_ms: int) -> None:
        st = self._states.setdefault(model_id, _ModelHealthState())
        st.consecutive_failures = 0
        st.total_successes += 1
        st.cooldown_until = 0.0
        st.last_error = ""
        if st.avg_latency_ms <= 0.0:
            st.avg_latency_ms = float(max(1, latency_ms))
        else:
            st.avg_latency_ms = 0.7 * st.avg_latency_ms + 0.3 * float(max(1, latency_ms))

    def record_failure(self, model_id: str, reason: str = "") -> None:
        st = self._states.setdefault(model_id, _ModelHealthState())
        st.consecutive_failures += 1
        st.total_failures += 1
        st.last_error = reason[:160]
        # 1 failure -> short 60s penalty; 2+ consecutive -> full 180s circuit breaker
        dur = self._cooldown_sec if st.consecutive_failures >= 2 else min(60.0, self._cooldown_sec)
        st.cooldown_until = time.monotonic() + dur

    def is_healthy(self, model_id: str) -> bool:
        st = self._states.get(model_id)
        if st is None:
            return True
        return time.monotonic() >= st.cooldown_until

    def stability_key(
        self, model: ModelConfig, *, primary_host: str = ""
    ) -> tuple[int, int, int, float]:
        """Lower tuple sorts FIRST (preferred stable backup)."""
        st = self._states.get(model.id)
        now = time.monotonic()
        in_cooldown = 1 if (st is not None and now < st.cooldown_until) else 0
        fails = st.consecutive_failures if st is not None else 0
        host = urlsplit(model.base_url).netloc.lower()
        # Prefer different upstream host from failing/busy primary so provider outages recover
        same_host = 1 if (primary_host and host == primary_host) else 0
        # Prefer higher concurrency and lower observed latency
        conc_penalty = -min(10, max(1, model.concurrency_limit))
        lat = st.avg_latency_ms if (st is not None and st.avg_latency_ms > 0) else 2500.0
        return (in_cooldown, fails, same_host, conc_penalty * 100.0 + lat / 1000.0)

    def snapshot(self) -> list[dict[str, object]]:
        now = time.monotonic()
        out: list[dict[str, object]] = []
        for mid, st in sorted(self._states.items()):
            rem = max(0, int(st.cooldown_until - now))
            out.append(
                {
                    "model_id": mid,
                    "status": "degraded" if rem > 0 else "healthy",
                    "cooldown_remaining_sec": rem,
                    "successes": st.total_successes,
                    "failures": st.total_failures,
                    "avg_latency_ms": int(round(st.avg_latency_ms)),
                    "last_error": st.last_error,
                }
            )
        return out

    def reset(self) -> None:
        self._states.clear()


model_health = ModelHealthTracker()


@dataclass(frozen=True)
class RouterSettings:
    fast_model: str = ""
    code_model: str = ""
    reasoning_model: str = ""
    vision_model: str = ""
    fallback_models: tuple[str, ...] = ()
    auto_fallback: bool = True
    queue_spillover: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "fast_model": self.fast_model,
            "code_model": self.code_model,
            "reasoning_model": self.reasoning_model,
            "vision_model": self.vision_model,
            "fallback_models": list(self.fallback_models),
            "auto_fallback": self.auto_fallback,
            "queue_spillover": self.queue_spillover,
            "health": model_health.snapshot(),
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
        auto_fallback=m.get(KEY_ROUTER_AUTO_FALLBACK, "true").lower() == "true",
        queue_spillover=m.get(KEY_ROUTER_QUEUE_SPILLOVER, "true").lower() == "true",
    )


async def update_router_settings(
    db: AsyncSession,
    *,
    fast_model: str | None = None,
    code_model: str | None = None,
    reasoning_model: str | None = None,
    vision_model: str | None = None,
    fallback_models: list[str] | None = None,
    auto_fallback: bool | None = None,
    queue_spillover: bool | None = None,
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
        KEY_ROUTER_AUTO_FALLBACK: (
            None if auto_fallback is None else ("true" if auto_fallback else "false")
        ),
        KEY_ROUTER_QUEUE_SPILLOVER: (
            None if queue_spillover is None else ("true" if queue_spillover else "false")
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
    if configured_id and configured_id in by_id and model_health.is_healthy(configured_id):
        return by_id[configured_id]

    hints = _TIER_HINTS[decision.tier]
    # First pass: prefer healthy models matching tier hints
    for hint in hints:
        for m in available:
            if not model_health.is_healthy(m.id):
                continue
            hay = f"{m.id} {m.display_name}".lower()
            if hint in hay:
                return m
    # Second pass: any model matching hints (even if recently degraded)
    if configured_id and configured_id in by_id:
        return by_id[configured_id]
    for hint in hints:
        for m in available:
            hay = f"{m.id} {m.display_name}".lower()
            if hint in hay:
                return m
    # Fallback: healthiest available model
    return min(available, key=lambda m: model_health.stability_key(m))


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

    # 1. Admin-configured explicit fallback chain first (healthy ones first)
    configured = [by_id[fid] for fid in cfg.fallback_models if fid in by_id and fid not in seen]
    configured.sort(key=lambda m: (0 if model_health.is_healthy(m.id) else 1))
    for cand in configured:
        if len(chain) >= max_attempts:
            return chain
        chain.append(cand)
        seen.add(cand.id)

    # 2. Automatic stability fallback discovery (prefers healthy, different host, higher conc)
    if cfg.auto_fallback and len(chain) < max_attempts:
        primary_host = urlsplit(primary.base_url).netloc.lower()
        others = [m for m in available if m.id not in seen]
        others.sort(key=lambda m: model_health.stability_key(m, primary_host=primary_host))
        for cand in others:
            if len(chain) >= max_attempts:
                break
            if not model_health.is_healthy(cand.id):
                continue
            chain.append(cand)
            seen.add(cand.id)

    return chain
