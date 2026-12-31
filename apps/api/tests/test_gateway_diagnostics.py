from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.diagnostics import clear_user_diagnostics, recent_diagnostics
from app.capacity.limits import chat_capacity_slot
from app.models import ModelConfig, User
from tests.test_security_regression import FixtureProvider, account, protected_app  # noqa: F401


async def test_local_rejections_are_private_and_do_not_inflate_usage(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app, provider = protected_app
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as a,
        httpx.AsyncClient(transport=transport, base_url="http://test") as b,
    ):
        ha = await account(a, "diag-a")
        await account(b, "diag-b")
        async with db_session_factory() as db:
            uid = (await db.scalars(
                select(User).where(User.email == "diag-a@example.invalid")
            )).one().id
            model = (await db.scalars(select(ModelConfig).where(ModelConfig.id == "fixture"))).one()
            model.context_limit = 512
            await db.commit()
        missing = await a.post(
            "/v1/chat/completions", headers=ha,
            json={"model": "private-model-input", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert missing.status_code == 404
        assert missing.headers["X-Harness-Error-Code"] == "model_unavailable"
        context = await a.post(
            "/v1/compact/chat/completions", headers=ha,
            json={
                "model": "fixture",
                "messages": [{"role": "user", "content": "private-message " * 500}],
            },
        )
        assert context.status_code == 400, context.text
        assert context.headers["X-Harness-Error-Code"] == "context_limit"
        async with chat_capacity_slot(uid):
            blocked = await a.post(
                "/v1/chat/completions", headers=ha,
                json={"model": "fixture", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert blocked.status_code == 429
            assert blocked.headers["Retry-After"] == "1"
            assert blocked.headers["X-Harness-Error-Code"] == "concurrency_busy"
        summary = (await a.get("/usage/me")).json()
        events = summary["gateway_diagnostics"]
        assert summary["total_requests"] == summary["today_tokens_used"] == 0
        assert {e["code"] for e in events} == {
            "model_unavailable", "context_limit", "concurrency_busy",
        }
        assert {e["request_id"] for e in events} == {
            r.headers["X-Harness-Request-ID"] for r in (missing, context, blocked)
        }
        assert all(
            e["kind"] == "local_rejection" and e["tokens_in"] == e["tokens_out"] == 0
            for e in events
        )
        assert "private-model-input" not in str(events)
        assert "private-message" not in str(events)
        exported = (await a.get("/users/me/export")).json()
        assert exported["gateway_diagnostics"] == events
        assert not exported["usage"]
        assert (await b.get("/usage/me")).json()["gateway_diagnostics"] == []
        assert not provider.calls
        clear_user_diagnostics(uid)
        assert recent_diagnostics(uid) == []


def test_diagnostics_buffers_are_bounded_and_separate() -> None:
    import uuid

    from fastapi import HTTPException, Request

    from app.capacity.diagnostics import record_accounting_failure, record_local_rejection

    uid = uuid.uuid4()
    other = uuid.uuid4()
    record_accounting_failure(
        user_id=uid, request_id="chatcmpl-fixture", route="standard",
        tokens_in=100, tokens_out=10, cached_tokens=4, usage_kind="reported",
    )
    request = Request({"type": "http", "path": "/v1/chat/completions", "headers": []})
    try:
        for _ in range(150):
            record_local_rejection(
                request, uid, HTTPException(429, "Another chat request is still running")
            )
        entries = recent_diagnostics(uid)
        assert len(entries) == 21
        assert sum(e.kind == "accounting_uncertain" for e in entries) == 1
        assert recent_diagnostics(other) == []
        unclassified = HTTPException(400, "private unknown error")
        record_local_rejection(request, uid, unclassified)
        assert not unclassified.headers
    finally:
        clear_user_diagnostics(uid)
