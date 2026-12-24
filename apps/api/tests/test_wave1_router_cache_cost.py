import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import calculate_cost_usd, user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn, fit_context_budget
from app.chat.optimizer import (
    SemanticCache,
    ToolResultCache,
    response_cache,
    semantic_cache,
    tool_result_cache,
)
from app.chat.provider import (
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    StreamEvent,
    _parse_chunk,
)
from app.chat.router import (
    RouterSettings,
    build_fallback_chain,
    classify_prompt_tier,
    model_health,
    pick_routed_model,
)
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models import Conversation, ModelConfig
from app.security.rate_limit import auth_limiter


class _RoutingSpyProvider:
    def __init__(self, fail_models: set[str] | None = None, cached_tokens: int = 0) -> None:
        self.calls: list[str] = []
        self.fail_models = fail_models or set()
        self.cached_tokens = cached_tokens

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (messages, tools)
        self.calls.append(model.id)
        if model.id in self.fail_models:
            yield ErrorEvent(message=f"Upstream 503 on {model.id}")
            return
        yield DeltaEvent(content=f"Reply from {model.id} (#{len(self.calls)})")
        yield DoneEvent(
            prompt_tokens=1000,
            completion_tokens=200,
            cached_tokens=self.cached_tokens,
        )


def test_router_classification_and_heuristic_selection() -> None:
    models = [
        ModelConfig(
            id="deepseek-flash",
            display_name="DeepSeek Flash",
            base_url="http://mock.local/v1",
            context_limit=16384,
            max_output=2048,
            enabled=True,
        ),
        ModelConfig(
            id="qwen3-coder:30b",
            display_name="Qwen3 Coder",
            base_url="http://mock.local/v1",
            context_limit=16384,
            max_output=2048,
            enabled=True,
        ),
        ModelConfig(
            id="deepseek-v4-pro",
            display_name="DeepSeek V4 Pro",
            base_url="http://mock.local/v1",
            context_limit=32768,
            max_output=4096,
            enabled=True,
        ),
        ModelConfig(
            id="deepseek-vision-exp",
            display_name="DeepSeek Vision",
            base_url="http://mock.local/v1",
            context_limit=16384,
            max_output=2048,
            enabled=True,
        ),
    ]
    cfg = RouterSettings()

    d_fast = classify_prompt_tier("halo apa kabar")
    assert d_fast.tier == "fast"
    assert pick_routed_model(models, d_fast, cfg).id == "deepseek-flash"

    d_code = classify_prompt_tier("Tolong debug error FastAPI SQL endpoint ini")
    assert d_code.tier == "code"
    assert pick_routed_model(models, d_code, cfg).id == "qwen3-coder:30b"

    d_reason = classify_prompt_tier(
        "Bandingkan arsitektur microservice vs monolith untuk scalability jangka panjang"
    )
    assert d_reason.tier == "reasoning"
    assert pick_routed_model(models, d_reason, cfg).id == "deepseek-v4-pro"

    d_vision = classify_prompt_tier("Apa isi gambar ini?", has_images=True)
    assert d_vision.tier == "vision"
    assert pick_routed_model(models, d_vision, cfg).id == "deepseek-vision-exp"

    # Admin override takes precedence
    override_cfg = RouterSettings(fast_model="deepseek-v4-pro")
    assert pick_routed_model(models, d_fast, override_cfg).id == "deepseek-v4-pro"


def test_semantic_cache_tool_cache_context_cache_and_cost_math() -> None:
    sc = SemanticCache(max_entries=16, threshold=0.82)
    sc.put(
        "deepseek-v4-pro",
        "medium",
        "Bagaimana cara mengoptimalkan query PostgreSQL agar berjalan lebih cepat?",
        "Gunakan EXPLAIN ANALYZE dan index B-Tree pada kolom filter utama.",
        300,
        120,
        ttl_sec=600,
    )
    hit, score = sc.lookup(
        "deepseek-v4-pro",
        "medium",
        "Bagaimana cara optimalkan query PostgreSQL supaya berjalan lebih cepat?",
    )
    assert hit is not None
    assert score >= 0.82
    assert "EXPLAIN ANALYZE" in hit.content

    miss_unrelated, _ = sc.lookup(
        "deepseek-v4-pro",
        "medium",
        "Buatkan resep nasi goreng kampung pedas untuk 2 porsi",
    )
    assert miss_unrelated is None

    # ToolResultCache only caches allowlisted read-only tools
    tc = ToolResultCache(max_entries=16)
    assert "audit_web_target" in tc.CACHEABLE_TOOLS
    assert "validate_sql_schema" in tc.CACHEABLE_TOOLS
    assert "delete_user_record" not in tc.CACHEABLE_TOOLS
    assert "create_deployment" not in tc.CACHEABLE_TOOLS
    tkey = tc.build_key(
        "devsecops", "audit_web_target", {"target_url": "https://conduplex.my.id"}
    )
    tc.put(tkey, '{"ok":true}', ttl_sec=300)
    assert tc.get(tkey) == '{"ok":true}'
    assert tc.hits == 1

    # Context summary reuse
    turns = [
        ChatTurn(role="user", content=f"Turn panjang ke-{i} " + ("kata " * 110))
        for i in range(6)
    ]
    b1 = fit_context_budget(
        turns,
        context_limit=560,
        max_output=100,
        margin=32,
        system_prompt="System",
        model_id="m1",
    )
    assert b1.dropped_turns > 0
    assert b1.summarized is True
    assert b1.summary_text is not None
    b2 = fit_context_budget(
        turns,
        context_limit=560,
        max_output=100,
        margin=32,
        system_prompt="System",
        model_id="m1",
        cached_summary=b1.summary_text,
    )
    assert b2.summary_text == b1.summary_text

    # Cost calculation with provider prompt cache discount
    priced_model = ModelConfig(
        id="deepseek-v4-pro",
        display_name="DeepSeek V4 Pro",
        base_url="http://mock.local/v1",
        price_input_per_1m=1.0,
        price_cached_per_1m=0.1,
        price_output_per_1m=2.0,
    )
    # 1000 in (800 cached + 200 uncached) + 500 out
    # = (200*1.0 + 800*0.1 + 500*2.0) / 1_000_000 = 1280 / 1_000_000 = 0.00128
    cost = calculate_cost_usd(priced_model, tokens_in=1000, cached_tokens=800, tokens_out=500)
    assert abs(cost - 0.00128) < 1e-8


@pytest.mark.asyncio
async def test_wave1_end_to_end_router_fallback_semantic_cache_and_cost_cap(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()
    semantic_cache.clear()
    tool_result_cache.clear()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.com")
    get_settings.cache_clear()

    async with db_session_factory() as db_session:
        db_session.add_all(
            [
                ModelConfig(
                    id="deepseek-flash",
                    display_name="DeepSeek Flash",
                    base_url="http://mock.local/v1",
                    context_limit=16384,
                    max_output=2048,
                    price_input_per_1m=0.5,
                    price_cached_per_1m=0.05,
                    price_output_per_1m=1.0,
                    enabled=True,
                ),
                ModelConfig(
                    id="qwen3-coder:30b",
                    display_name="Qwen3 Coder",
                    base_url="http://mock.local/v1",
                    context_limit=16384,
                    max_output=2048,
                    price_input_per_1m=10.0,
                    price_cached_per_1m=1.0,
                    price_output_per_1m=20.0,
                    enabled=True,
                ),
                ModelConfig(
                    id="glm-5.2",
                    display_name="GLM 5.2",
                    base_url="http://mock.local/v1",
                    context_limit=16384,
                    max_output=2048,
                    price_input_per_1m=1.0,
                    price_cached_per_1m=0.1,
                    price_output_per_1m=2.0,
                    enabled=True,
                ),
            ]
        )
        await db_session.commit()

    spy = _RoutingSpyProvider(cached_tokens=600)
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        signup = await client.post(
            "/auth/signup",
            json={
                "email": "admin@example.com",
                "password": "StrongPassword123!",
                "display_name": "Admin",
            },
        )
        assert signup.status_code == 201
        csrf = signup.json()["csrf_token"]
        user_id = signup.json()["user"]["id"]

        # 1. Admin router config CRUD
        r_cfg = await client.patch(
            "/admin/router",
            json={
                "fast_model": "deepseek-flash",
                "code_model": "qwen3-coder:30b",
                "fallback_models": ["glm-5.2"],
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["code_model"] == "qwen3-coder:30b"
        assert r_cfg.json()["fallback_models"] == ["glm-5.2"]

        # 2. Smart Router ("auto") via /v1/chat/completions + Semantic Cache hit
        key_resp = await client.post(
            "/api-keys", json={"name": "router-key"}, headers={"X-CSRF-Token": csrf}
        )
        raw_key = key_resp.json()["raw_key"]

        v1_code = await client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Tolong jelaskan cara optimasi query SQL PostgreSQL agar cepat"
                        ),
                    }
                ],
            },
            headers={"Authorization": f"Bearer {raw_key}"},
        )
        assert v1_code.status_code == 200
        assert v1_code.headers["x-harness-model"] == "qwen3-coder:30b"
        assert v1_code.headers["x-harness-route-tier"] == "code"
        assert v1_code.headers["x-harness-cache"] == "MISS"
        assert len(spy.calls) == 1

        # Slightly rephrased coding query -> Semantic Cache HIT (0 upstream calls!)
        v1_sem = await client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Tolong jelaskan cara optimasi query SQL PostgreSQL supaya cepat"
                        ),
                    }
                ],
            },
            headers={"Authorization": f"Bearer {raw_key}"},
        )
        assert v1_sem.status_code == 200
        assert v1_sem.headers["x-harness-cache"] == "HIT"
        assert v1_sem.headers["x-harness-cache-layer"] == "semantic"
        assert len(spy.calls) == 1

        # 3. Automatic fallback chain on web chat when primary model fails before delta
        spy.fail_models.add("qwen3-coder:30b")
        conv = await client.post(
            "/conversations",
            json={"title": "Fallback Test", "model_id": "auto"},
            headers={"X-CSRF-Token": csrf},
        )
        conv_id = conv.json()["id"]
        fb_res = await client.post(
            f"/conversations/{conv_id}/chat",
            json={
                "content": "Refactor fungsi Python ini untuk menangani retry HTTP timeout",
                "model_id": "auto",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert fb_res.status_code == 200
        assert '"fallback_from": "qwen3-coder:30b"' in fb_res.text
        assert "Reply from glm-5.2" in fb_res.text

        # 4. Usage & Cost Intelligence reflects cached_tokens + discounted USD cost
        usage_me = await client.get("/usage/me")
        assert usage_me.status_code == 200
        u_json = usage_me.json()
        assert u_json["total_cached_tokens"] >= 1200
        assert u_json["total_cost_usd"] > 0.0
        assert u_json["total_tokens_saved"] > 0

        admin_usage = await client.get("/admin/usage")
        assert admin_usage.status_code == 200
        assert admin_usage.json()["total_cost_usd"] > 0.0

        # 5. Daily cost limit enforcement -> 429 once exceeded
        cap_patch = await client.patch(
            f"/admin/users/{user_id}",
            json={"daily_cost_limit_usd": 0.0001},
            headers={"X-CSRF-Token": csrf},
        )
        assert cap_patch.status_code == 200
        blocked = await client.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Halo lagi", "model_id": "deepseek-flash"},
            headers={"X-CSRF-Token": csrf},
        )
        assert blocked.status_code == 429
        detail_low = blocked.json()["detail"].lower()
        assert "budget" in detail_low or "biaya" in detail_low or "cost" in detail_low

        # Verify conversation exists in DB cleanly with context_summary columns
        async with db_session_factory() as check_db:
            row = await check_db.scalar(
                select(Conversation).where(Conversation.id == uuid.UUID(conv_id))
            )
            assert row is not None
            assert row.context_summary_upto_count == 0


def test_provider_parses_in_stream_errors_and_non_sse_json() -> None:
    err_evs = _parse_chunk('{"error":{"message":"Upstream gateway timeout (504)"}}')
    assert len(err_evs) == 1
    assert isinstance(err_evs[0], ErrorEvent)
    assert "timeout" in err_evs[0].message.lower()

    non_sse_evs = _parse_chunk(
        '{"choices":[{"message":{"content":"Halo dari respons JSON biasa"}}]}'
    )
    assert any(
        isinstance(e, DeltaEvent) and "JSON biasa" in e.content for e in non_sse_evs
    )


def test_auto_fallback_chain_prefers_healthy_cross_host_backups() -> None:
    model_health.reset()
    primary = ModelConfig(
        id="qwen3-coder:30b",
        display_name="Qwen3",
        base_url="https://ai.local.my.id/v1",
        concurrency_limit=1,
        enabled=True,
    )
    broken = ModelConfig(
        id="deepseek-broken",
        display_name="DeepSeek Broken",
        base_url="https://buatsimpel.id/v1",
        concurrency_limit=2,
        enabled=True,
    )
    healthy = ModelConfig(
        id="glm-5.2",
        display_name="GLM 5.2",
        base_url="https://buatsimpel.id/v1",
        concurrency_limit=4,
        enabled=True,
    )
    model_health.record_failure("deepseek-broken", "timeout")
    model_health.record_success("glm-5.2", 800)

    chain = build_fallback_chain(
        primary,
        [primary, broken, healthy],
        RouterSettings(auto_fallback=True),
    )
    assert [m.id for m in chain] == ["qwen3-coder:30b", "glm-5.2"]
    model_health.reset()


@pytest.mark.asyncio
async def test_busy_queue_auto_spillover_to_idle_stable_model(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()
    semantic_cache.clear()
    model_health.reset()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.com")
    get_settings.cache_clear()

    async with db_session_factory() as db_session:
        db_session.add_all(
            [
                ModelConfig(
                    id="qwen3-coder:30b",
                    display_name="Qwen3 Coder",
                    base_url="https://ai.local.my.id/v1",
                    context_limit=16384,
                    max_output=2048,
                    concurrency_limit=1,
                    enabled=True,
                ),
                ModelConfig(
                    id="glm-5.2",
                    display_name="GLM 5.2",
                    base_url="https://buatsimpel.id/v1",
                    context_limit=16384,
                    max_output=2048,
                    concurrency_limit=4,
                    enabled=True,
                ),
            ]
        )
        await db_session.commit()

    spy = _RoutingSpyProvider()
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    # Hold the only slot on qwen3-coder:30b so it is busy
    busy_ticket = model_queue.enqueue("qwen3-coder:30b", 1)
    assert busy_ticket.granted is True
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            su = await client.post(
                "/auth/signup",
                json={
                    "email": "admin@example.com",
                    "password": "StrongPassword123!",
                    "display_name": "Admin",
                },
            )
            csrf = su.json()["csrf_token"]
            conv = await client.post(
                "/conversations",
                json={"title": "Spillover"},
                headers={"X-CSRF-Token": csrf},
            )
            res = await client.post(
                f"/conversations/{conv.json()['id']}/chat",
                json={
                    "content": "Buatkan controller CRUD CodeIgniter 4",
                    "model_id": "qwen3-coder:30b",
                },
                headers={"X-CSRF-Token": csrf},
            )
            assert res.status_code == 200
            assert '"fallback_from": "qwen3-coder:30b"' in res.text
            assert '"fallback_reason": "antrean penuh"' in res.text
            assert "Reply from glm-5.2" in res.text
            assert spy.calls == ["glm-5.2"]
    finally:
        busy_ticket.release()
        model_health.reset()
