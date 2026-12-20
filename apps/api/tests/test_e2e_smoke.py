from collections.abc import AsyncGenerator, AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.budget import ChatTurn
from app.chat.provider import DeltaEvent, DoneEvent, StreamEvent
from app.chat.service import get_chat_provider
from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.models import ModelConfig
from app.security.rate_limit import auth_limiter


class _SmokeProvider:
    async def stream_chat(
        self,
        model: ModelConfig,
        messages: list[ChatTurn],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _ = (model, messages, tools)
        yield DeltaEvent(content="Siap membantu.")
        yield DoneEvent(prompt_tokens=25, completion_tokens=10)


async def test_production_startup_guards_and_security_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_SECRET_KEY", "dev-only-change-in-production")
    monkeypatch.setenv("MODEL_KEY_ENCRYPTION_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError):
            create_app()

        monkeypatch.setenv("APP_SECRET_KEY", "a" * 40)
        monkeypatch.setenv("MODEL_KEY_ENCRYPTION_KEY", Fernet.generate_key().decode())
        monkeypatch.setenv("CORS_ORIGINS", "https://harness.example.com")
        get_settings.cache_clear()

        prod_app = create_app()
        async with AsyncClient(
            transport=ASGITransport(app=prod_app), base_url="https://harness.example.com"
        ) as ac:
            health = await ac.get("/healthz")
            assert health.status_code == 200
            assert "strict-transport-security" in health.headers
            assert "content-security-policy" in health.headers
            assert "permissions-policy" in health.headers
            assert (await ac.get("/docs")).status_code == 404
    finally:
        get_settings.cache_clear()


async def test_full_end_to_end_smoke_flow(
    db_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "boss@example.com")
    get_settings.cache_clear()

    test_app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    test_app.dependency_overrides[get_chat_provider] = lambda: _SmokeProvider()
    transport = ASGITransport(app=test_app)

    try:
        async with (
            AsyncClient(transport=transport, base_url="http://test") as admin_c,
            AsyncClient(transport=transport, base_url="http://test") as user_c,
            AsyncClient(transport=transport, base_url="http://test") as api_c,
        ):
            adm = await admin_c.post(
                "/auth/signup",
                json={"email": "boss@example.com", "password": "Password123!", "display_name": "B"},
            )
            csrf_adm = adm.json()["csrf_token"]
            assert (
                await admin_c.post(
                    "/admin/models",
                    json={
                        "id": "smoke-llm",
                        "display_name": "Smoke LLM",
                        "base_url": "http://127.0.0.1:11434/v1",
                        "api_key": "sk-smoke",
                        "supports_tools": True,
                    },
                    headers={"X-CSRF-Token": csrf_adm},
                )
            ).status_code == 201
            assert (
                await admin_c.patch(
                    "/admin/tools",
                    json={"calculator": True},
                    headers={"X-CSRF-Token": csrf_adm},
                )
            ).status_code == 200

            usr = await user_c.post(
                "/auth/signup",
                json={"email": "e2e@example.com", "password": "Password123!", "display_name": "U"},
            )
            csrf_u = usr.json()["csrf_token"]

            up = await user_c.post(
                "/files",
                files={"file": ("notes.txt", b"Agenda rapat minggu depan.", "text/plain")},
                headers={"X-CSRF-Token": csrf_u},
            )
            assert up.status_code == 201
            file_id = up.json()["id"]
            assert any(tmp_path.rglob("*.txt"))

            conv = await user_c.post(
                "/conversations", json={"title": "Rapat"}, headers={"X-CSRF-Token": csrf_u}
            )
            conv_id = conv.json()["id"]
            await user_c.post(
                f"/conversations/{conv_id}/files/{file_id}", headers={"X-CSRF-Token": csrf_u}
            )

            chat = await user_c.post(
                f"/conversations/{conv_id}/chat",
                json={"content": "Ringkas catatan", "model_id": "smoke-llm"},
                headers={"X-CSRF-Token": csrf_u},
            )
            assert chat.status_code == 200
            assert "event: context_files" in chat.text
            assert "Siap membantu." in chat.text

            calc = await user_c.post(
                "/tools/calculate",
                json={"expression": "6 * 7"},
                headers={"X-CSRF-Token": csrf_u},
            )
            assert calc.status_code == 200 and calc.json()["output"] == "42"

            key = await user_c.post(
                "/api-keys", json={"name": "Smoke"}, headers={"X-CSRF-Token": csrf_u}
            )
            raw_key = key.json()["raw_key"]
            v1 = await api_c.post(
                "/v1/chat/completions",
                json={"model": "smoke-llm", "messages": [{"role": "user", "content": "Tes"}]},
                headers={"Authorization": f"Bearer {raw_key}"},
            )
            assert v1.status_code == 200

            usage = (await user_c.get("/usage/me")).json()
            assert usage["total_requests"] == 2

            exported = (await user_c.get("/users/me/export")).json()
            assert len(exported["conversations"]) == 1
            assert len(exported["files"]) == 1
            assert len(exported["usage"]) == 2

            del_res = await user_c.delete("/users/me", headers={"X-CSRF-Token": csrf_u})
            assert del_res.status_code == 204
            assert not any(tmp_path.rglob("*.txt"))
    finally:
        get_settings.cache_clear()
