"""Project labels are metadata intake grants, not executable target configuration."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import SecurityProject
from app.routes import artex_preview as route
from tests.test_artex_preview import GET, POST, PROJECT, SOURCE, TOKEN, payload
from tests.test_security_findings import login, switch

REGISTRY = "/admin/security/artex/projects"
BODY = {"project": PROJECT, "provenance": "synthetic", "reviewed": True}


async def test_registry_enforces_label_provenance_revocation_and_owner(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "_receipts", {})
    monkeypatch.setattr(route, "_last_accepted", None)
    assert (await client.get(REGISTRY)).status_code == 401
    owner_cookies, csrf = await login(client, db_session_factory, "owner@example.com", admin=True)
    owner = (await client.get("/auth/me")).json()["user"]["id"]
    settings = Settings(
        artex_status_owner_id=owner, artex_status_token="h" * 43,
        artex_findings_token=TOKEN, artex_findings_project=PROJECT,
        artex_findings_source_instance=SOURCE, artex_findings_registry_enabled=True,
    )
    monkeypatch.setattr(route, "get_settings", lambda: settings)
    now = datetime(2027, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(route, "_now", lambda: now)
    hdr = {
        "Authorization": "Bearer " + TOKEN, "Content-Type": "application/json",
        "X-Harness-Project": PROJECT,
    }
    assert (await client.get(REGISTRY)).json()["mode"] == "registry"
    assert (await client.post(POST, content=payload(), headers=hdr)).status_code == 403
    assert (await client.post(REGISTRY, json=BODY)).status_code == 403
    for extra in [
        {"project": "https://example.invalid"}, {"reviewed": 1}, {"reviewed": False},
        {"provenance": "unknown"}, {"target": "RAW_TEST_MARKER"}, {"user_id": owner},
    ]:
        bad = await client.post(REGISTRY, json={**BODY, **extra}, headers=csrf)
        assert bad.status_code == 422
        assert "RAW_TEST_MARKER" not in bad.text
    created = await client.post(REGISTRY, json=BODY, headers=csrf)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["source_instance"] == SOURCE
    assert (await client.post(REGISTRY, json=BODY, headers=csrf)).status_code == 409
    assert (await client.get("/users/me/export")).json()["security_projects"] == [row]
    assert (await client.post(
        POST, content=payload("operator-reviewed"), headers=hdr
    )).status_code == 403
    bad_header = {**hdr, "X-Harness-Project": "other"}
    assert (await client.post(POST, content=payload(), headers=bad_header)).status_code == 422
    assert (await client.post(POST, content=payload(), headers=hdr)).status_code == 202
    assert (await client.get(GET)).json()["state"] == "available"

    _, other_csrf = await login(client, db_session_factory, "other@example.com", admin=True)
    assert (await client.get(REGISTRY)).json()["projects"] == []
    assert (await client.post(REGISTRY, json=BODY, headers=other_csrf)).status_code == 403
    assert (await client.post(
        REGISTRY + "/remove", json={"id": row["id"], "confirm": True}, headers=other_csrf,
    )).status_code == 403
    assert (await client.get("/users/me/export")).json()["security_projects"] == []
    switch(client, owner_cookies)
    assert (await client.post(
        REGISTRY + "/remove", json={"id": row["id"], "confirm": False}, headers=csrf,
    )).status_code == 422
    assert (await client.post(
        REGISTRY + "/remove", json={"id": row["id"], "confirm": True}, headers=csrf,
    )).status_code == 204
    assert (await client.get(GET)).json()["state"] == "waiting"
    assert (await client.post(POST, content=payload(), headers=hdr)).status_code == 403
    recreated = await client.post(REGISTRY, json=BODY, headers=csrf)
    assert recreated.status_code == 201
    assert recreated.json()["id"] != row["id"]
    assert (await client.get(GET)).json()["state"] == "waiting"
    now += timedelta(seconds=11)
    assert (await client.post(POST, content=payload(), headers=hdr)).status_code == 202
    settings.artex_findings_registry_enabled = False
    assert (await client.get(REGISTRY)).json()["mode"] == "legacy"
    assert (await client.get(GET)).json()["state"] == "waiting"
    assert (await client.post(POST, content=payload(), headers=hdr)).status_code == 202
    assert (await client.delete("/users/me", headers=csrf)).status_code == 204
    async with db_session_factory() as db:
        assert await db.scalar(select(SecurityProject)) is None


async def test_registry_hard_capacity_and_multiple_project_labels(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "_receipts", {})
    monkeypatch.setattr(route, "_last_accepted", None)
    _, csrf = await login(client, db_session_factory, "owner@example.com", admin=True)
    owner = (await client.get("/auth/me")).json()["user"]["id"]
    monkeypatch.setattr(route, "get_settings", lambda: Settings(
        artex_status_owner_id=owner, artex_findings_token=TOKEN,
        artex_findings_source_instance=SOURCE, artex_findings_registry_enabled=True,
    ))
    for i in range(20):
        response = await client.post(REGISTRY, json={**BODY, "project": f"demo-{i}"}, headers=csrf)
        assert response.status_code == 201
    assert (await client.post(REGISTRY, json=BODY, headers=csrf)).status_code == 409
    assert len((await client.get(REGISTRY)).json()["projects"]) == 20
    raw: dict[str, Any] = json.loads(payload())
    raw["findings"][0]["project"] = "demo-19"
    assert (await client.post(
        POST, json=raw,
        headers={"Authorization": "Bearer " + TOKEN, "X-Harness-Project": "demo-19"},
    )).status_code == 202
    assert (await client.get(GET)).json()["preview"] == raw
