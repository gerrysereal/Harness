"""Offline tests of separate project inboxes and strict selection."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.routes import artex_preview as route
from tests.test_artex_preview import GET, POST, SOURCE, TOKEN, payload
from tests.test_artex_project_registry import BODY, REGISTRY
from tests.test_security_findings import login, switch

LIST = "/admin/security/artex/inbox"


async def test_project_batches_do_not_overwrite_and_are_privately_scoped(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "_receipts", {})
    monkeypatch.setattr(route, "_last_accepted", None)
    assert (await client.get(LIST)).status_code == 401
    owner_cookies, csrf = await login(client, db_session_factory, "owner@example.com", admin=True)
    owner = (await client.get("/auth/me")).json()["user"]["id"]
    settings = Settings(
        artex_status_owner_id=owner, artex_findings_token=TOKEN,
        artex_findings_source_instance=SOURCE, artex_findings_registry_enabled=True,
    )
    monkeypatch.setattr(route, "get_settings", lambda: settings)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(route, "_now", lambda: now)
    a = await client.post(REGISTRY, json={**BODY, "project": "demo-a"}, headers=csrf)
    b = await client.post(REGISTRY, json={**BODY, "project": "demo-b"}, headers=csrf)
    assert a.status_code == b.status_code == 201

    async def send(project: str, finding_id: str) -> int:
        raw = json.loads(payload())
        raw["findings"][0].update({
            "project": project, "finding_id": f"artex-{finding_id}",
            "title": f"ARTEX finding #{finding_id}",
        })
        return (await client.post(POST, json=raw, headers={
            "Authorization": "Bearer " + TOKEN, "X-Harness-Project": project,
        })).status_code

    assert (await client.get(LIST)).json() == {
        "mode": "registry", "projects": [
            {"project": p, "state": "waiting", "received_at": None, "count": 0}
            for p in ("demo-a", "demo-b")
        ],
    }
    assert await send("demo-a", "42") == 202
    assert await send("demo-b", "43") == 429  # single connector rate limit
    now += timedelta(seconds=11)
    assert await send("demo-b", "43") == 202
    summary = await client.get(LIST)
    assert summary.headers["cache-control"] == "private, no-store"
    assert [p["count"] for p in summary.json()["projects"]] == [1, 1]
    assert "findings" not in summary.text and "ARTEX finding" not in summary.text
    assert (await client.get(GET, params={"project": "demo-a"})).json()[
        "preview"
    ]["findings"][0]["finding_id"] == "artex-42"
    assert (await client.get(GET, params={"project": "demo-b"})).json()[
        "preview"
    ]["findings"][0]["finding_id"] == "artex-43"
    assert (await client.get(GET, params={"project": "unknown"})).json()["preview"] is None
    await login(client, db_session_factory, "other@example.com", admin=True)
    assert (await client.get(LIST)).json() == {"mode": "disabled", "projects": []}
    switch(client, owner_cookies)

    # A expires independently of B and retains no underlying preview in memory.
    now += timedelta(seconds=890)
    status = {p["project"]: p for p in (await client.get(LIST)).json()["projects"]}
    assert status["demo-a"]["state"] == "expired"
    assert status["demo-b"]["state"] == "available"
    assert route._receipts["demo-a"].preview is None
    assert (await client.get(GET, params={"project": "demo-a"})).json()["state"] == "expired"
    assert (await client.post(
        REGISTRY + "/remove", json={"id": b.json()["id"], "confirm": True}, headers=csrf,
    )).status_code == 204
    assert (await client.get(GET, params={"project": "demo-b"})).json()["state"] == "waiting"
    assert "demo-b" not in route._receipts
    assert await send("demo-b", "43") == 403
    assert await send("demo-a", "44") == 202
    assert (await client.get("/admin/security/findings")).json()["findings"] == []
    settings.artex_findings_source_instance = "new-source"
    assert (await client.get(LIST)).json()["projects"] == []
    assert route._receipts == {}
