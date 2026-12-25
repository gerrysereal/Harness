"""Offline provider/route regressions: never make paid upstream calls."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.budget import ChatTurn
from app.chat.provider import (
    DoneEvent,
    ErrorEvent,
    OpenAICompatibleProvider,
    StreamEvent,
)
from app.chat.service import get_chat_provider
from app.models import ModelConfig, UsageLog
from tests.test_security_regression import (
    FixtureProvider,
    account,
    protected_app,  # noqa: F401
)


@pytest.mark.parametrize(
    ("failure", "code", "rejected", "upstream_status"),
    [
        ("connect", "connect_timeout", True, None),
        ("read", "read_timeout", False, None),
        ("429", "upstream_http", True, 429),
        ("503", "upstream_http", False, 503),
        ("stream_error", "upstream_stream_error", False, 200),
        ("invalid", "upstream_protocol", False, 200),
        ("incomplete", "upstream_incomplete", False, 200),
        ("empty", "upstream_empty", False, 200),
    ],
)
async def test_provider_failure_classification(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    code: str,
    rejected: bool,
    upstream_status: int | None,
) -> None:
    requests = 0

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        if failure == "connect":
            raise httpx.ConnectTimeout("fixture", request=request)
        if failure == "read":
            raise httpx.ReadTimeout("fixture", request=request)
        if failure in {"429", "503"}:
            return httpx.Response(int(failure), json={"error": {"message": "fixture failure"}})
        frames = {
            "stream_error": (
                'data: {"error":{"message":"fixture"},'
                '"usage":{"prompt_tokens":42,"completion_tokens":3}}\n\n'
            ),
            "invalid": 'data: {"choices":{"invalid":true}}\n\n',
            "incomplete": 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n',
            "empty": "data: [DONE]\n\n",
        }
        return httpx.Response(200, text=frames[failure])

    original_client = httpx.AsyncClient

    def mock_client(**kwargs: Any) -> httpx.AsyncClient:
        return original_client(transport=httpx.MockTransport(respond))

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    model = ModelConfig(
        id="fixture",
        display_name="Fixture",
        base_url="https://fixture.invalid/v1",
        max_output=512,
        temperature=0.0,
    )
    events = [
        event
        async for event in OpenAICompatibleProvider().stream_chat(
            model,
            [ChatTurn("user", "fixture")],
        )
    ]
    assert requests == 1
    error = events[-1]
    assert isinstance(error, ErrorEvent)
    assert (error.code, error.upstream_rejected, error.upstream_status) == (
        code,
        rejected,
        upstream_status,
    )
    if failure == "stream_error":
        assert isinstance(events[0], DoneEvent)
        assert events[0].prompt_tokens == 42
        assert events[0].completion_tokens == 3


@pytest.mark.parametrize("stream", [False, True])
async def test_safe_diagnostics_and_conservative_usage(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
    stream: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, _ = protected_app

    class Provider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            if "before" in messages[-1].content:
                yield ErrorEvent(
                    "private-provider-message",
                    upstream_rejected=True,
                    code="connect_timeout",
                )
            elif "reported" in messages[-1].content:
                yield DoneEvent(prompt_tokens=18, completion_tokens=3, cached_tokens=2)
                yield ErrorEvent(
                    "private-provider-message", code="upstream_stream_error", upstream_status=200
                )
            else:
                yield ErrorEvent("private-provider-message", code="read_timeout")

    app.dependency_overrides[get_chat_provider] = lambda: Provider()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "diag-fixture")
        for msg, code in [
            ("before", "connect_timeout"),
            ("uncertain", "read_timeout"),
            ("reported", "upstream_stream_error"),
        ]:
            response = await client.post(
                "/v1/compact/chat/completions",
                headers=headers,
                json={
                    "model": "fixture",
                    "stream": stream,
                    "messages": [{"role": "user", "content": msg}],
                },
            )
            assert response.status_code == (200 if stream else 502)
            if stream:
                error = next(
                    json.loads(line[6:])["error"]
                    for line in response.text.splitlines()
                    if line.startswith("data: ") and '"error"' in line
                )
                assert error["code"] == code
                assert error["request_id"] == response.headers["X-Harness-Request-ID"]
                assert "[DONE]" not in response.text
            else:
                assert response.headers["X-Harness-Error-Code"] == code
            assert response.headers["X-Harness-Request-ID"]
        exported = await client.get("/users/me/export")
        assert exported.status_code == 200
        assert {u["error_code"] for u in exported.json()["usage"]} == {
            "connect_timeout",
            "read_timeout",
            "upstream_stream_error",
        }
    async with db_session_factory() as db:
        rows = {r.error_code: r for r in (await db.scalars(select(UsageLog))).all()}
        pre, uncertain, reported = (
            rows["connect_timeout"],
            rows["read_timeout"],
            rows["upstream_stream_error"],
        )
        assert pre.status == pre.usage_kind == "rejected"
        assert pre.tokens_in == pre.tokens_out == 0
        assert uncertain.status == "error" and uncertain.usage_kind == "estimated"
        assert uncertain.tokens_in > 0
        assert reported.usage_kind == "reported"
        assert (reported.tokens_in, reported.tokens_out, reported.cached_tokens) == (18, 3, 2)
        assert reported.upstream_status == 200
        assert all(
            r.api_profile == "compact" and r.context_saved_estimate == 0 for r in rows.values()
        )
        assert all(r.request_id and r.request_id in caplog.text for r in rows.values())
        assert "private-provider-message" not in caplog.text


async def test_success_profile_export(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
) -> None:
    app, _ = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "profile-fixture")
        for route in ("/v1/chat/completions", "/v1/compact/chat/completions"):
            res = await client.post(
                route,
                headers=headers,
                json={
                    "model": "fixture",
                    "messages": [{"role": "user", "content": "fixture"}],
                },
            )
            assert res.status_code == 200
        exported = (await client.get("/users/me/export")).json()["usage"]
        assert [r["api_profile"] for r in exported] == ["standard", "compact"]
        assert [r["context_saved_estimate"] for r in exported] == [None, 0]
        assert all(r["request_id"] for r in exported)


@pytest.mark.parametrize("wire_format", ["done", "finish_only", "json"])
async def test_provider_accepts_complete_compatible_responses(
    monkeypatch: pytest.MonkeyPatch,
    wire_format: str,
) -> None:
    from app.chat.provider import DeltaEvent

    final = {
        "choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 24, "completion_tokens": 2},
    }

    async def respond(_request: httpx.Request) -> httpx.Response:
        if wire_format == "json":
            final["choices"][0]["message"] = final["choices"][0].pop("delta")
            return httpx.Response(200, json=final)
        return httpx.Response(
            200,
            text=f"data: {json.dumps(final)}\n\n"
            + ("data: [DONE]\n\n" if wire_format == "done" else ""),
        )

    original_client = httpx.AsyncClient

    def mock_client(**kwargs: Any) -> httpx.AsyncClient:
        return original_client(transport=httpx.MockTransport(respond))

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    model = ModelConfig(
        id="fixture",
        display_name="Fixture",
        base_url="https://fixture.invalid/v1",
        max_output=512,
        temperature=0.0,
    )
    events = [
        event
        async for event in OpenAICompatibleProvider().stream_chat(
            model,
            [ChatTurn("user", "fixture")],
        )
    ]
    assert not any(isinstance(e, ErrorEvent) for e in events)
    assert any(isinstance(e, DeltaEvent) and e.content == "OK" for e in events)
    assert any(isinstance(e, DoneEvent) and e.prompt_tokens == 24 for e in events)
