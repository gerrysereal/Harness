import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import ModelQueueManager, model_queue
from app.chat.budget import ChatTurn
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.db import get_db
from app.main import create_app
from app.models import ModelConfig, User
from app.security.rate_limit import auth_limiter


class _QuickProvider:
    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (model, messages, tools)
        yield DeltaEvent(content="Oke")
        yield DoneEvent(prompt_tokens=60, completion_tokens=40)


async def test_fifo_queue_ordering_and_cancel_promotion() -> None:
    q = ModelQueueManager()
    t1 = q.enqueue("m1", concurrency_limit=1)
    t2 = q.enqueue("m1", concurrency_limit=1)
    t3 = q.enqueue("m1", concurrency_limit=1)

    assert t1.granted is True
    assert q.position_of(t2) == 1
    assert q.position_of(t3) == 2

    c_positions: list[int] = []

    async def collect_t3() -> None:
        async for pos in t3.wait_positions():
            c_positions.append(pos)

    task_c = asyncio.create_task(collect_t3())
    await asyncio.sleep(0)
    assert c_positions == [2]

    # Cancel t2 while queued -> t3 advances from 2 to 1
    t2.release()
    await asyncio.sleep(0)
    assert c_positions == [2, 1]

    # Release t1 -> t3 gets slot (position 0)
    t1.release()
    await task_c
    assert c_positions == [2, 1, 0]
    t3.release()


async def test_rate_limit_daily_quota_and_usage_page(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()

    async with db_session_factory() as db:
        db.add(
            ModelConfig(
                id="small-cpu",
                display_name="Small CPU",
                base_url="http://127.0.0.1:11434/v1",
                concurrency_limit=1,
                enabled=True,
            )
        )
        await db.commit()

    test_app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_chat_provider] = lambda: _QuickProvider()
    transport = ASGITransport(app=test_app)

    async with (
        AsyncClient(transport=transport, base_url="http://test") as user_a,
        AsyncClient(transport=transport, base_url="http://test") as user_b,
    ):
        sa = await user_a.post(
            "/auth/signup",
            json={"email": "cap_a@example.com", "password": "Password123!", "display_name": "A"},
        )
        await user_b.post(
            "/auth/signup",
            json={"email": "cap_b@example.com", "password": "Password123!", "display_name": "B"},
        )
        csrf_a = sa.json()["csrf_token"]

        # Set strict per-user quota (150 tokens/day) and RPM (5)
        async with db_session_factory() as db:
            ua = await db.scalar(select(User).where(User.email == "cap_a@example.com"))
            assert ua is not None
            ua.daily_token_quota = 150
            ua.rate_limit_rpm = 5
            await db.commit()

        conv = await user_a.post(
            "/conversations", json={"title": "Tes Kuota"}, headers={"X-CSRF-Token": csrf_a}
        )
        conv_id = conv.json()["id"]

        # 1st chat: 100 tokens used (60 in + 40 out) -> OK
        r1 = await user_a.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Halo 1", "model_id": "small-cpu"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r1.status_code == 200

        # 2nd chat: 100 more tokens (total 200 >= 150) -> OK, now at/over quota
        r2 = await user_a.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Halo 2", "model_id": "small-cpu"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r2.status_code == 200

        # 3rd chat blocked by daily token quota (429)
        r3 = await user_a.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "Halo 3", "model_id": "small-cpu"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r3.status_code == 429
        assert "quota" in r3.json()["detail"].lower()

        # Check /usage/me for User A and isolation for User B
        usage_a = (await user_a.get("/usage/me")).json()
        assert usage_a["today_tokens_used"] == 200
        assert usage_a["daily_token_quota"] == 150
        assert usage_a["total_requests"] == 2
        assert usage_a["by_model"][0]["model_id"] == "small-cpu"
        assert len(usage_a["recent"]) == 2

        usage_b = (await user_b.get("/usage/me")).json()
        assert usage_b["today_tokens_used"] == 0
        assert usage_b["total_requests"] == 0

        # Raise User A's quota high, lower RPM to 1 -> verify RPM rate limit 429
        async with db_session_factory() as db:
            ua = await db.scalar(select(User).where(User.email == "cap_a@example.com"))
            assert ua is not None
            ua.daily_token_quota = 500_000
            ua.rate_limit_rpm = 1
            await db.commit()
        user_chat_limiter.reset()

        ok_rpm = await user_a.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "RPM 1", "model_id": "small-cpu"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert ok_rpm.status_code == 200
        hit_rpm = await user_a.post(
            f"/conversations/{conv_id}/chat",
            json={"content": "RPM 2", "model_id": "small-cpu"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert hit_rpm.status_code == 429
