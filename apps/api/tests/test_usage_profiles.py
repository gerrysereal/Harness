from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import chat_capacity_slot
from app.models import UsageLog, User
from app.routes import usage
from tests.test_security_regression import FixtureProvider, account, protected_app  # noqa: F401


async def test_usage_profiles_full_day_account_scope_and_reset(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, provider = protected_app
    start = datetime(2026, 12, 29, tzinfo=UTC)

    class Clock(datetime):
        current = start + timedelta(hours=1)

        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return cls.current if tz else cls.current.replace(tzinfo=None)

    monkeypatch.setattr(usage, "datetime", Clock)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as a,
        httpx.AsyncClient(transport=transport, base_url="http://test") as b,
    ):
        headers = await account(a, "profile-a")
        await account(b, "profile-b")
        async with db_session_factory() as db:
            users = {u.email: u.id for u in (await db.scalars(select(User))).all()}
            uid, other = users["profile-a@example.invalid"], users["profile-b@example.invalid"]

            def row(**kw: Any) -> UsageLog:
                fields = dict(
                    user_id=uid, model_id="fixture", source="api", api_profile="standard",
                    status="ok", usage_kind="reported", tokens_in=10, tokens_out=2,
                    cached_tokens=3, cost_usd=0.00001, latency_ms=10, created_at=start,
                )
                fields.update(kw)
                return UsageLog(**fields)

            db.add_all([row() for _ in range(32)])
            db.add_all([
                row(api_profile="compact", usage_kind="mixed", tokens_in=20, tokens_out=5,
                    cached_tokens=4, context_saved_estimate=8, latency_ms=20),
                row(api_profile="compact", status="error", usage_kind="estimated",
                    tokens_in=30, tokens_out=1, cached_tokens=0, context_saved_estimate=5,
                    upstream_status=200, error_code="upstream_stream_error"),
                row(api_profile="compact", status="retry_blocked", usage_kind="rejected",
                    tokens_in=0, tokens_out=0, cached_tokens=0, cost_usd=0,
                    context_saved_estimate=10, error_code="retry_cooldown"),
                row(api_profile="compact", status="rejected", usage_kind="rejected",
                    tokens_in=0, tokens_out=0, cached_tokens=0, cost_usd=0,
                    context_saved_estimate=7, error_code="budget_estimate_exceeded"),
                row(api_profile="compact", status="rejected", usage_kind="rejected",
                    tokens_in=0, tokens_out=0, cached_tokens=0, cost_usd=0,
                    error_code="upstream_http", upstream_status=429),
                row(api_profile="compact", status="rejected", usage_kind="rejected",
                    tokens_in=0, tokens_out=0, cached_tokens=0, cost_usd=0,
                    error_code="upstream_connection"),
                row(api_profile="compact", status="cache_hit", usage_kind="cache",
                    tokens_in=0, tokens_out=0, cached_tokens=0, cost_usd=0, tokens_saved=55),
                row(api_profile="passthrough"),
                row(api_profile=None, usage_kind=None),
                row(api_profile="future-profile", usage_kind=None, status="cancelled"),
                row(source="web", api_profile=None, tokens_in=100, tokens_out=10),
                row(created_at=start - timedelta(seconds=1), tokens_in=500, tokens_out=10),
                row(created_at=start + timedelta(days=1), tokens_in=600, tokens_out=10),
                row(user_id=other, tokens_in=999, tokens_out=100),
            ])
            await db.commit()

        # This 429 occurs before recording. It must not inflate logged requests.
        async with chat_capacity_slot(uid):
            blocked = await a.post(
                "/v1/chat/completions", headers=headers,
                json={"model": "fixture", "messages": [{"role": "user", "content": "fixture"}]},
            )
            assert blocked.status_code == 429
        res = await a.get("/usage/me")
        assert res.status_code == 200, res.text
        assert res.headers["Cache-Control"] == "private, no-store"
        body = res.json()
        profiles = {r["profile"]: r for r in body["today_by_profile"]}
        assert list(profiles) == ["standard", "compact", "passthrough", "unknown"]
        assert len(body["recent"]) == 30
        assert profiles["standard"]["requests"] == 32
        assert profiles["standard"]["tokens_in"] == 320
        compact = profiles["compact"]
        assert compact["requests"] == 7
        assert compact["tokens_in"] + compact["tokens_out"] == 56
        assert compact["outcomes"] == {
            "ok": {"requests": 1, "tokens": 25},
            "error": {"requests": 1, "tokens": 31},
            "retry_blocked": {"requests": 1, "tokens": 0},
            "local_rejected": {"requests": 1, "tokens": 0},
            "upstream_rejected": {"requests": 1, "tokens": 0},
            "rejected": {"requests": 1, "tokens": 0},
            "cache_hit": {"requests": 1, "tokens": 0},
        }
        assert compact["usage_kind_tokens"] == {
            "mixed": 25, "estimated": 31, "rejected": 0, "cache": 0,
        }
        assert compact["cached_tokens"] == 4
        assert compact["cache_hit_saved_estimate"] == 55
        assert compact["context_saved_estimate"] == 8
        assert compact["context_other_estimate"] == 22
        assert profiles["unknown"]["requests"] == 2
        assert profiles["unknown"]["usage_kind_tokens"] == {"unknown": 24}
        assert profiles["unknown"]["outcomes"]["cancelled"]["tokens"] == 12
        api_total = sum(p["tokens_in"] + p["tokens_out"] for p in profiles.values())
        assert api_total == 476
        assert body["today_tokens_used"] == api_total + 110
        assert sum(body["today_usage_kind_tokens"].values()) == body["today_tokens_used"]
        assert sum(m["requests"] for m in body["today_by_model"]) == 43
        assert body["today_by_model"][0]["avg_latency_ms"] == 10
        assert body["today_cost_usd"] == 0.00038
        assert body["quota_window_start"] == "2026-12-29T00:00:00Z"
        assert body["quota_window_end"] == "2026-12-30T00:00:00Z"

        other_body = (await b.get("/usage/me")).json()
        assert other_body["today_tokens_used"] == 1099
        assert other_body["today_by_profile"][0]["requests"] == 1

        # Roll over without a provider request; recent spans all recorded days.
        Clock.current = start - timedelta(seconds=1)
        before = (await a.get("/usage/me")).json()
        assert before["today_tokens_used"] == 510
        assert before["quota_window_end"] == "2026-12-29T00:00:00Z"
        Clock.current = start + timedelta(days=2)
        empty = (await a.get("/usage/me")).json()
        assert empty["today_tokens_used"] == 0
        assert empty["today_by_profile"] == []
        assert empty["today_by_model"] == []
        assert len(empty["recent"]) == 30
        assert not provider.calls
