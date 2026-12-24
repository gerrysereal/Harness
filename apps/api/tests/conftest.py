from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.capacity.limits import user_chat_limiter
from app.capacity.queue import model_queue
from app.chat.optimizer import response_cache, semantic_cache, tool_result_cache
from app.chat.router import model_health
from app.db import Base, get_db
from app.main import create_app
from app.security.guard import guard_cooldown
from app.security.rate_limit import auth_limiter


@pytest.fixture
async def db_session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
async def client(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    auth_limiter.reset()
    user_chat_limiter.reset()
    model_queue.reset()
    response_cache.clear()
    semantic_cache.clear()
    tool_result_cache.clear()
    model_health.reset()
    guard_cooldown.reset()
    test_app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    test_app.dependency_overrides.clear()
