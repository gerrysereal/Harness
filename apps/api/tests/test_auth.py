from httpx import AsyncClient

from app.config import get_settings


async def test_signup_login_logout_and_csrf(client: AsyncClient) -> None:
    res = await client.post(
        "/auth/signup",
        json={
            "email": "Budi@Example.com",
            "password": "StrongPassword123",
            "display_name": "Budi",
        },
    )
    assert res.status_code == 201
    data = res.json()
    assert data["user"]["email"] == "budi@example.com"
    assert data["user"]["role"] == "user"
    csrf = data["csrf_token"]
    assert "httponly" in res.headers.get("set-cookie", "").lower()

    dup = await client.post(
        "/auth/signup",
        json={"email": "budi@example.com", "password": "StrongPassword123", "display_name": "B2"},
    )
    assert dup.status_code == 409

    # Logout without CSRF fails with 403
    no_csrf = await client.post("/auth/logout")
    assert no_csrf.status_code == 403

    # Logout with CSRF succeeds and invalidates session
    ok_logout = await client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
    assert ok_logout.status_code == 204
    assert (await client.get("/auth/me")).status_code == 401

    # Wrong password rejected, right password succeeds
    bad = await client.post(
        "/auth/login", json={"email": "budi@example.com", "password": "wrong"}
    )
    assert bad.status_code == 401

    good = await client.post(
        "/auth/login", json={"email": "budi@example.com", "password": "StrongPassword123"}
    )
    assert good.status_code == 200
    assert (await client.get("/auth/me")).status_code == 200


async def test_auth_rate_limit(client: AsyncClient) -> None:
    limit = get_settings().auth_rate_limit_max
    for _ in range(limit):
        r = await client.post(
            "/auth/login", json={"email": "nobody@example.com", "password": "nope"}
        )
        assert r.status_code == 401

    blocked = await client.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "nope"}
    )
    assert blocked.status_code == 429


async def test_user_export_and_delete(client: AsyncClient) -> None:
    signup = await client.post(
        "/auth/signup",
        json={"email": "sari@example.com", "password": "StrongPassword123", "display_name": "Sari"},
    )
    csrf = signup.json()["csrf_token"]
    conv = await client.post(
        "/conversations", json={"title": "Catatan"}, headers={"X-CSRF-Token": csrf}
    )
    conv_id = conv.json()["id"]
    await client.post(
        f"/conversations/{conv_id}/messages",
        json={"role": "user", "content": "Halo Harness"},
        headers={"X-CSRF-Token": csrf},
    )

    exported = await client.get("/users/me/export")
    assert exported.status_code == 200
    body = exported.json()
    assert len(body["conversations"]) == 1
    assert len(body["messages"]) == 1

    deleted = await client.delete("/users/me", headers={"X-CSRF-Token": csrf})
    assert deleted.status_code == 204
    assert (await client.get("/auth/me")).status_code == 401
