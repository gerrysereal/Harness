import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine

from app import db
from app.config import Settings
from app.main import app
from app.routes import health


@pytest.fixture
async def health_client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
def revision_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "_build_revision"
    monkeypatch.setattr(health, "_BUILD_REVISION_FILE", path)
    health.get_build_revision.cache_clear()
    yield path
    health.get_build_revision.cache_clear()


async def test_healthz_returns_ok_without_db(
    health_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_engine() -> None:
        raise AssertionError("liveness must not touch the database")

    monkeypatch.setattr(health, "get_engine", broken_engine)
    for url in ("/", "/healthz"):
        res = await health_client.get(url)
        assert res.status_code == 200
        assert res.json()["status"] == "ok"
        assert res.json()["revision"]
        assert res.headers["cache-control"] == "no-store"
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("value,expected", [
    (None, "unknown"),
    ("a" * 40, "a" * 40),
    ("b" * 64, "b" * 64),
    ("secret-or-invalid-value", "unknown"),
    ("é", "unknown"),
])
async def test_revision_is_baked_and_sanitized(
    health_client: AsyncClient, revision_file: Path, value: str | None, expected: str
) -> None:
    if value is not None:
        revision_file.write_text(value + "\n", encoding="utf-8")
    res = await health_client.get("/healthz")
    assert res.json()["revision"] == expected


async def test_readyz_checks_db_and_recovers_after_error(
    health_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        monkeypatch.setattr(health, "get_engine", lambda: engine)
        res = await health_client.get("/readyz")
        assert res.status_code == 200
        assert res.json() == {"status": "ready", "database": "ok"}
        assert res.headers["cache-control"] == "no-store"

        @asynccontextmanager
        async def unavailable() -> AsyncIterator[None]:
            raise OperationalError("secret SQL", {}, OSError("secret db address"))
            yield  # pragma: no cover

        monkeypatch.setattr(health, "get_engine", lambda: SimpleNamespace(connect=unavailable))
        res = await health_client.get("/readyz")
        assert res.status_code == 503
        assert res.json() == {"status": "not_ready", "database": "unavailable"}
        assert res.headers["cache-control"] == "no-store"
        assert "secret" not in res.text
        assert (await health_client.get("/healthz")).status_code == 200

        monkeypatch.setattr(health, "get_engine", lambda: engine)
        assert (await health_client.get("/readyz")).status_code == 200
    finally:
        await engine.dispose()


async def test_readyz_timeout_includes_checkout_and_recovers(
    health_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Actual async queue pool, not a simulated immediate failure. No external DB.
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'probe.db'}",
        pool_size=1, max_overflow=0, pool_timeout=5,
    )
    monkeypatch.setattr(health, "get_engine", lambda: engine)
    monkeypatch.setattr(health, "get_settings", lambda: Settings(db_readiness_timeout_sec=0.1))
    try:
        async with engine.connect():
            res = await asyncio.wait_for(health_client.get("/readyz"), timeout=2)
            assert res.status_code == 503
            assert (await health_client.get("/healthz")).status_code == 200
        assert (await health_client.get("/readyz")).status_code == 200
    finally:
        await engine.dispose()


async def test_readyz_query_timeout_releases_connection(
    health_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    released = asyncio.Event()
    started = asyncio.Event()

    async def slow_execute(_query: object) -> None:
        started.set()
        await asyncio.sleep(60)

    @asynccontextmanager
    async def connect() -> AsyncIterator[SimpleNamespace]:
        try:
            yield SimpleNamespace(execute=slow_execute)
        finally:
            released.set()

    monkeypatch.setattr(health, "get_engine", lambda: SimpleNamespace(connect=connect))
    monkeypatch.setattr(health, "get_settings", lambda: Settings(db_readiness_timeout_sec=0.1))
    res = await asyncio.wait_for(health_client.get("/readyz"), timeout=2)
    assert res.status_code == 503
    assert started.is_set()
    assert released.is_set()


def test_postgres_pool_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        database_url="postgresql://u:p@db.host:5432/harness",
        db_pool_size=3,
        db_max_overflow=1,
        db_pool_timeout_sec=4,
        db_connect_timeout_sec=3,
    )
    captured = {}

    def create_engine(url: str, **kwargs: object) -> object:
        captured.update(url=url, **kwargs)
        return object()

    monkeypatch.setattr(db, "get_settings", lambda: settings)
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "create_async_engine", create_engine)
    assert db.get_engine() is db.get_engine()
    assert captured == {
        "url": settings.async_database_url,
        "pool_pre_ping": True,
        "pool_recycle": 240,
        "pool_size": 3,
        "max_overflow": 1,
        "pool_timeout": 4,
        "connect_args": {"timeout": 3},
    }


def test_sqlite_pool_remains_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def create_engine(url: str, **kwargs: object) -> object:
        captured.update(url=url, **kwargs)
        return object()

    monkeypatch.setattr(db, "get_settings", lambda: Settings(
        database_url="sqlite+aiosqlite:///:memory:"
    ))
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setattr(db, "create_async_engine", create_engine)
    db.get_engine()
    assert captured == {"url": "sqlite+aiosqlite:///:memory:", "pool_pre_ping": True}


@pytest.mark.parametrize("kwargs", [
    {"db_pool_size": 0},
    {"db_max_overflow": -1},
    {"db_pool_timeout_sec": 0},
    {"db_connect_timeout_sec": 0},
    {"db_readiness_timeout_sec": 60},
])
def test_invalid_db_limits_are_rejected(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        Settings(**kwargs)


def test_async_database_url_normalizes_postgres_and_sslmode() -> None:
    s = Settings(
        database_url="postgres://u:p@db.host:5432/harness?sslmode=require&channel_binding=require"
    )
    assert s.async_database_url == "postgresql+asyncpg://u:p@db.host:5432/harness?ssl=require"
