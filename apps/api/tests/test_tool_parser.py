import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn
from app.chat.optimizer import response_cache
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.chat.tool_parser import might_be_tool_tag_prefix, parse_text_tool_calls
from app.db import get_db
from app.main import create_app
from app.models import ModelConfig
from app.security.rate_limit import auth_limiter
from app.tools.settings import update_tool_flags


def test_parse_qwen3_coder_xml_tool_call() -> None:
    leaked = (
        "<function=mcp__database_sandb__validate_sql_schema>\n"
        "<parameter=sql_text>\n"
        "CREATE TABLE users (id INT, password TEXT);\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    assert might_be_tool_tag_prefix("<fun") is True
    assert might_be_tool_tag_prefix("Halo!") is False

    calls, clean = parse_text_tool_calls(
        leaked, valid_names={"mcp__database_sandb__validate_sql_schema"}
    )
    assert len(calls) == 1
    assert calls[0].name == "mcp__database_sandb__validate_sql_schema"
    assert json.loads(calls[0].arguments_json) == {
        "sql_text": "CREATE TABLE users (id INT, password TEXT);"
    }
    assert clean == ""


def test_parse_json_tool_call_and_ignore_unknown_tools() -> None:
    raw = '<tool_call>{"name": "calculator", "arguments": {"expression": "2 + 3"}}</tool_call>'
    calls, clean = parse_text_tool_calls(raw, valid_names={"calculator"})
    assert len(calls) == 1
    assert calls[0].name == "calculator"
    assert json.loads(calls[0].arguments_json) == {"expression": "2 + 3"}
    assert clean == ""

    # Unknown tool name is ignored (not executed)
    unknown_calls, _ = parse_text_tool_calls(raw, valid_names={"read_file"})
    assert unknown_calls == []


class _QwenXmlLeakingProvider:
    def __init__(self) -> None:
        self.round = 0
        self.seen_tool_result = ""

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (model, tools)
        self.round += 1
        if self.round == 1:
            # Simulate Ollama leaking Qwen3-Coder XML across multiple chunks
            xml = (
                "<function=calculator>\n"
                "<parameter=expression>\n"
                "12 * 12\n"
                "</parameter>\n"
                "</function>\n"
                "</tool_call>"
            )
            for i in range(0, len(xml), 7):
                yield DeltaEvent(content=xml[i : i + 7])
            yield DoneEvent(prompt_tokens=30, completion_tokens=20)
        else:
            self.seen_tool_result = messages[-1].content
            yield DeltaEvent(content="Hasil dari 12 * 12 adalah 144.")
            yield DoneEvent(prompt_tokens=60, completion_tokens=12)


@pytest.mark.asyncio
async def test_xml_leaked_tool_call_executes_and_hides_raw_xml(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()

    async with db_session_factory() as db:
        db.add(
            ModelConfig(
                id="qwen3-coder:30b",
                display_name="Qwen3 Coder 30B",
                base_url="http://mock.local/v1",
                context_limit=16384,
                max_output=1024,
                supports_tools=True,
                enabled=True,
            )
        )
        await update_tool_flags(db, calculator=True)
        await db.commit()

    spy = _QwenXmlLeakingProvider()
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        s = await client.post(
            "/auth/signup",
            json={
                "email": "qwen@example.com",
                "password": "Password123!",
                "display_name": "QwenUser",
            },
        )
        csrf = s.json()["csrf_token"]
        conv = await client.post(
            "/conversations", json={"title": "Test XML"}, headers={"X-CSRF-Token": csrf}
        )
        conv_id = conv.json()["id"]

        res = await client.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Berapa 12 * 12?", "model_id": "qwen3-coder:30b"},
            headers={"X-CSRF-Token": csrf},
        )
        assert res.status_code == 200
        assert "event: tool_call" in res.text
        assert "event: tool_result" in res.text
        assert "144" in spy.seen_tool_result
        assert "<function=" not in res.text

        msgs = (await client.get(f"/conversations/{conv_id}/messages")).json()
        assert len(msgs) == 2
        assert msgs[1]["content"] == "Hasil dari 12 * 12 adalah 144."


class _AlwaysToolThenSummaryProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (model, messages)
        self.calls += 1
        if tools is not None:
            # Keeps calling tools on all 3 rounds until tools=None forces final synthesis
            yield DeltaEvent(
                content="<function=calculator><parameter=expression>2+2</parameter></function>"
            )
            yield DoneEvent(prompt_tokens=20, completion_tokens=10)
        else:
            yield DeltaEvent(content="Ringkasan akhir: hasil perhitungan adalah 4.")
            yield DoneEvent(prompt_tokens=40, completion_tokens=12)


@pytest.mark.asyncio
async def test_guaranteed_final_synthesis_after_max_tool_rounds(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()

    async with db_session_factory() as db:
        db.add(
            ModelConfig(
                id="qwen3-coder:30b",
                display_name="Qwen3 Coder 30B",
                base_url="http://mock.local/v1",
                context_limit=16384,
                max_output=1024,
                supports_tools=True,
                enabled=True,
            )
        )
        await update_tool_flags(db, calculator=True)
        await db.commit()

    spy = _AlwaysToolThenSummaryProvider()
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        s = await client.post(
            "/auth/signup",
            json={
                "email": "multi@example.com",
                "password": "Password123!",
                "display_name": "MultiTool",
            },
        )
        csrf = s.json()["csrf_token"]
        conv = await client.post(
            "/conversations", json={"title": "Audit"}, headers={"X-CSRF-Token": csrf}
        )
        conv_id = conv.json()["id"]

        res = await client.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Audit lengkap", "model_id": "qwen3-coder:30b"},
            headers={"X-CSRF-Token": csrf},
        )
        assert res.status_code == 200
        assert spy.calls == 4  # 3 tool rounds + 1 guaranteed tools=None synthesis
        msgs = (await client.get(f"/conversations/{conv_id}/messages")).json()
        assert len(msgs) == 2
        assert "Ringkasan akhir" in msgs[1]["content"]
