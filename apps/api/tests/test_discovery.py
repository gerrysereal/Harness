import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat.discovery import discover_provider_models, sync_provider_models
from app.models import ModelConfig, ModelProvider
from app.security.crypto import encrypt_secret


async def test_ollama_discovery_reads_active_ps_context_and_filters_embeddings() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen3-coder:30b",
                            "details": {"context_length": 262144},
                            "capabilities": ["completion", "tools"],
                        },
                        {
                            "name": "nomic-embed-text:latest",
                            "details": {"context_length": 8192},
                            "capabilities": ["embedding"],
                        },
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen3-coder:30b", "context_length": 16384}]},
            )
        return httpx.Response(404)

    models = await discover_provider_models(
        base_url="https://ollama.example/v1",
        transport=httpx.MockTransport(handler),
    )
    assert len(models) == 1
    assert models[0].id == "qwen3-coder:30b"
    assert models[0].context_limit == 16384
    assert models[0].supports_tools is True


async def test_openai_api_discovery_and_sync_lifecycle(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    remote_ids = ["deepseek-chat", "deepseek-reasoner", "text-embedding-3-small"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": mid, "context_length": 65536}
                        for mid in remote_ids
                    ]
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with db_session_factory() as db:
        provider = ModelProvider(
            name="DeepSeek API",
            kind="openai",
            base_url="https://api.deepseek.com/v1",
            api_key_encrypted=encrypt_secret("sk-test"),
            default_concurrency=4,
            auto_sync=True,
            enabled=True,
        )
        db.add(provider)
        await db.commit()
        await db.refresh(provider)

        r1 = await sync_provider_models(db, provider, transport=transport)
        assert r1.error is None
        assert r1.added == 2
        assert r1.synced == 2

        rows = (await db.scalars(select(ModelConfig))).all()
        assert {m.id for m in rows} == {"deepseek-chat", "deepseek-reasoner"}
        assert all(m.provider_name == "DeepSeek API" and m.temperature == 0.3 for m in rows)

        # Remove one model upstream -> re-sync auto-disables it
        remote_ids[:] = ["deepseek-chat"]
        r2 = await sync_provider_models(db, provider, transport=transport)
        assert r2.disabled == 1
        reasoner = await db.get(ModelConfig, "deepseek-reasoner")
        assert reasoner is not None and reasoner.enabled is False
