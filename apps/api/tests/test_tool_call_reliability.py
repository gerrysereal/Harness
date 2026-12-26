"""Tool-call API regressions using an offline fixture provider."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.chat.budget import ChatTurn
from app.chat.provider import DoneEvent, StreamEvent, ToolCallDeltaEvent
from app.chat.service import get_chat_provider
from app.models import ModelConfig
from tests.test_security_regression import DUMMY, FixtureProvider, account, protected_app  # noqa: F401


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize(
    ("calls", "expected"),
    [
        ([], "tool_call_incomplete"),
        ([ToolCallDeltaEvent(0, "", "calculator", "{}")], "tool_call_incomplete"),
        ([ToolCallDeltaEvent(0, "call", "", "{}")], "tool_call_incomplete"),
        ([ToolCallDeltaEvent(0, "call", "unavailable", "{}")], "tool_call_unavailable"),
        (
            [ToolCallDeltaEvent(0, "call", "calculator", json.dumps({"x": DUMMY}))],
            "tool_call_guard_blocked",
        ),
        ([ToolCallDeltaEvent(0, "call", "calculator", '{"x":')], "tool_call_invalid_json"),
        ([ToolCallDeltaEvent(0, "call", "calculator", '{"x": NaN}')], "tool_call_invalid_json"),
        ([ToolCallDeltaEvent(0, "call", "calculator", "[]")], "tool_call_invalid_object"),
        (
            [
                ToolCallDeltaEvent(0, "call", "calculator", "{}"),
                ToolCallDeltaEvent(1, "call", "calculator", "{}"),
            ],
            "tool_call_duplicate_id",
        ),
    ],
)
async def test_invalid_calls_are_rejected_with_reported_usage(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    stream: bool,
    calls: list[ToolCallDeltaEvent],
    expected: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, _ = protected_app
    requests = 0

    class Provider:
        async def stream_chat(
            self,
            model: ModelConfig,
            messages: list[ChatTurn],
            tools: list[dict[str, Any]] | None = None,
        ) -> AsyncIterator[StreamEvent]:
            nonlocal requests
            requests += 1
            for call in calls:
                yield call
            yield DoneEvent(
                prompt_tokens=42,
                completion_tokens=3,
                cached_tokens=2,
                finish_reason="tool_calls",
            )

    app.dependency_overrides[get_chat_provider] = lambda: Provider()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "tool-reliability")
        response = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "fixture",
                "stream": stream,
                "messages": [{"role": "user", "content": "fixture"}],
                "tools": [{"type": "function", "function": {"name": "calculator"}}],
            },
        )
        assert response.status_code == (200 if stream else 502)
        request_id = response.headers["X-Harness-Request-ID"]
        if stream:
            error = next(
                json.loads(line[6:])["error"]
                for line in response.text.splitlines()
                if line.startswith("data: ") and '"error"' in line
            )
            assert error["code"] == expected and error["request_id"] == request_id
            assert "[DONE]" not in response.text
        else:
            assert response.headers["X-Harness-Error-Code"] == expected
        assert '"tool_calls"' not in response.text
        assert DUMMY not in response.text + caplog.text
        rows = (await client.get("/users/me/export")).json()["usage"]
        assert len(rows) == 1
        row = rows[0]
        assert row["error_code"] == expected
        assert row["status"] == "error"
        assert row["usage_kind"] == "reported"
        assert (row["tokens_in"], row["tokens_out"], row["cached_tokens"]) == (42, 3, 2)
        assert row["request_id"] == request_id
        assert requests == 1
