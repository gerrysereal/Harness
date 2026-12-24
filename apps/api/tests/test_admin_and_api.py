from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models import ApiKey, ModelConfig
from app.security.rate_limit import auth_limiter


class _ApiV1Provider:
    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (model, messages, tools)
        yield DeltaEvent(content="Halo ")
        yield DeltaEvent(content="API!")
        yield DoneEvent(prompt_tokens=30, completion_tokens=20)


async def test_admin_rbac_models_keys_and_openai_v1(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@example.com")
    monkeypatch.setenv("API_ENFORCE_ESTIMATED_QUOTA", "false")
    get_settings.cache_clear()

    test_app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_chat_provider] = lambda: _ApiV1Provider()
    transport = ASGITransport(app=test_app)

    try:
        async with (
            AsyncClient(transport=transport, base_url="http://test") as admin_c,
            AsyncClient(transport=transport, base_url="http://test") as user_c,
            AsyncClient(transport=transport, base_url="http://test") as anon_c,
        ):
            adm = await admin_c.post(
                "/auth/signup",
                json={
                    "email": "admin@example.com",
                    "password": "Password123!",
                    "display_name": "Admin",
                },
            )
            assert adm.json()["user"]["role"] == "admin"
            csrf_admin = adm.json()["csrf_token"]
            admin_id = adm.json()["user"]["id"]

            usr = await user_c.post(
                "/auth/signup",
                json={
                    "email": "user@example.com",
                    "password": "Password123!",
                    "display_name": "User",
                },
            )
            assert usr.json()["user"]["role"] == "user"
            csrf_user = usr.json()["csrf_token"]
            user_id = usr.json()["user"]["id"]

            # Regular user blocked from all /admin endpoints (403)
            assert (await user_c.get("/admin/users")).status_code == 403
            assert (await user_c.get("/admin/models")).status_code == 403
            assert (await user_c.get("/admin/usage")).status_code == 403

            # Admin creates a model with an encrypted API key
            m_res = await admin_c.post(
                "/admin/models",
                json={
                    "id": "qwen-api",
                    "display_name": "Qwen API",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key": "sk-upstream-secret",
                    "context_limit": 4096,
                    "max_output": 512,
                    "concurrency_limit": 1,
                    "enabled": True,
                },
                headers={"X-CSRF-Token": csrf_admin},
            )
            assert m_res.status_code == 201
            assert m_res.json()["has_api_key"] is True
            assert "sk-upstream-secret" not in m_res.text

            # Admin sets tight quota (80 tokens/day) on regular user
            q_res = await admin_c.patch(
                f"/admin/users/{user_id}",
                json={"daily_token_quota": 80, "rate_limit_rpm": 10},
                headers={"X-CSRF-Token": csrf_admin},
            )
            assert q_res.status_code == 200
            assert q_res.json()["daily_token_quota"] == 80

            # Admin cannot disable own account
            self_dis = await admin_c.patch(
                f"/admin/users/{admin_id}",
                json={"is_active": False},
                headers={"X-CSRF-Token": csrf_admin},
            )
            assert self_dis.status_code == 400

            # User creates a per-user API key; raw key is hashed in DB
            k_res = await user_c.post(
                "/api-keys", json={"name": "CLI"}, headers={"X-CSRF-Token": csrf_user}
            )
            assert k_res.status_code == 201
            raw_key = k_res.json()["raw_key"]
            key_id = k_res.json()["id"]
            assert raw_key.startswith("hrn_")

            async with db_session_factory() as db:
                stored = await db.scalar(select(ApiKey))
                assert stored is not None
                assert stored.key_hash != raw_key

            # IDOR: Admin (different user) cannot revoke user's key via /api-keys
            assert (
                await admin_c.delete(f"/api-keys/{key_id}", headers={"X-CSRF-Token": csrf_admin})
            ).status_code == 404

            # OpenAI /v1/models works with Bearer key
            bearer = {"Authorization": f"Bearer {raw_key}"}
            v1_models = await anon_c.get("/v1/models", headers=bearer)
            assert v1_models.status_code == 200
            assert v1_models.json()["data"][0]["id"] == "qwen-api"

            # OpenAI /v1/chat/completions non-streaming (50 tokens)
            c1 = await anon_c.post(
                "/v1/chat/completions",
                json={"model": "qwen-api", "messages": [{"role": "user", "content": "Halo"}]},
                headers=bearer,
            )
            assert c1.status_code == 200
            assert c1.json()["choices"][0]["message"]["content"] == "Halo API!"
            assert c1.json()["usage"]["total_tokens"] == 50

            # OpenAI /v1/chat/completions streaming (50 more tokens -> 100 >= 80 quota)
            c2 = await anon_c.post(
                "/v1/chat/completions",
                json={
                    "model": "qwen-api",
                    "messages": [{"role": "user", "content": "Stream"}],
                    "stream": True,
                },
                headers=bearer,
            )
            assert c2.status_code == 200
            assert "chat.completion.chunk" in c2.text
            assert "data: [DONE]" in c2.text

            # 3rd /v1 request hits the exact same daily token quota -> 429!
            c3 = await anon_c.post(
                "/v1/chat/completions",
                json={"model": "qwen-api", "messages": [{"role": "user", "content": "Over"}]},
                headers=bearer,
            )
            assert c3.status_code == 429

            # Admin usage summary sees the 2 API calls
            adm_usage = (await admin_c.get("/admin/usage")).json()
            assert adm_usage["total_requests"] == 2
            assert adm_usage["recent"][0]["source"] == "api"

            # Admin disables user -> both session and API key rejected
            dis = await admin_c.patch(
                f"/admin/users/{user_id}",
                json={"is_active": False},
                headers={"X-CSRF-Token": csrf_admin},
            )
            assert dis.status_code == 200
            assert (await anon_c.get("/v1/models", headers=bearer)).status_code == 403
            assert (await user_c.get("/auth/me")).status_code == 401

            # Re-enable user, revoke key -> key rejected with 401
            await admin_c.patch(
                f"/admin/users/{user_id}",
                json={"is_active": True},
                headers={"X-CSRF-Token": csrf_admin},
            )
            rev = await user_c.delete(f"/api-keys/{key_id}", headers={"X-CSRF-Token": csrf_user})
            assert rev.status_code == 204
            assert (await anon_c.get("/v1/models", headers=bearer)).status_code == 401
    finally:
        get_settings.cache_clear()
