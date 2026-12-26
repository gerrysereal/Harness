"""Offline API USD admission and zero-cost transparency regressions."""

from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import estimate_api_cost_usd
from app.models import ModelConfig, User
from tests.test_security_regression import FixtureProvider, account, protected_app  # noqa: F401


def test_cost_projection_uses_margin_and_no_cache_discount() -> None:
    model = ModelConfig(
        id="fixture",
        display_name="fixture",
        base_url="https://fixture.invalid/v1",
        price_input_per_1m=1.0,
        price_cached_per_1m=0.1,
        price_output_per_1m=2.0,
    )
    assert estimate_api_cost_usd(model, 1000, 500, margin_tokens=100) == Decimal("0.0021")
    model.price_cached_per_1m = 3.0
    assert estimate_api_cost_usd(model, 1000, 500, margin_tokens=100) == Decimal("0.0043")
    model.price_output_per_1m = 0.0
    assert estimate_api_cost_usd(model, 1000, 500) is None
    model.price_output_per_1m = 0.000001
    model.price_input_per_1m = 0.000001
    model.price_cached_per_1m = 0.0
    assert estimate_api_cost_usd(model, 1, 1) == Decimal("0.00000001")


async def configure(
    factory: async_sessionmaker[AsyncSession],
    name: str,
    budget: float,
    *,
    priced: bool = True,
    token_quota: int | None = None,
) -> None:
    async with factory() as db:
        user = await db.scalar(select(User).where(User.email == f"{name}@example.invalid"))
        model = await db.get(ModelConfig, "fixture")
        assert user and model
        user.daily_cost_limit_usd = budget
        if token_quota is not None:
            user.daily_token_quota = token_quota
        if priced:
            model.price_input_per_1m = 1.0
            model.price_output_per_1m = 2.0
            model.price_cached_per_1m = 0.1
        await db.commit()


def body(content: str, *, stream: bool = False, max_tokens: int = 128) -> dict[str, Any]:
    return {
        "model": "fixture",
        "messages": [{"role": "user", "content": content}],
        "stream": stream,
        "max_tokens": max_tokens,
    }


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("suffix", ["", "/compact"])
async def test_budget_rejects_before_provider_even_for_streaming(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
    stream: bool,
    suffix: str,
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "budget-fixture")
        await configure(db_session_factory, "budget-fixture", 0.00001)
        response = await client.post(
            f"/v1{suffix}/chat/completions", headers=headers, json=body("fixture", stream=stream)
        )
        assert response.status_code == 429 and not spy.calls
        assert response.headers["X-Harness-Error-Code"] == "budget_estimate_exceeded"
        assert response.headers["X-Harness-Pricing-Status"] == "configured"
        assert Decimal(response.headers["X-Harness-Estimated-Cost-USD"]) > Decimal("0.00001")
        rows = (await client.get("/users/me/export")).json()["usage"]
        assert len(rows) == 1
        row = rows[0]
        assert row["error_code"] == "budget_estimate_exceeded"
        assert row["status"] == row["usage_kind"] == "rejected"
        assert row["request_id"] == response.headers["X-Harness-Request-ID"]
        assert row["upstream_status"] is None
        assert row["tokens_in"] == row["tokens_out"] == row["cost_usd"] == 0


async def test_unpriced_model_rejects_only_usd_limited_account_and_reports_zero_cost(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "unpriced-fixture")
        await configure(db_session_factory, "unpriced-fixture", 1.0, priced=False)
        p = body("fixture")
        response = await client.post("/v1/chat/completions", headers=headers, json=p)
        assert response.status_code == 400 and not spy.calls
        assert response.headers["X-Harness-Error-Code"] == "budget_price_unconfigured"
        assert response.headers["X-Harness-Pricing-Status"] == "unconfigured"
        assert "X-Harness-Estimated-Cost-USD" not in response.headers
        await configure(db_session_factory, "unpriced-fixture", 0.0, priced=False)
        allowed = await client.post("/v1/chat/completions", headers=headers, json=p)
        assert allowed.status_code == 200 and len(spy.calls) == 1
        assert allowed.headers["X-Harness-Pricing-Status"] == "unconfigured"
        usage = (await client.get("/usage/me")).json()
        assert usage["today_tokens_used"] == 16
        assert usage["today_zero_cost_tokens"] == usage["total_zero_cost_tokens"] == 16
        assert usage["today_cost_usd"] == 0
        # Setting prices later must not silently reprice or relabel history.
        await configure(db_session_factory, "unpriced-fixture", 1.0)
        priced = await client.post(
            "/v1/compact/chat/completions", headers=headers, json=body("next fixture")
        )
        assert priced.status_code == 200 and len(spy.calls) == 2
        usage = (await client.get("/usage/me")).json()
        assert usage["today_tokens_used"] == 32
        assert usage["today_zero_cost_tokens"] == usage["total_zero_cost_tokens"] == 16
        assert usage["today_cost_usd"] > 0


async def test_priced_request_preserves_usage_cache_hit_and_exhausted_budget(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "priced-fixture")
        await configure(db_session_factory, "priced-fixture", 1.0)
        p = body("fixture one", max_tokens=32)
        first = await client.post("/v1/chat/completions", headers=headers, json=p)
        assert first.status_code == 200 and len(spy.calls) == 1
        assert first.headers["X-Harness-Pricing-Status"] == "configured"
        actual = Decimal("0.00002")  # 12 reported input at $1, 4 output at $2 per million.
        assert Decimal(first.headers["X-Harness-Estimated-Cost-USD"]) > actual
        usage = (await client.get("/usage/me")).json()
        assert Decimal(str(usage["today_cost_usd"])) == actual
        assert usage["today_zero_cost_tokens"] == 0
        # Exact cache still works: no upstream cost, even if the USD budget is exhausted.
        await configure(db_session_factory, "priced-fixture", float(actual))
        replay = await client.post("/v1/chat/completions", headers=headers, json=p)
        assert replay.status_code == 200 and replay.headers["X-Harness-Cache"] == "HIT"
        assert len(spy.calls) == 1
        blocked = await client.post(
            "/v1/compact/chat/completions", headers=headers, json=body("new fixture")
        )
        assert blocked.status_code == 429 and len(spy.calls) == 1
        assert blocked.headers["X-Harness-Error-Code"] == "budget_exhausted"
        usage = (await client.get("/usage/me")).json()
        assert usage["today_tokens_used"] == 16
        assert Decimal(str(usage["today_cost_usd"])) == actual
        assert usage["today_zero_cost_tokens"] == 0


async def test_budget_projection_uses_final_token_cap_and_remaining_cost(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "capped-fixture")
        # Only about 50 output tokens fit the token quota. The 128 requested
        # output would exceed the USD cap, but the final admitted output fits.
        await configure(db_session_factory, "capped-fixture", 0.0004, token_quota=50)
        first = await client.post(
            "/v1/compact/chat/completions", headers=headers, json=body("fixture")
        )
        assert first.status_code == 200 and len(spy.calls) == 1
        assert int(first.headers["X-Harness-Max-Output"]) < 50
        assert Decimal(first.headers["X-Harness-Estimated-Cost-USD"]) < Decimal("0.0004")
        # Actual charged tokens are counted; an otherwise affordable projection
        # can exceed the remaining amount, even though spent < limit.
        await configure(db_session_factory, "capped-fixture", 0.0003, token_quota=500)
        blocked = await client.post(
            "/v1/compact/chat/completions", headers=headers, json=body("fixture two", max_tokens=10)
        )
        assert blocked.status_code == 429 and len(spy.calls) == 1
        assert blocked.headers["X-Harness-Error-Code"] == "budget_estimate_exceeded"


async def test_tiny_positive_cost_survives_usage_summary(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "tiny-fixture")
        async with db_session_factory() as db:
            model = await db.get(ModelConfig, "fixture")
            assert model is not None
            model.price_input_per_1m = 0.001
            model.price_output_per_1m = 0.002
            await db.commit()
        response = await client.post(
            "/v1/compact/chat/completions", headers=headers, json=body("tiny fixture")
        )
        assert response.status_code == 200 and len(spy.calls) == 1
        usage = (await client.get("/usage/me")).json()
        assert Decimal(str(usage["today_cost_usd"])) == Decimal("0.00000002")
        assert Decimal(str(usage["total_cost_usd"])) == Decimal("0.00000002")
        assert usage["total_zero_cost_tokens"] == 0
