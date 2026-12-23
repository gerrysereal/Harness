from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn
from app.chat.optimizer import (
    compress_text_deterministic,
    compress_tool_output,
    response_cache,
    select_relevant_mcp_schemas,
)
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models import McpServer, ModelConfig
from app.security.rate_limit import auth_limiter
from app.tools.mcp_client import load_allowed_mcp_tools, make_mcp_tool_name


class _CountingProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (model, messages, tools)
        self.calls += 1
        yield DeltaEvent(content=f"Jawaban #{self.calls}")
        yield DoneEvent(prompt_tokens=40, completion_tokens=10)


def test_deterministic_compression_preserves_code_indentation() -> None:
    raw = (
        "\x1b[32mINFO\x1b[0m  log line\n"
        "INFO log line\n"
        "INFO log line\n\n\n\n"
        "```python\n"
        "def hello():\n"
        "    if True:\n"
        "        return 1\n"
        "```\n"
    )
    out1 = compress_text_deterministic(raw)
    out2 = compress_text_deterministic(raw)
    assert out1 == out2  # Byte-identical for KV/prompt cache stability
    assert "\x1b[" not in out1
    assert out1.count("INFO log line") == 1
    assert "        return 1" in out1  # Python indentation preserved

    noisy = "\n".join(f"line {i}" for i in range(400))
    before_saved = response_cache.stats()["tokens_saved_compression"]
    comp = compress_tool_output(noisy, max_chars=400)
    assert "[...output tool dipangkas...]" in comp
    assert len(comp) < 500
    assert response_cache.stats()["tokens_saved_compression"] > before_saved

    # Smart MCP schema pruning saves tokens on general coding prompts
    sample_schemas: list[dict[str, object]] = [
        {"type": "function", "function": {"name": "mcp__db__validate_sql_schema"}},
        {"type": "function", "function": {"name": "mcp__sec__audit_web_target"}},
    ]
    pruned_chat, saved_tok = select_relevant_mcp_schemas(
        sample_schemas, "Jelaskan async/await di Python"
    )
    assert pruned_chat == []
    assert saved_tok > 0

    sql_kept, _ = select_relevant_mcp_schemas(
        sample_schemas, "Validasi CREATE TABLE users (id INT);"
    )
    assert len(sql_kept) == 1
    assert "sql" in str(sql_kept[0]["function"])

    web_kept, _ = select_relevant_mcp_schemas(
        sample_schemas, "Audit TLS untuk https://conduplex.my.id"
    )
    assert len(web_kept) == 1
    assert "audit_web_target" in str(web_kept[0]["function"])


@pytest.mark.asyncio
async def test_v1_response_cache_and_admin_mcp_permissions(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.com")
    get_settings.cache_clear()

    async with db_session_factory() as db_session:
        db_session.add(
            ModelConfig(
                id="coder-30b",
                display_name="Coder 30B",
                base_url="http://mock.local/v1",
                context_limit=16384,
                max_output=1024,
                temperature=0.2,
                supports_tools=True,
                concurrency_limit=1,
                enabled=True,
            )
        )
        db_session.add(
            McpServer(
                name="devsecops-sandbox",
                base_url="https://mcp.example.com/devsecops-sandbox/mcp",
                enabled=True,
                allow_all_users=True,
                cached_tools_json=(
                    '[{"name":"audit_web_target","description":"Audit target",'
                    '"inputSchema":{"type":"object","properties":{"target_url":{"type":"string"}}}}]'
                ),
            )
        )
        db_session.add(
            McpServer(
                name="infra-private",
                base_url="https://mcp.example.com/infra/mcp",
                enabled=True,
                allow_all_users=False,
                cached_tools_json=(
                    '[{"name":"list_containers","description":"Docker",'
                    '"inputSchema":{"type":"object","properties":{}}}]'
                ),
            )
        )
        await db_session.commit()

        # Non-admin sees only allow_all_users MCP tools; admin sees both
        user_schemas, user_map = await load_allowed_mcp_tools(db_session, user_role="user")
        admin_schemas, admin_map = await load_allowed_mcp_tools(db_session, user_role="admin")
        assert len(user_schemas) == 1
        assert make_mcp_tool_name("devsecops-sandbox", "audit_web_target") in user_map
        assert len(admin_schemas) == 2
        assert make_mcp_tool_name("infra-private", "list_containers") in admin_map

    spy = _CountingProvider()
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        signup = await client.post(
            "/auth/signup",
            json={
                "email": "admin@example.com",
                "password": "StrongPassword123!",
                "display_name": "Admin",
            },
        )
        assert signup.status_code == 201
        csrf = signup.json()["csrf_token"]

        key_resp = await client.post(
            "/api-keys", json={"name": "vibe-cli"}, headers={"X-CSRF-Token": csrf}
        )
        raw_key = key_resp.json()["raw_key"]

        # First /v1/chat/completions call -> MISS (calls upstream once)
        req_body = {
            "model": "coder-30b",
            "messages": [{"role": "user", "content": "Jelaskan async/await di Python"}],
        }
        r1 = await client.post(
            "/v1/chat/completions",
            json=req_body,
            headers={"Authorization": f"Bearer {raw_key}"},
        )
        assert r1.status_code == 200
        assert r1.headers["x-harness-cache"] == "MISS"
        assert spy.calls == 1

        # Second identical call -> HIT (0 upstream calls, 0 billed tokens!)
        r2 = await client.post(
            "/v1/chat/completions",
            json=req_body,
            headers={"Authorization": f"Bearer {raw_key}"},
        )
        assert r2.status_code == 200
        assert r2.headers["x-harness-cache"] == "HIT"
        assert r2.json()["usage"]["total_tokens"] == 0
        assert r2.json()["choices"][0]["message"]["content"] == "Jawaban #1"
        assert spy.calls == 1

        # Admin optimizer endpoint reflects cache hit stats
        opt = await client.get("/admin/optimizer")
        assert opt.status_code == 200
        assert opt.json()["stats"]["hits"] >= 1
        assert opt.json()["stats"]["tokens_saved_cache"] >= 50

        # Admin clear cache works
        clr = await client.post("/admin/optimizer/clear-cache", headers={"X-CSRF-Token": csrf})
        assert clr.status_code == 200
        assert clr.json()["stats"]["entries"] == 0
