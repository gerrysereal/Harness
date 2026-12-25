"""Retry guard regression tests; no network or provider costs."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.retry_guard import RetryGuard, request_fingerprint
from app.chat.budget import ChatTurn
from app.chat.provider import DeltaEvent, DoneEvent, ErrorEvent, StreamEvent, _parse_chunk
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.models import ModelConfig, UsageLog
from app.routes import openai_v1
from tests.test_security_regression import (
    FixtureProvider,
    account,
    protected_app,  # noqa: F401
)


def test_retry_guard_ttl_and_size() -> None:
    now = [0.0]
    guard = RetryGuard(max_entries=2, clock=lambda: now[0])
    first = request_fingerprint("a", "fixture")
    second = request_fingerprint("b", "fixture")
    third = request_fingerprint("a", "different")
    assert len({first, second, third}) == 3
    guard.mark(first, 4)
    now[0] = 1.4
    assert guard.remaining(first) == 3
    guard.mark(second, 4)
    guard.mark(third, 4)
    assert guard.remaining(first) == 0  # bounded eviction
    assert guard.remaining(third) == 4
    now[0] = 5.4
    assert guard.remaining(third) == 0
    guard.mark(first, 0)
    assert guard.remaining(first) == 0


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ({"code": 429, "message": "fixture"}, "upstream_stream_rate_limit"),
        ({"type": "overloaded_error"}, "upstream_stream_overloaded"),
        ({"code": "context_length_exceeded"}, "upstream_stream_context_limit"),
        ({"code": "insufficient_quota"}, "upstream_stream_quota"),
        ({"code": "PRIVATE_VENDOR_VALUE", "type": "PRIVATE"}, "upstream_stream_error"),
        ("arbitrary string", "upstream_stream_error"),
    ],
)
def test_structured_error_codes_are_allowlisted(error: Any, expected: str) -> None:
    events = _parse_chunk(json.dumps({"error": error}))
    failure = events[-1]
    assert isinstance(failure, ErrorEvent)
    assert failure.code == expected
    assert failure.upstream_status == 200
    assert not failure.upstream_rejected  # HTTP 200 envelope is not proof of zero cost.


@pytest.mark.parametrize("stream", [False, True])
async def test_retry_backoff_scoped_and_no_provider_charge(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    stream: bool,
) -> None:
    app, _ = protected_app
    now = [100.0]
    monkeypatch.setattr(openai_v1, "api_retry_guard", RetryGuard(clock=lambda: now[0]))
    monkeypatch.setattr(get_settings(), "api_error_retry_cooldown_sec", 4)
    calls: list[list[ChatTurn]] = []

    class Provider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            calls.append(messages)
            if len(calls) == 1:
                yield ErrorEvent(
                    "synthetic failure",
                    code="upstream_stream_rate_limit",
                    upstream_status=200,
                )
            else:
                yield DeltaEvent("OK")
                yield DoneEvent(prompt_tokens=8, completion_tokens=2, finish_reason="stop")

    app.dependency_overrides[get_chat_provider] = lambda: Provider()
    transport = httpx.ASGITransport(app=app)
    body = {
        "model": "fixture",
        "stream": stream,
        "temperature": 0.8,
        "messages": [{"role": "user", "content": "same task"}],
    }
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as a,
        httpx.AsyncClient(transport=transport, base_url="http://test") as b,
    ):
        ha, hb = await account(a, "retry-a"), await account(b, "retry-b")
        route = "/v1/chat/completions"
        failed = await a.post(route, json=body, headers=ha)
        assert failed.status_code == (200 if stream else 502)
        assert len(calls) == 1
        # Same body with different downstream framing is still the same upstream request.
        blocked = await a.post(route, json={**body, "stream": not stream}, headers=ha)
        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == "4"
        assert blocked.headers["X-Harness-Error-Code"] == "retry_cooldown"
        assert len(calls) == 1
        different = {**body, "messages": [{"role": "user", "content": "different task"}]}
        assert (await a.post(route, json=different, headers=ha)).status_code == 200
        assert (await b.post(route, json=body, headers=hb)).status_code == 200
        assert (
            await a.post("/v1/compact/chat/completions", json=body, headers=ha)
        ).status_code == 200
        assert len(calls) == 4
        now[0] += 3
        still_blocked = await a.post(route, json=body, headers=ha)
        assert still_blocked.status_code == 429
        assert still_blocked.headers["Retry-After"] == "1"
        assert len(calls) == 4
        now[0] += 1
        assert (await a.post(route, json=body, headers=ha)).status_code == 200
        assert len(calls) == 5

        exported = (await a.get("/users/me/export")).json()["usage"]
        blocked_rows = [r for r in exported if r["status"] == "retry_blocked"]
        assert len(blocked_rows) == 2
        assert all(r["tokens_in"] == r["tokens_out"] == 0 for r in blocked_rows)
        assert all(r["error_code"] == "retry_cooldown" for r in blocked_rows)
    async with db_session_factory() as db:
        rows = (await db.scalars(select(UsageLog))).all()
        orig = next(r for r in rows if r.error_code == "upstream_stream_rate_limit")
        assert orig.tokens_in > 0 and orig.usage_kind == "estimated"


async def test_disabled_guard_preserves_retry_behavior(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _ = protected_app
    monkeypatch.setattr(get_settings(), "api_error_retry_cooldown_sec", 0)
    calls = 0

    class ErrorProvider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            nonlocal calls
            calls += 1
            yield ErrorEvent("fixture", code="upstream_stream_error", upstream_status=200)

    app.dependency_overrides[get_chat_provider] = lambda: ErrorProvider()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "retry-disabled")
        body = {"model": "fixture", "messages": [{"role": "user", "content": "fixture"}]}
        for _ in range(2):
            assert (
                await client.post("/v1/chat/completions", json=body, headers=headers)
            ).status_code == 502
        assert calls == 2
