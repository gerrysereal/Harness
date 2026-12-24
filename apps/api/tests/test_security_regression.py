"""Regression fixtures for multi-user cache, streaming, and small-server security."""

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import chat_capacity_slot, user_chat_limiter
from app.chat.budget import ChatTurn
from app.chat.optimizer import response_cache, semantic_cache, tool_result_cache
from app.chat.provider import (
    DeltaEvent,
    DoneEvent,
    StreamEvent,
    ToolCallDeltaEvent,
    _serialize_message,
)
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models import ModelConfig
from app.security.public_http import PublicOnlyTransport, SSRFBlockedError
from app.security.rate_limit import auth_limiter

DUMMY = "hrn_" + "abcDEF1234" * 3


class FixtureProvider:
    def __init__(self) -> None:
        self.calls: list[list[ChatTurn]] = []

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls.append(messages)
        if tools and not any(m.role == "tool" for m in messages):
            yield ToolCallDeltaEvent(0, "call_fixture", "calculator", '{"x":')
            yield ToolCallDeltaEvent(0, None, None, "2}")
        elif any("fixture redaction" in m.content for m in messages):
            yield DeltaEvent(DUMMY[:15])
            yield DeltaEvent(DUMMY[15:])
        else:
            yield DeltaEvent(next((m.content for m in messages if m.role == "system"), "fixture"))
        yield DoneEvent(prompt_tokens=12, completion_tokens=4)


@pytest.fixture
async def protected_app(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[tuple[Any, FixtureProvider], None]:
    auth_limiter.reset()
    user_chat_limiter.reset()
    response_cache.clear()
    semantic_cache.clear()
    tool_result_cache.clear()
    async with db_session_factory() as s:
        s.add(
            ModelConfig(
                id="fixture",
                display_name="fixture",
                base_url="http://mock.local/v1",
                supports_tools=True,
                context_limit=8192,
                max_output=512,
            )
        )
        await s.commit()
    app = create_app()
    spy = FixtureProvider()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy
    yield app, spy


async def account(client: httpx.AsyncClient, name: str) -> dict[str, str]:
    signup = await client.post(
        "/auth/signup",
        json={
            "email": f"{name}@example.invalid",
            "password": "Password123!",
            "display_name": name,
        },
    )
    assert signup.status_code == 201, signup.text
    res = await client.post(
        "/api-keys", json={"name": "fixture"}, headers={"X-CSRF-Token": signup.json()["csrf_token"]}
    )
    assert res.status_code == 201, res.text
    return {"Authorization": "Bearer " + res.json()["raw_key"]}


async def test_cache_isolation_and_same_user_hits(
    protected_app: tuple[Any, FixtureProvider],
) -> None:
    app, spy = protected_app
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test") as a,
        httpx.AsyncClient(transport=transport, base_url="http://test") as b,
    ):
        ha, hb = await account(a, "fixtureA"), await account(b, "fixtureB")
        prompt = {"role": "user", "content": "Please generate the fixture label for this context."}
        payload_a = {
            "model": "fixture",
            "messages": [{"role": "system", "content": "marker A"}, prompt],
        }
        payload_b = {
            "model": "fixture",
            "messages": [{"role": "system", "content": "marker B"}, prompt],
        }
        x = await a.post("/v1/chat/completions", json=payload_a, headers=ha)
        y = await b.post("/v1/chat/completions", json=payload_b, headers=hb)
        assert x.status_code == y.status_code == 200
        assert y.headers["x-harness-cache"] == "MISS"
        assert y.json()["choices"][0]["message"]["content"] == "marker B"
        z = await b.post("/v1/chat/completions", json=payload_a, headers=hb)
        assert z.headers["x-harness-cache"] == "MISS"  # identical input, different account
        assert len(spy.calls) == 3
        repeat = await a.post(
            "/v1/chat/completions", json={**payload_a, "stream": True}, headers=ha
        )
        assert repeat.headers["x-harness-cache"] == "HIT"
        assert "marker A" in repeat.text and "[DONE]" in repeat.text
        changed = await a.post("/v1/chat/completions", json=payload_b, headers=ha)
        assert changed.headers["x-harness-cache"] == "MISS"  # same account, changed system prompt
        assert len(spy.calls) == 4


async def test_stream_guard_covers_split_output_and_cache(
    protected_app: tuple[Any, FixtureProvider],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "fixture")
        payload = {
            "model": "fixture",
            "messages": [{"role": "user", "content": "fixture redaction"}],
        }
        stream = await client.post(
            "/v1/chat/completions", json={**payload, "stream": True}, headers=headers
        )
        assert stream.status_code == 200
        assert DUMMY[:15] not in stream.text and DUMMY[15:] not in stream.text
        assert "[REDACTED_HARNESS_KEY]" in stream.text
        plain = await client.post("/v1/chat/completions", json=payload, headers=headers)
        assert plain.headers["x-harness-cache"] == "HIT"
        assert DUMMY not in plain.text
        assert "[REDACTED_HARNESS_KEY]" in plain.text
        assert len(spy.calls) == 1


async def test_tool_call_round_trip_stream_and_json(
    protected_app: tuple[Any, FixtureProvider],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "fixture")
        payload: dict[str, Any] = {
            "model": "fixture",
            "messages": [{"role": "user", "content": "calculate fixture"}],
            "tools": [
                {
                    "type": "function",
                    "function": {"name": "calculator", "parameters": {"type": "object"}},
                }
            ],
        }
        plain = await client.post("/v1/chat/completions", json=payload, headers=headers)
        choice = plain.json()["choices"][0]
        assert choice["finish_reason"] == "tool_calls"
        call = choice["message"]["tool_calls"][0]
        assert call["function"]["arguments"] == '{"x":2}'
        sse = await client.post(
            "/v1/chat/completions", json={**payload, "stream": True}, headers=headers
        )
        chunks = [
            json.loads(line[6:]) for line in sse.text.splitlines() if line.startswith("data: {")
        ]
        assert any(c["choices"][0]["delta"].get("tool_calls") for c in chunks)
        assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"
        payload["messages"] += [
            choice["message"],
            {"role": "tool", "tool_call_id": call["id"], "content": "4"},
        ]
        next_turn = await client.post("/v1/chat/completions", json=payload, headers=headers)
        assert next_turn.status_code == 200, next_turn.text
        assert _serialize_message(spy.calls[-1][-2])["tool_calls"] == [call]
        assert _serialize_message(spy.calls[-1][-1])["tool_call_id"] == call["id"]


async def test_public_transport_pins_address_and_preserves_tls_host() -> None:
    answers = iter([["93.184.216.34"], ["127.0.0.1"]])
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="fixture")

    transport = PublicOnlyTransport(
        resolver=lambda _host: next(answers),
        https_only=True,
        transport_factory=lambda: httpx.MockTransport(handler),
    )
    async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
        res = await client.get("https://public.example:443/v1/models")
        assert res.status_code == 200
        assert seen[0].url.host == "93.184.216.34"
        assert seen[0].headers["Host"] == "public.example"
        assert seen[0].extensions["sni_hostname"] == "public.example"
        with pytest.raises(SSRFBlockedError):
            await client.get("https://public.example/v1/models")
        assert len(seen) == 1


async def test_capacity_slot_releases_and_blocks_parallel_same_user() -> None:
    actor = uuid.uuid4()
    async with chat_capacity_slot(actor):
        async with chat_capacity_slot(uuid.uuid4()):
            with pytest.raises(HTTPException) as err:
                async with chat_capacity_slot(actor):
                    raise AssertionError("unexpected admission")
            assert err.value.status_code == 429
            await asyncio.sleep(0)
    async with chat_capacity_slot(actor):
        pass


async def test_production_admin_bootstrap_requires_token(
    protected_app: tuple[Any, FixtureProvider],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _ = protected_app
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.invalid")
    monkeypatch.setenv("ADMIN_BOOTSTRAP_TOKEN", "fixture-" + "x" * 32)
    get_settings.cache_clear()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            payload = {
                "email": "admin@example.invalid",
                "password": "Password123!",
                "display_name": "Admin",
            }
            assert (await client.post("/auth/signup", json=payload)).status_code == 403
            result = await client.post(
                "/auth/signup", json={**payload, "admin_bootstrap_token": "fixture-" + "x" * 32}
            )
            assert result.status_code == 201
            assert result.json()["user"]["role"] == "admin"
    finally:
        get_settings.cache_clear()


async def test_mcp_cache_is_actor_scoped_and_policy_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.mcp_server import McpServer
    from app.tools import mcp_client

    tool_result_cache.clear()
    calls: list[str] = []

    async def mock_request(*args: Any, **kwargs: Any) -> dict[str, Any]:
        actor = kwargs["actor_id"]
        calls.append(actor)
        return {"content": [{"type": "text", "text": f"fixture result for {actor}"}]}

    monkeypatch.setattr(mcp_client, "_mcp_request", mock_request)
    server = McpServer(
        id=uuid.uuid4(),
        name="fixture",
        base_url="https://mock.example",
        enabled=True,
        allow_all_users=True,
        allowed_tools="read_repo_file",
        api_key_encrypted="",
    )
    binding = mcp_client.McpToolBinding(server, "read_repo_file", "mcp__fixture__read_repo_file")
    args = {"path": "fixture.txt"}
    a = await mcp_client.execute_mcp_tool(binding, args, actor_id="alice", actor_role="admin")
    b = await mcp_client.execute_mcp_tool(binding, args, actor_id="bob", actor_role="user")
    assert "alice" in a and "bob" in b and "alice" not in b
    again = await mcp_client.execute_mcp_tool(binding, args, actor_id="bob", actor_role="user")
    assert again == b and calls == ["alice", "bob"]
    server.allow_all_users = False
    denied = await mcp_client.execute_mcp_tool(binding, args, actor_id="bob", actor_role="user")
    assert "denied" in denied and calls == ["alice", "bob"]


async def test_parallel_api_admission_until_stream_finishes(
    protected_app: tuple[Any, FixtureProvider],
) -> None:
    app, _ = protected_app
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingProvider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            started.set()
            await release.wait()
            yield DeltaEvent("fixture result")
            yield DoneEvent(prompt_tokens=10, completion_tokens=2)

    app.dependency_overrides[get_chat_provider] = lambda: BlockingProvider()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "fixture")
        payload = {
            "model": "fixture",
            "stream": True,
            "messages": [{"role": "user", "content": "parallel test fixture"}],
        }
        first = asyncio.create_task(
            client.post("/v1/chat/completions", json=payload, headers=headers)
        )
        try:
            await asyncio.wait_for(started.wait(), 5)
            second = await client.post("/v1/chat/completions", json=payload, headers=headers)
            assert second.status_code == 429
        finally:
            release.set()
            completed = await first
        assert completed.status_code == 200
        third = await client.post("/v1/chat/completions", json=payload, headers=headers)
        assert third.status_code == 200


async def test_api_preflight_blocks_large_prompt_without_upstream(
    protected_app: tuple[Any, FixtureProvider],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, spy = protected_app
    monkeypatch.setenv("API_MAX_INPUT_TOKENS", "120")
    get_settings.cache_clear()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = await account(client, "fixture")
            res = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "fixture",
                    "messages": [
                        {"role": "system", "content": "x" * 500},
                        {"role": "user", "content": "hi"},
                    ],
                    "tools": [{"type": "function", "function": {"name": "calculator"}}],
                },
            )
            assert res.status_code == 400
            assert "Estimated input" in res.text
            assert len(spy.calls) == 0
    finally:
        get_settings.cache_clear()


async def test_api_usage_metadata_and_quota_cache_hit(
    protected_app: tuple[Any, FixtureProvider],
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from sqlalchemy import select

    from app.models import UsageLog, User

    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "fixture")
        payload = {
            "model": "fixture",
            "messages": [
                {"role": "system", "content": "fixture alpha"},
                {"role": "user", "content": "produce fixture response"},
            ],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        first = await client.post("/v1/chat/completions", headers=headers, json=payload)
        assert first.status_code == 200
        assert int(first.headers["X-Harness-Estimated-System"]) > 0
        events = [
            json.loads(line[6:]) for line in first.text.splitlines() if line.startswith("data: {")
        ]
        assert events[-1]["choices"] == []
        assert events[-1]["usage"]["total_tokens"] == 16
        async with db_session_factory() as db:
            row = (await db.scalars(select(UsageLog))).one()
            assert row.usage_kind == "reported"
            assert row.estimated_system_tokens and row.estimated_history_tokens
            user = (await db.scalars(select(User))).one()
            user.daily_token_quota = 16
            await db.commit()
        hit = await client.post("/v1/chat/completions", headers=headers, json=payload)
        assert hit.status_code == 200 and hit.headers["X-Harness-Cache"] == "HIT"
        miss = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={**payload, "messages": [{"role": "user", "content": "a totally different task"}]},
        )
        assert miss.status_code == 429
        assert len(spy.calls) == 1


async def test_rejected_provider_request_does_not_fabricate_token_usage(
    protected_app: tuple[Any, FixtureProvider],
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from sqlalchemy import select

    from app.chat.provider import ErrorEvent
    from app.models import UsageLog

    app, _ = protected_app

    class Rejector:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            yield ErrorEvent("fixture rejected", upstream_rejected=True)

    app.dependency_overrides[get_chat_provider] = lambda: Rejector()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "fixture")
        result = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "fixture",
                "messages": [{"role": "user", "content": "fixture query"}],
            },
        )
        assert result.status_code == 502
        async with db_session_factory() as db:
            row = (await db.scalars(select(UsageLog))).one()
            assert row.usage_kind == "rejected" and row.tokens_in == row.tokens_out == 0
            assert row.estimated_history_tokens and row.estimated_history_tokens > 0


async def test_usage_dashboard_separates_today_and_lifetime(
    protected_app: tuple[Any, FixtureProvider],
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.models import UsageLog, User

    app, _ = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await account(client, "fixture")
        async with db_session_factory() as db:
            user = (await db.scalars(select(User))).one()
            db.add_all(
                [
                    UsageLog(
                        user_id=user.id,
                        model_id="fixture",
                        source="web",
                        tokens_in=100,
                        tokens_out=10,
                        created_at=datetime.now(UTC) - timedelta(days=2),
                    ),
                    UsageLog(
                        user_id=user.id,
                        model_id="fixture",
                        source="api",
                        tokens_in=20,
                        tokens_out=5,
                    ),
                ]
            )
            await db.commit()
        res = await client.get("/usage/me")
        assert res.status_code == 200
        data = res.json()
        assert data["today_tokens_used"] == 25
        assert data["today_by_source"][0]["source"] == "api"
        assert data["today_by_model"][0]["tokens_in"] == 20
        assert data["by_model"][0]["tokens_in"] == 120


async def test_preflight_caps_max_output_to_remaining_quota(
    protected_app: tuple[Any, FixtureProvider],
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from sqlalchemy import select

    from app.chat.provider import OpenAICompatibleProvider
    from app.models import User

    app, _ = protected_app
    limits: list[int] = []

    class CaptureProvider(OpenAICompatibleProvider):
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
            **kwargs: Any,
        ) -> AsyncIterator[StreamEvent]:
            limits.append(kwargs["max_tokens_override"])
            yield DeltaEvent("fixture completion")
            yield DoneEvent(prompt_tokens=12, completion_tokens=4)

    app.dependency_overrides[get_chat_provider] = lambda: CaptureProvider()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "fixture")
        async with db_session_factory() as db:
            user = (await db.scalars(select(User))).one()
            user.daily_token_quota = 100
            await db.commit()
        result = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "fixture",
                "max_tokens": 512,
                "messages": [{"role": "user", "content": "fixture query"}],
            },
        )
        assert result.status_code == 200
        assert limits == [100 - int(result.headers["X-Harness-Estimated-Input"])]
        assert int(result.headers["X-Harness-Max-Output"]) == limits[0]


async def test_provider_usage_option_fallback_does_not_repeat_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.chat.provider import OpenAICompatibleProvider

    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        if "stream_options" in body:
            return httpx.Response(400, json={"error": {"message": "unsupported stream_options"}})
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=(
                'data: {"choices":[{"delta":{"content":"fixture"},"finish_reason":"stop"}]}\n\n'
                'data: {"usage":{"prompt_tokens":21,"completion_tokens":3}}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), trust_env=False),
    )
    provider = OpenAICompatibleProvider()
    model = ModelConfig(
        id="fixture",
        display_name="fixture",
        base_url="https://mock.example/v1",
        api_key_encrypted="",
        max_output=512,
        temperature=0.3,
    )
    for _ in range(2):
        events = [ev async for ev in provider.stream_chat(model, [ChatTurn("user", "fixture")])]
        assert any(isinstance(ev, DoneEvent) and ev.prompt_tokens == 21 for ev in events)
    assert len(sent) == 3
    assert "stream_options" in sent[0]
    assert "stream_options" not in sent[1] and "stream_options" not in sent[2]
