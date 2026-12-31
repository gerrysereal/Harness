"""Offline health connector tests; no model, task or target calls."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.request import Request

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.evals import artex_status as worker
from app.routes import artex_status as route
from tests.test_security_findings import login, switch

POST = "/security/artex/status"
GET = "/admin/security/artex/status"
TOKEN = "x" * 43
URL = "https://harness.example.invalid/security/artex/status"
PAYLOAD = {"version": 1, "health": "ok"}


async def test_heartbeat_owner_auth_schema_freshness_and_rotation(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "_latest", None)
    monkeypatch.setattr(route, "get_settings", lambda: Settings())
    assert (await client.post(POST, json=PAYLOAD)).status_code == 404
    assert (await client.get(GET)).status_code == 401

    owner_cookies, _ = await login(client, db_session_factory, "owner@example.com", admin=True)
    owner = (await client.get("/auth/me")).json()["user"]["id"]
    settings = Settings(artex_status_owner_id=owner, artex_status_token=TOKEN)
    monkeypatch.setattr(route, "get_settings", lambda: settings)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(route, "_now", lambda: now)

    assert (await client.get(GET)).json()["state"] == "waiting"
    assert (await client.post(POST, json=PAYLOAD)).status_code == 401
    headers = {"Authorization": "Bearer " + TOKEN}
    for data in [
        {"version": True, "health": "ok"},
        {"version": 1, "health": "ok", "raw": "SENSITIVE_TEST_MARKER"},
        {"version": 2, "health": "ok"},
        {"version": 1, "health": "unknown"},
    ]:
        bad = await client.post(POST, json=data, headers=headers)
        assert bad.status_code == 422
        assert "SENSITIVE_TEST_MARKER" not in bad.text
    bad = await client.post(
        POST, content='{"version":1,"health":"ok","health":"unavailable"}',
        headers={**headers, "Content-Type": "application/json"},
    )
    assert bad.status_code == 422
    bad = await client.post(
        POST, content=" " * 257, headers={**headers, "Content-Type": "application/json"},
    )
    assert bad.status_code == 413
    assert (await client.get(GET)).json()["state"] == "waiting"
    assert (await client.post(POST, json=PAYLOAD, headers=headers)).status_code == 202
    status = await client.get(GET)
    assert status.json() == {
        "state": "healthy", "received_at": "2027-01-01T00:00:00Z", "stale_after_seconds": 180,
    }
    assert status.headers["Cache-Control"] == "private, no-store"
    assert (await client.post(POST, json=PAYLOAD, headers=headers)).status_code == 429

    await login(client, db_session_factory, "other-admin@example.com", admin=True)
    assert (await client.get(GET)).json()["state"] == "disabled"
    await login(client, db_session_factory, "normal@example.com", admin=False)
    assert (await client.get(GET)).status_code == 403
    switch(client, owner_cookies)
    now += timedelta(seconds=181)
    assert (await client.get(GET)).json()["state"] == "stale"
    assert (await client.post(
        POST, json={"version": 1, "health": "unavailable"}, headers=headers
    )).status_code == 202
    assert (await client.get(GET)).json()["state"] == "unavailable"
    settings = Settings(artex_status_owner_id=owner, artex_status_token="y" * 43)
    assert (await client.get(GET)).json()["state"] == "waiting"
    assert (await client.post(POST, json=PAYLOAD, headers=headers)).status_code == 401


def test_worker_fixed_health_and_only_two_report_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[Request] = []

    class Response:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self.body = body

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *_args: Any) -> None:
            pass

        def read(self, n: int) -> bytes:
            return self.body[:n]

    class Opener:
        def open(self, request: Request, timeout: int) -> Response:
            assert timeout == 5
            requests.append(request)
            if request.full_url == worker.HEALTH_URL:
                assert not request.has_header("Authorization")
                assert request.get_method() == "GET"
                return Response(200, b'{"ok":true,"ignored":"SECRET"}')
            assert request.full_url == URL
            assert request.get_method() == "POST"
            return Response(202, b"")

    monkeypatch.setattr(worker, "build_opener", lambda *_args: Opener())
    assert worker.read_health() == "ok"
    assert worker.send_status(URL, TOKEN, "ok")
    assert len(requests) == 2
    assert json.loads(requests[1].data or b"") == PAYLOAD
    assert requests[1].get_header("Authorization") == "Bearer " + TOKEN
    for bad in [
        "http://harness.example.invalid/security/artex/status",
        "https://example.invalid/api/anything",
        "https://x:y@example.invalid/security/artex/status",
        URL + "?target=example.invalid", URL + "#anything",
    ]:
        assert not worker.send_status(bad, TOKEN, "ok")
    assert len(requests) == 2


def test_worker_unavailable_and_no_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    from urllib.error import URLError

    class OfflineOpener:
        def open(self, _request: Request, timeout: int) -> None:
            assert timeout == 5
            raise URLError("SENSITIVE_ERROR")

    monkeypatch.setattr(worker, "build_opener", lambda *_args: OfflineOpener())
    assert worker.read_health() == "unavailable"
    assert not worker.send_status(URL, TOKEN, "unavailable")
    assert worker.NoRedirect().redirect_request(
        Request(worker.HEALTH_URL), object(), 302, "redirect", object(), URL
    ) is None
