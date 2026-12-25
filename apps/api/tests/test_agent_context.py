import json
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.agent_context import compact_agent_turns
from app.chat.budget import ChatTurn, count_turn_tokens
from app.chat.provider import _serialize_message
from app.tools.settings import update_guard_settings, update_optimizer_settings
from tests.test_security_regression import (
    FixtureProvider,
    account,
    protected_app,  # noqa: F401 - pytest fixture
)

FILE_LIST = "\n".join(f"src/module_{n:03d}.rs" for n in range(80))
READ_RESULT = "\n".join(f"pub const FIELD_{n}: u32 = {n};" for n in range(80))
ARGS = '{"path":"src/main.rs"}'


def snapshot(time: str, files: str = FILE_LIST) -> ChatTurn:
    return ChatTurn(
        "user",
        f"Task note {time}\n<environment_details>\n"
        f"# Current Working Directory (dummy) Files\n{files}\n\n"
        f"# Current Time\n{time}\n</environment_details>",
    )


def tool_pair(
    call_id: str, *, name: str = "read_file", args: str = ARGS, result: str = READ_RESULT
) -> list[ChatTurn]:
    return [
        ChatTurn(
            "assistant",
            "",
            tool_calls=(
                {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}},
            ),
        ),
        ChatTurn("tool", result, tool_call_id=call_id),
    ]


def test_dedup_keeps_first_copy_and_dynamic_sections() -> None:
    turns = [
        ChatTurn("system", "Keep all original system instructions."),
        snapshot("first"),
        *tool_pair("read1"),
        snapshot("second"),
        *tool_pair("read2"),
        ChatTurn("user", "Preserve this current user request."),
    ]
    compacted, saved = compact_agent_turns(turns, "fixture")
    assert saved > 0
    assert compacted[:4] == turns[:4]
    assert "Task note second" in compacted[4].content
    assert "# Current Time\nsecond" in compacted[4].content
    assert "unchanged from message 2" in compacted[4].content
    assert FILE_LIST not in compacted[4].content
    assert compacted[5] == turns[5]
    assert compacted[6].tool_call_id == "read2"
    assert "identical read-only tool result to message 4" in compacted[6].content
    assert READ_RESULT in compacted[3].content
    assert compacted[-1] == turns[-1]
    assert saved == (
        sum(count_turn_tokens(t) for t in turns) - sum(count_turn_tokens(t) for t in compacted)
    )
    assert (
        _serialize_message(compacted[5])["tool_calls"] == _serialize_message(turns[5])["tool_calls"]
    )
    assert _serialize_message(compacted[6])["tool_call_id"] == "read2"
    # Later turns cannot change the already compacted prefix.
    longer, _ = compact_agent_turns([*turns, snapshot("third"), *tool_pair("read3")], "fixture")
    assert longer[: len(turns)] == compacted


def test_unique_or_mutating_content_is_never_replaced() -> None:
    turns = [
        snapshot("first"),
        snapshot("second", FILE_LIST + "\nsrc/new_file.rs"),
        *tool_pair("one"),
        *tool_pair("two", result=READ_RESULT + "\nunique tail"),
        *tool_pair("three", args='{"path":"src/other.rs"}'),
        *tool_pair("four", name="execute_command"),
        *tool_pair("five", name="execute_command"),
        ChatTurn("user", READ_RESULT),
        ChatTurn("user", READ_RESULT),
    ]
    compacted, saved = compact_agent_turns(turns, "fixture")
    assert compacted == turns
    assert saved == 0


def test_unknown_or_nonterminal_environment_blocks_are_untouched() -> None:
    extra = snapshot("first").content + "\nUser instruction after snapshot"
    unknown = (
        "<environment_details>\n# Current Time\n" + FILE_LIST + "\n</environment_details>"
    )
    turns = [
        ChatTurn("user", extra),
        ChatTurn("user", extra),
        ChatTurn("user", unknown),
        ChatTurn("user", unknown),
        ChatTurn("assistant", snapshot("first").content),
        ChatTurn("assistant", snapshot("first").content),
    ]
    assert compact_agent_turns(turns, "fixture") == (turns, 0)


async def test_compact_endpoint_is_opt_in_and_preserves_tool_protocol(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "compact-fixture")
        turns = [
            ChatTurn("system", "fixture system"),
            snapshot("first"),
            *tool_pair("one"),
            snapshot("second"),
            *tool_pair("two"),
        ]
        payload = {
            "model": "fixture",
            "messages": [_serialize_message(t) for t in turns],
            "tools": [
                {
                    "type": "function",
                    "function": {"name": "read_file", "parameters": {"type": "object"}},
                }
            ],
        }
        assert (await client.get("/v1/compact/models", headers=headers)).status_code == 200
        standard = await client.post("/v1/chat/completions", json=payload, headers=headers)
        assert standard.status_code == 200, standard.text
        standard_turns = spy.calls[-1]
        assert standard_turns[-1].content == READ_RESULT
        compact = await client.post("/v1/compact/chat/completions", json=payload, headers=headers)
        assert compact.status_code == 200, compact.text
        compact_turns = spy.calls[-1]
        assert compact.headers["X-Harness-Context-Mode"] == "compact"
        saved = int(compact.headers["X-Harness-Context-Saved-Estimate"])
        assert saved > 0
        assert int(compact.headers["X-Harness-Context-Input-Before"]) == int(
            standard.headers["X-Harness-Estimated-Input"]
        )
        assert int(compact.headers["X-Harness-Estimated-Input"]) + saved == int(
            standard.headers["X-Harness-Estimated-Input"]
        )
        assert compact_turns[0] == standard_turns[0]
        assert compact_turns[-2] == standard_turns[-2]
        assert compact_turns[-1].tool_call_id == "two"
        assert "identical read-only tool result" in compact_turns[-1].content
        assert compact.headers["X-Harness-Cache"] == "MISS"
        stream = await client.post(
            "/v1/compact/chat/completions", json={**payload, "stream": True}, headers=headers
        )
        assert stream.status_code == 200, stream.text
        assert stream.headers["X-Harness-Context-Saved-Estimate"] == str(saved)
        assert spy.calls[-1] == compact_turns
        assert "[DONE]" in stream.text
        assert any(
            json.loads(line[6:])["choices"][0]["finish_reason"] == "stop"
            for line in stream.text.splitlines() if line.startswith("data: {")
        )


async def test_compact_mode_never_replays_tool_like_text(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = await account(client, "no-replay")
        payload = {
            "model": "fixture",
            "messages": [{"role": "user", "content": "produce a fixture response"}],
            "temperature": 0.0,
        }
        for _ in range(2):
            res = await client.post("/v1/compact/chat/completions", json=payload, headers=headers)
            assert res.status_code == 200
            assert res.headers["X-Harness-Cache"] == "MISS"
        assert len(spy.calls) == 2


async def test_compact_respects_admin_switch_and_guard(
    protected_app: tuple[Any, FixtureProvider],  # noqa: F811
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app, spy = protected_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        unauth = await client.get("/v1/compact/models")
        assert unauth.status_code == 401
        headers = await account(client, "compact-switch")
        payload = {
            "model": "fixture",
            "messages": [_serialize_message(snapshot(t)) for t in ("first", "second")],
        }
        async with db_session_factory() as db:
            await update_optimizer_settings(db, compress_context=False)
        res = await client.post("/v1/compact/chat/completions", json=payload, headers=headers)
        assert res.status_code == 200
        assert res.headers["X-Harness-Context-Mode"] == "passthrough"
        assert res.headers["X-Harness-Context-Saved-Estimate"] == "0"
        assert FILE_LIST in spy.calls[-1][1].content
        async with db_session_factory() as db:
            await update_optimizer_settings(db, compress_context=True)
            await update_guard_settings(db, custom_blocklist="blocked-fixture-marker")
        blocked = snapshot("third", FILE_LIST + "\nblocked-fixture-marker")
        payload["messages"].append(_serialize_message(blocked))
        res = await client.post("/v1/compact/chat/completions", json=payload, headers=headers)
        assert res.status_code == 400
        assert len(spy.calls) == 1
