from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_healthz_returns_ok_and_security_headers() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/healthz")

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"


async def test_readyz_returns_ready() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/readyz")

    assert res.status_code == 200
    assert res.json() == {"status": "ready"}


def test_async_database_url_normalizes_postgres_and_sslmode() -> None:
    from app.config import Settings

    s = Settings(
        database_url="postgres://u:p@db.host:5432/harness?sslmode=require&channel_binding=require"
    )
    assert s.async_database_url == "postgresql+asyncpg://u:p@db.host:5432/harness?ssl=require"
