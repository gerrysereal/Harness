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
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models import ModelConfig
from app.routes.my_models import detect_model_group
from app.security.rate_limit import auth_limiter


class _UpstreamSpyProvider:
    def __init__(self) -> None:
        self.last_upstream_model_id: str | None = None

    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (messages, tools)
        self.last_upstream_model_id = model.effective_upstream_id
        yield DeltaEvent(content="Halo dari BYOK!")
        yield DoneEvent(prompt_tokens=12, completion_tokens=5)


def test_detect_model_group_families() -> None:
    assert detect_model_group("deepseek-v4-pro") == "Model DeepSeek"
    assert detect_model_group("glm-5.3-flash") == "Model GLM"
    assert detect_model_group("kimi-k2.8") == "Model Kimi"
    assert detect_model_group("mimo-v2.6-pro") == "Model Mimo"
    assert detect_model_group("qwen3-coder:30b") == "Model Qwen"


@pytest.mark.asyncio
async def test_user_byok_isolation_and_batch_grouping(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.com")
    get_settings.cache_clear()

    spy = _UpstreamSpyProvider()
    app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_chat_provider] = lambda: spy

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client_a:
        s_a = await client_a.post(
            "/auth/signup",
            json={
                "email": "usera@example.com",
                "password": "Password123!",
                "display_name": "UserA",
            },
        )
        assert s_a.status_code == 201
        csrf_a = s_a.json()["csrf_token"]

        batch_resp = await client_a.post(
            "/my-models/batch",
            json={
                "base_url": "https://buatsimpel.id/v1",
                "api_key": "sk-usera-secret-key",
                "group_name": "Model DeepSeek",
                "models": [
                    {"id": "deepseek-v4-pro", "display_name": "DeepSeek V4 Pro"},
                    {"id": "deepseek-v4-flash", "display_name": "DeepSeek V4 Flash"},
                ],
            },
            headers={"X-CSRF-Token": csrf_a},
        )
        assert batch_resp.status_code == 201
        created = batch_resp.json()
        assert len(created) == 2
        pro_id = created[0]["id"]
        assert created[0]["upstream_model_id"] == "deepseek-v4-pro"
        assert "DeepSeek" in created[0]["group_name"]

        # User A sees their 2 BYOK models in /models and can chat using real upstream_model_id
        models_a = (await client_a.get("/models")).json()
        assert len(models_a) == 2
        conv = await client_a.post(
            "/conversations", json={"title": "BYOK"}, headers={"X-CSRF-Token": csrf_a}
        )
        chat_res = await client_a.post(
            f"/conversations/{conv.json()['id']}/chat",
            json={"content": "Halo!", "model_id": pro_id},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert chat_res.status_code == 200
        assert spy.last_upstream_model_id == "deepseek-v4-pro"

        # User B must NOT see or use or delete User A's BYOK models (zero IDOR)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client_b:
            s_b = await client_b.post(
                "/auth/signup",
                json={
                    "email": "userb@example.com",
                    "password": "Password123!",
                    "display_name": "UserB",
                },
            )
            csrf_b = s_b.json()["csrf_token"]
            assert (await client_b.get("/models")).json() == []
            assert (await client_b.get("/my-models")).json() == []

            conv_b = await client_b.post(
                "/conversations", json={"title": "IDOR"}, headers={"X-CSRF-Token": csrf_b}
            )
            idor_chat = await client_b.post(
                f"/conversations/{conv_b.json()['id']}/chat",
                json={"content": "Steal key", "model_id": pro_id},
                headers={"X-CSRF-Token": csrf_b},
            )
            assert idor_chat.status_code == 404

            idor_del = await client_b.delete(
                f"/my-models/{pro_id}", headers={"X-CSRF-Token": csrf_b}
            )
            assert idor_del.status_code == 404

        # User A can delete their own BYOK model
        del_a = await client_a.delete(
            f"/my-models/{pro_id}", headers={"X-CSRF-Token": csrf_a}
        )
        assert del_a.status_code == 204
        assert len((await client_a.get("/my-models")).json()) == 1
