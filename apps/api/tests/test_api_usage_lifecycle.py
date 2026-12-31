"""Offline regression for a long provider request and closed database connection."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import InterfaceError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.budget import ChatTurn
from app.chat.optimizer import response_cache
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.db import get_db
from app.models import ModelConfig, UsageLog
from app.routes import openai_v1
from tests.test_security_regression import (
    FixtureProvider,
    account,
    protected_app,  # noqa: F401
)


@pytest.mark.parametrize("stream", [False, True])
async def test_provider_wait_releases_db_and_uses_new_session(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    stream: bool,
) -> None:
    app, _ = protected_app
    request_sessions: list[AsyncSession] = []
    usage_sessions: list[AsyncSession] = []
    original = openai_v1.record_usage
    calls = 0

    async def session_override() -> AsyncIterator[AsyncSession]:
        async with db_session_factory() as db:
            request_sessions.append(db)
            yield db

    async def record(db: AsyncSession, **values: Any) -> UsageLog:
        usage_sessions.append(db)
        assert db is not request_sessions[-1]
        return await original(db, **values)

    class Provider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            nonlocal calls
            calls += 1
            # This would be an idle open transaction in the old gateway.
            assert not request_sessions[-1].in_transaction()
            yield DeltaEvent("fixture answer")
            # Still no transaction during the provider stream.
            assert not request_sessions[-1].in_transaction()
            yield DoneEvent(prompt_tokens=3185, completion_tokens=3173, cached_tokens=14)

    app.dependency_overrides[get_db] = session_override
    app.dependency_overrides[get_chat_provider] = lambda: Provider()
    monkeypatch.setattr(openai_v1, "record_usage", record)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "lifecycle")
        response = await client.post(
            "/v1/chat/completions", headers=headers,
            json={
                "model": "fixture", "stream": stream,
                "messages": [{"role": "user", "content": "lifecycle fixture"}],
            },
        )
        assert response.status_code == 200
        assert "fixture answer" in response.text
        if stream:
            assert "[DONE]" in response.text
    assert calls == 1 and len(usage_sessions) == 1
    assert not usage_sessions[0].in_transaction()
    async with db_session_factory() as db:
        row = (await db.scalars(select(UsageLog))).one()
        assert row.request_id == response.headers["X-Harness-Request-ID"]
        assert (row.tokens_in, row.tokens_out, row.cached_tokens) == (3185, 3173, 14)
        assert row.status == "ok"


@pytest.mark.parametrize("stream", [False, True])
async def test_accounting_failure_is_explicit_and_never_retries_provider(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stream: bool,
) -> None:
    app, spy = protected_app
    writes = 0

    async def fail(_db: AsyncSession, **_values: Any) -> UsageLog:
        nonlocal writes
        writes += 1
        raise InterfaceError("PRIVATE_SQL", {"secret": "PRIVATE_PARAMS"}, Exception("closed"))

    monkeypatch.setattr(openai_v1, "record_usage", fail)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "accounting-failed")
        payload = {
            "model": "fixture", "stream": stream,
            "messages": [{"role": "user", "content": "accounting fixture"}],
        }
        response = await client.post("/v1/chat/completions", headers=headers, json=payload)
        assert response.status_code == (200 if stream else 503)
        if stream:
            assert "usage_persist_failed" in response.text
            assert "[DONE]" not in response.text
        else:
            assert response.headers["X-Harness-Error-Code"] == "usage_persist_failed"
        assert len(spy.calls) == writes == 1
        assert response.headers["X-Harness-Request-ID"] in caplog.text
        assert "PRIVATE_SQL" not in caplog.text + response.text
        assert "PRIVATE_PARAMS" not in caplog.text + response.text
        # A failed accounting attempt cannot publish an unaccounted cache entry.
        assert response.headers.get("X-Harness-Cache") != "HIT"
        assert response_cache.stats()["entries"] == 0
        summary = (await client.get("/usage/me")).json()
        alerts = summary["gateway_diagnostics"]
        assert summary["today_tokens_used"] == 0
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert["kind"] == "accounting_uncertain"
        assert alert["request_id"] == response.headers["X-Harness-Request-ID"]
        assert (alert["tokens_in"], alert["tokens_out"], alert["cached_tokens"]) == (12, 4, 0)
        assert alert["usage_kind"] == "reported"
        assert "PRIVATE_SQL" not in str(alerts)
        assert "PRIVATE_PARAMS" not in str(alerts)
    async with db_session_factory() as db:
        assert not (await db.scalars(select(UsageLog))).all()
