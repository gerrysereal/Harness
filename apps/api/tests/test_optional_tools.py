from collections.abc import AsyncGenerator

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db import get_db
from app.main import create_app
from app.security.rate_limit import auth_limiter
from app.tools.calculator import safe_calculate
from app.tools.web import SSRFBlockedError, run_web_fetch, run_web_search, validate_public_url


def test_calculator_safe_and_blocks_injection() -> None:
    assert safe_calculate("(2 + 3) * sqrt(16)") == "20"
    assert safe_calculate("round(pi, 2)") == "3.14"

    for bad in (
        "__import__('os').system('id')",
        "().__class__.__base__",
        "9 ** 9999",
        "open('/etc/passwd')",
    ):
        with pytest.raises(ValueError):
            safe_calculate(bad)


async def test_ssrf_blocks_private_loopback_link_local_and_redirects() -> None:
    for blocked_url in (
        "http://127.0.0.1/secret",
        "http://localhost:8000/healthz",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.1.5/",
        "http://[::1]/",
        "file:///etc/passwd",
    ):
        with pytest.raises(SSRFBlockedError):
            await validate_public_url(blocked_url)

    def fake_resolver(host: str) -> list[str]:
        if host == "public.example":
            return ["93.184.216.34"]
        if host == "internal.example":
            return ["10.0.0.5"]
        return ["93.184.216.34"]

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://public.example/redirect-to-private":
            return httpx.Response(302, headers={"location": "http://internal.example/secret"})
        if str(request.url) == "https://public.example/page":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=(
                    "<html><script>evil()</script>"
                    "<body><h1>Judul</h1><p>Isi aman</p></body></html>"
                ),
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<div>Hasil A</div>")

    transport = httpx.MockTransport(handler)

    # Redirect to private IP blocked
    with pytest.raises(SSRFBlockedError):
        await run_web_fetch(
            "https://public.example/redirect-to-private",
            transport=transport,
            resolver=fake_resolver,
        )

    # Public fetch strips script and wraps in <untrusted_data>
    fetched = await run_web_fetch(
        "https://public.example/page", transport=transport, resolver=fake_resolver
    )
    assert fetched.startswith('<untrusted_data source="web_fetch:https://public.example/page">')
    assert "Judul" in fetched
    assert "evil()" not in fetched

    # Web search wraps output in <untrusted_data>
    searched = await run_web_search("harness", transport=transport, resolver=fake_resolver)
    assert '<untrusted_data source="web_search:harness">' in searched
    assert "Hasil A" in searched


async def test_admin_tool_toggles_default_disabled(
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_limiter.reset()
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "tadmin@example.com")
    get_settings.cache_clear()

    test_app = create_app()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with db_session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db] = _override_db
    transport = ASGITransport(app=test_app)

    try:
        async with (
            AsyncClient(transport=transport, base_url="http://test") as admin_c,
            AsyncClient(transport=transport, base_url="http://test") as user_c,
        ):
            adm = await admin_c.post(
                "/auth/signup",
                json={
                    "email": "tadmin@example.com",
                    "password": "Password123!",
                    "display_name": "Admin",
                },
            )
            usr = await user_c.post(
                "/auth/signup",
                json={
                    "email": "tuser@example.com",
                    "password": "Password123!",
                    "display_name": "User",
                },
            )
            csrf_admin = adm.json()["csrf_token"]
            csrf_user = usr.json()["csrf_token"]

            # Disabled by default -> 403
            assert (
                await user_c.post(
                    "/tools/calculate",
                    json={"expression": "2 + 2"},
                    headers={"X-CSRF-Token": csrf_user},
                )
            ).status_code == 403
            assert (
                await user_c.post(
                    "/tools/web_fetch",
                    json={"url": "https://example.com"},
                    headers={"X-CSRF-Token": csrf_user},
                )
            ).status_code == 403
            assert (
                await user_c.post(
                    "/tools/web_search",
                    json={"query": "test"},
                    headers={"X-CSRF-Token": csrf_user},
                )
            ).status_code == 403

            # Regular user cannot view/change toggles
            assert (await user_c.get("/admin/tools")).status_code == 403

            # Admin enables calculator -> works for user
            toggled = await admin_c.patch(
                "/admin/tools",
                json={"calculator": True},
                headers={"X-CSRF-Token": csrf_admin},
            )
            assert toggled.status_code == 200
            assert toggled.json() == {"calculator": True, "web_fetch": False, "web_search": False}

            calc_ok = await user_c.post(
                "/tools/calculate",
                json={"expression": "10 * 5"},
                headers={"X-CSRF-Token": csrf_user},
            )
            assert calc_ok.status_code == 200
            assert calc_ok.json()["output"] == "50"
    finally:
        get_settings.cache_clear()
