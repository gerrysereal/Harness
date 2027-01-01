"""Offline reviewed metadata preview transport tests."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.request import Request

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.evals import artex_findings_sync as sync
from app.evals.artex_metadata import convert_export
from app.routes import artex_preview as route
from tests.test_security_findings import login, switch

POST = "/security/artex/preview"
GET = "/admin/security/artex/preview"
TOKEN = "f" * 43
URL = "https://harness.example.invalid/security/artex/preview"
PROJECT = "synthetic-lab"
SOURCE = "artex-demo"
NATIVE = [{
    "id": "42", "finding_id": "42", "severity": "medium", "status": "pending",
    "traffic_count": 0, "evidence_version": 0, "ts": "2026-12-31T00:00:00Z",
    "evidence": "PRIVATE_TEST_RAW_MARKER",
}]


def payload(provenance: str = "synthetic") -> bytes:
    return convert_export(
        json.dumps(NATIVE).encode(), project=PROJECT, source_instance=SOURCE,
        provenance=provenance,
    )


async def test_inbox_is_scoped_bounded_expiring_and_not_persisted(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(route, "_receipts", {})
    monkeypatch.setattr(route, "_last_accepted", None)
    settings = Settings()
    monkeypatch.setattr(route, "get_settings", lambda: settings)
    assert (await client.get(GET)).status_code == 401
    headers = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
    assert (await client.post(POST, content=payload(), headers=headers)).status_code == 404
    owner_cookies, _ = await login(client, db_session_factory, "owner@example.com", admin=True)
    owner = (await client.get("/auth/me")).json()["user"]["id"]
    settings = Settings(
        artex_status_owner_id=owner, artex_status_token="h" * 43,
        artex_findings_token=TOKEN, artex_findings_project=PROJECT,
        artex_findings_source_instance=SOURCE,
    )
    now = datetime(2027, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(route, "_now", lambda: now)
    assert (await client.get(GET)).json()["state"] == "waiting"
    assert (await client.post(POST, content=payload())).status_code == 401
    for change in [
        {"project": "other"}, {"source_instance": "different"},
        {"title": "PRIVATE_TEST_RAW_MARKER"},
        {"summary": "PRIVATE_TEST_RAW_MARKER"}, {"remediation": "arbitrary"},
        {"observed_at_utc": "2026-02-30T00:00:00Z"}, {"raw": "PRIVATE_TEST_RAW_MARKER"},
    ]:
        invalid = json.loads(payload())
        invalid["findings"][0].update(change)
        response = await client.post(POST, json=invalid, headers=headers)
        assert response.status_code == 422 and "PRIVATE_TEST_RAW_MARKER" not in response.text
    assert (await client.post(
        POST, content=b" " * (sync.MAX_BYTES + 1), headers=headers,
    )).status_code == 413
    assert (await client.post(
        POST, content=b'{"schema_version":1,"schema_version":1}', headers=headers,
    )).status_code == 422
    assert (await client.post(POST, content=payload(), headers=headers)).status_code == 202
    received = await client.get(GET)
    assert received.headers["cache-control"] == "private, no-store"
    assert received.json()["state"] == "available"
    assert received.json()["preview"] == json.loads(payload())
    assert "PRIVATE_TEST_RAW_MARKER" not in received.text
    assert (await client.get("/admin/security/findings")).json()["findings"] == []
    assert (await client.post(POST, content=payload(), headers=headers)).status_code == 429
    await login(client, db_session_factory, "other@example.com", admin=True)
    assert (await client.get(GET)).json()["state"] == "disabled"
    assert (await client.get(GET)).json()["preview"] is None
    await login(client, db_session_factory, "normal@example.com", admin=False)
    assert (await client.get(GET)).status_code == 403
    switch(client, owner_cookies)
    now += timedelta(seconds=901)
    assert (await client.get(GET)).json()["state"] == "expired"
    assert (await client.get(GET)).json()["preview"] is None
    assert (await client.post(POST, content=payload(), headers=headers)).status_code == 202
    settings.artex_findings_project = "other"
    assert (await client.get(GET)).json()["state"] == "waiting"
    settings.artex_findings_token = SecretStr("h" * 43)
    assert (await client.get(GET)).json()["state"] == "disabled"


def test_worker_validates_before_post_no_raw_or_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Request] = []

    class Response:
        status = 202

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *_args: Any) -> None:
            pass

    class Opener:
        def open(self, req: Request, timeout: int) -> Response:
            assert timeout == 10
            sent.append(req)
            return Response()

    monkeypatch.setattr(sync, "build_opener", lambda *_args: Opener())
    assert sync.send_preview(URL, TOKEN, payload(), PROJECT, SOURCE)
    assert sent[0].full_url == URL and sent[0].get_method() == "POST"
    assert sent[0].get_header("Authorization") == "Bearer " + TOKEN
    assert json.loads(sent[0].data or b"") == json.loads(payload())
    assert b"PRIVATE_TEST_RAW_MARKER" not in (sent[0].data or b"")
    assert not sync.send_preview(URL, TOKEN, b"{}", PROJECT, SOURCE)
    assert not sync.send_preview(URL, TOKEN, payload(), "other", SOURCE)
    assert not sync.send_preview(URL + "?redirect=1", TOKEN, payload(), PROJECT, SOURCE)
    assert not sync.send_preview(URL.replace("https:", "http:"), TOKEN, payload(), PROJECT, SOURCE)
    assert len(sent) == 1
    assert sync.NoRedirect().redirect_request(
        Request(URL), object(), 302, "redirect", object(), URL
    ) is None


def test_canonical_rejects_duplicates_mixed_provenance_and_raw_export() -> None:
    raw = payload()
    obj = json.loads(raw)
    obj["findings"].append(obj["findings"][0].copy())
    with pytest.raises(ValueError):
        sync.validate_preview(json.dumps(obj).encode(), PROJECT, SOURCE)
    obj["findings"][1]["finding_id"] = "artex-43"
    obj["findings"][1]["title"] = "ARTEX finding #43"
    obj["findings"][1]["provenance"] = "operator-reviewed"
    with pytest.raises(ValueError):
        sync.validate_preview(json.dumps(obj).encode(), PROJECT, SOURCE)
    with pytest.raises(ValueError):
        sync.validate_preview(json.dumps(NATIVE).encode(), PROJECT, SOURCE)
    assert sync.validate_preview(payload("operator-reviewed"), PROJECT, SOURCE)["findings"]
