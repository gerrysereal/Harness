import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.budget import ChatTurn
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent, ToolCallDeltaEvent
from app.chat.service import get_chat_provider
from app.chat.sse import stream_with_keepalive
from app.db import get_db
from app.main import create_app
from app.models import ModelConfig
from app.security.crypto import encrypt_secret
from app.security.rate_limit import auth_limiter


class FakeProvider:
    def __init__(self, delay_sec: float = 0.0, reply: str = "Halo dari model!") -> None:
        self.delay_sec = delay_sec
        self.reply = reply
        self.calls: list[list[ChatTurn]] = []
        self.received_tools: list[list[dict[str, Any]] | None] = []
        self.cancelled = False

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = model
        self.calls.append(messages)
        self.received_tools.append(tools)
        try:
            if self.delay_sec > 0:
                await asyncio.sleep(self.delay_sec)
            yield ToolCallDeltaEvent(
                index=0, call_id="call_1", name="read_file", arguments_delta='{"p":'
            )
            for word in self.reply.split(" "):
                yield DeltaEvent(content=word + " ")
            yield DoneEvent(prompt_tokens=20, completion_tokens=8)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


class _DisconnectRequest:
    def __init__(self, disconnect_after: int) -> None:
        self.checks = 0
        self.disconnect_after = disconnect_after

    async def is_disconnected(self) -> bool:
        self.checks += 1
        return self.checks >= self.disconnect_after


async def test_sse_keepalive_and_disconnect_cancels_upstream() -> None:
    closed = False

    async def slow_source() -> AsyncIterator[str]:
        nonlocal closed
        try:
            await asyncio.sleep(0.08)
            yield "event: delta\ndata: {}\n\n"
            await asyncio.sleep(5.0)
        finally:
            closed = True

    req = _DisconnectRequest(disconnect_after=3)
    chunks: list[str] = []
    async for chunk in stream_with_keepalive(slow_source(), req, keepalive_sec=0.02):  # type: ignore[arg-type]
        chunks.append(chunk)

    assert ": keepalive\n\n" in chunks
    assert closed is True


async def test_models_chat_regenerate_and_edit_flow(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    auth_limiter.reset()
    async with db_session_factory() as db:
        db.add(
            ModelConfig(
                id="local-qwen",
                display_name="Qwen Local",
                base_url="http://127.0.0.1:11434/v1",
                api_key_encrypted=encrypt_secret("sk-secret"),
                context_limit=4096,
                max_output=512,
                supports_tools=True,
                enabled=True,
            )
        )
        db.add(
            ModelConfig(
                id="disabled-model",
                display_name="Disabled",
                base_url="http://127.0.0.1:11434/v1",
                enabled=False,
            )
        )
        await db.commit()

    provider = FakeProvider(reply="Jawaban pertama")
    test_app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_chat_provider] = lambda: provider
    transport = ASGITransport(app=test_app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        s = await client.post(
            "/auth/signup",
            json={"email": "chat@example.com", "password": "Password123!", "display_name": "Ana"},
        )
        csrf = s.json()["csrf_token"]

        models_res = await client.get("/models")
        assert models_res.status_code == 200
        models = models_res.json()
        assert len(models) == 1
        assert models[0]["id"] == "local-qwen"
        assert "api_key_encrypted" not in models[0]
        assert "base_url" not in models[0]

        conv = await client.post(
            "/conversations", json={"title": "Percakapan baru"}, headers={"X-CSRF-Token": csrf}
        )
        conv_id = conv.json()["id"]

        chat_res = await client.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Halo!", "model_id": "local-qwen"},
            headers={"X-CSRF-Token": csrf},
        )
        assert chat_res.status_code == 200
        assert "event: queued" in chat_res.text
        assert "event: tool_call" in chat_res.text
        assert "event: delta" in chat_res.text
        assert "event: done" in chat_res.text
        assert provider.received_tools[0] is None

        msgs = (await client.get(f"/conversations/{conv_id}/messages")).json()
        assert len(msgs) == 2
        assert msgs[0]["role"] == "user"
        assert msgs[1]["role"] == "assistant"
        user_msg_id = msgs[0]["id"]

        provider.reply = "Jawaban ulang"
        regen = await client.post(
            f"/conversations/{conv_id}/regenerate",
            json={},
            headers={"X-CSRF-Token": csrf},
        )
        assert regen.status_code == 200
        msgs_after_regen = (await client.get(f"/conversations/{conv_id}/messages")).json()
        assert len(msgs_after_regen) == 2
        assert "Jawaban ulang" in msgs_after_regen[1]["content"]

        provider.reply = "Jawaban sunting"
        edited = await client.post(
            f"/conversations/{conv_id}/messages/{user_msg_id}/edit",
            json={"content": "Halo revisi!"},
            headers={"X-CSRF-Token": csrf},
        )
        assert edited.status_code == 200
        msgs_after_edit = (await client.get(f"/conversations/{conv_id}/messages")).json()
        assert len(msgs_after_edit) == 2
        assert msgs_after_edit[0]["content"] == "Halo revisi!"
        assert "Jawaban sunting" in msgs_after_edit[1]["content"]
