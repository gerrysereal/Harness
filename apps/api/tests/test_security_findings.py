import json
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import SecurityFindingCollection, User

PATH = "/admin/security/findings"
RECORD: dict[str, Any] = {
    "project": "test-lab", "source_instance": "source-1", "finding_id": "artex-42",
    "provenance": "operator-reviewed", "severity": "medium", "title": "Test metadata",
    "summary": "Reviewed test fixture only", "remediation": "Review fixture",
    "observed_at_utc": "2026-12-31T00:00:00Z",
}


async def login(
    client: AsyncClient, factory: async_sessionmaker[AsyncSession],
    email: str, *, admin: bool,
) -> tuple[dict[str, str], dict[str, str]]:
    client.cookies.clear()
    response = await client.post("/auth/signup", json={
        "email": email, "password": "Password123!", "display_name": "Fixture",
    })
    assert response.status_code == 201, response.text
    if admin:
        async with factory() as db:
            await db.execute(update(User).where(User.email == email).values(role="admin"))
            await db.commit()
    return dict(client.cookies), {"X-CSRF-Token": response.json()["csrf_token"]}


def switch(client: AsyncClient, cookies: dict[str, str]) -> None:
    client.cookies.clear()
    client.cookies.update(cookies)


def payload(*findings: dict[str, Any], revision: int = 0) -> dict[str, Any]:
    return {"expected_revision": revision, "reviewed": True, "findings": list(findings)}


@pytest.mark.asyncio
async def test_security_findings_private_admin_csrf_and_export(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert (await client.get(PATH)).status_code == 401
    assert (await client.post(PATH, json=payload(RECORD))).status_code == 401
    _, regular = await login(client, db_session_factory, "normal@example.com", admin=False)
    assert (await client.get(PATH)).status_code == 403
    assert (await client.post(PATH, json=payload(RECORD), headers=regular)).status_code == 403
    first, headers = await login(client, db_session_factory, "first@example.com", admin=True)
    empty = await client.get(PATH)
    assert empty.json() == {"revision": 0, "updated_at": None, "findings": []}
    assert empty.headers["cache-control"] == "private, no-store"
    assert (await client.post(PATH, json=payload(RECORD))).status_code == 403
    saved = await client.post(PATH, json=payload(RECORD), headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] == 1
    assert saved.json()["findings"][0]["observed_at_utc"] == "2026-12-31T00:00:00.000Z"
    assert (await client.get(PATH)).json() == saved.json()
    assert (await client.get("/users/me/export")).json()["security_findings"] == saved.json()[
        "findings"
    ]
    second, second_headers = await login(
        client, db_session_factory, "second@example.com", admin=True
    )
    assert (await client.get(PATH)).json()["findings"] == []
    other = await client.post(
        PATH, json=payload({**RECORD, "summary": "Independent second admin"}),
        headers=second_headers,
    )
    assert other.status_code == 200
    switch(client, first)
    assert (await client.get(PATH)).json() == saved.json()
    switch(client, second)
    assert (await client.get(PATH)).json() == other.json()


@pytest.mark.asyncio
async def test_duplicate_stale_conflict_and_explicit_remove(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, headers = await login(client, db_session_factory, "admin@example.com", admin=True)
    saved = await client.post(PATH, json=payload(RECORD, RECORD), headers=headers)
    assert saved.status_code == 200 and len(saved.json()["findings"]) == 1
    idem = await client.post(PATH, json=payload(RECORD, revision=1), headers=headers)
    assert idem.json() == saved.json()
    expired = await client.post(
        PATH, json=payload({**RECORD, "finding_id": "new"}), headers=headers
    )
    assert expired.status_code == 409
    conflict = await client.post(
        PATH, json=payload({**RECORD, "finding_id": "new"}, {**RECORD, "severity": "high"},
                           revision=1), headers=headers,
    )
    assert conflict.status_code == 409
    assert (await client.get(PATH)).json() == saved.json()
    removal = {key: RECORD[key] for key in ("project", "source_instance", "finding_id")}
    removal.update({"expected_revision": 1, "confirm": True})
    assert (await client.post(PATH + "/remove", json=removal)).status_code == 403
    assert (await client.post(
        PATH + "/remove", json={**removal, "confirm": False}, headers=headers
    )).status_code == 422
    removed = await client.post(PATH + "/remove", json=removal, headers=headers)
    assert removed.status_code == 200
    assert removed.json()["revision"] == 2
    assert removed.json()["findings"] == []
    assert (await client.get(PATH)).json() == removed.json()
    assert (await client.post(PATH, json=payload(RECORD), headers=headers)).status_code == 409


@pytest.mark.asyncio
async def test_validation_no_synthetic_no_raw_no_echo(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, headers = await login(client, db_session_factory, "admin@example.com", admin=True)
    for record in [
        {**RECORD, "provenance": "synthetic"},
        {**RECORD, "evidence": "SENSITIVE_TEST_MARKER"},
        {**RECORD, "status": "retested_pass"},
        {**RECORD, "observed_at_utc": "2026-02-30T00:00:00Z"},
        {**RECORD, "summary": "a\nsecret"},
        {**RECORD, "title": "😀" * 61},
        {**RECORD, "user_id": "not-owner"},
    ]:
        rejected = await client.post(PATH, json=payload(record), headers=headers)
        assert rejected.status_code == 422, rejected.text
        assert "SENSITIVE_TEST_MARKER" not in rejected.text
    no_review = await client.post(
        PATH, json={**payload(RECORD), "reviewed": 1}, headers=headers,
    )
    assert no_review.status_code == 422
    duplicate = json.dumps(payload(RECORD)).replace(
        '"reviewed": true', '"reviewed": false, "reviewed": true'
    )
    assert (await client.post(
        PATH, content=duplicate, headers={**headers, "Content-Type": "application/json"}
    )).status_code == 422
    assert (await client.post(
        PATH, content=" " * 70_000, headers={**headers, "Content-Type": "application/json"}
    )).status_code == 413
    assert (await client.get(PATH)).json()["findings"] == []


@pytest.mark.asyncio
async def test_capacity_and_account_cascade(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, headers = await login(client, db_session_factory, "admin@example.com", admin=True)
    batch = [{**RECORD, "finding_id": f"f{i}"} for i in range(100)]
    saved = await client.post(PATH, json=payload(*batch), headers=headers)
    assert saved.status_code == 200
    assert len(saved.json()["findings"]) == 100
    assert (await client.post(
        PATH, json=payload(RECORD, revision=1), headers=headers
    )).status_code == 409
    assert (await client.get(PATH)).json() == saved.json()
    assert (await client.delete("/users/me", headers=headers)).status_code == 204
    async with db_session_factory() as db:
        assert await db.scalar(select(SecurityFindingCollection)) is None


@pytest.mark.asyncio
async def test_metadata_byte_capacity_is_atomic(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, headers = await login(client, db_session_factory, "admin@example.com", admin=True)
    large = {**RECORD, "summary": "s" * 500, "remediation": "r" * 500}
    records = [{**large, "finding_id": f"large-{i}"} for i in range(60)]
    first = await client.post(PATH, json=payload(*records[:35]), headers=headers)
    assert first.status_code == 200
    second = await client.post(PATH, json=payload(*records[35:], revision=1), headers=headers)
    assert second.status_code == 413, second.text
    assert (await client.get(PATH)).json() == first.json()


@pytest.mark.asyncio
async def test_database_compare_and_swap_rejects_stale_writer(
    client: AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from fastapi import HTTPException

    from app.routes.security_findings import _load, _write
    from app.schemas.security_findings import ReviewedFinding

    await login(client, db_session_factory, "admin@example.com", admin=True)
    email = "admin@example.com"
    first = ReviewedFinding.model_validate(RECORD)
    second = ReviewedFinding.model_validate({**RECORD, "finding_id": "second"})
    async with db_session_factory() as db:
        user = (await db.scalars(select(User).where(User.email == email))).one()
        absent = await _load(db, user)
        one = await _write(db, user, absent, [first])
        assert one.revision == 1
    async with db_session_factory() as db:
        user = (await db.scalars(select(User).where(User.email == email))).one()
        with pytest.raises(HTTPException) as conflict:
            await _write(db, user, absent, [second])
        assert conflict.value.status_code == 409
    async with db_session_factory() as db:
        user = (await db.scalars(select(User).where(User.email == email))).one()
        current = await _load(db, user)
        two = await _write(db, user, current, [first, second])
        assert two.revision == 2
    async with db_session_factory() as db:
        user = (await db.scalars(select(User).where(User.email == email))).one()
        with pytest.raises(HTTPException) as conflict:
            await _write(db, user, one, [second])
        assert conflict.value.status_code == 409
    assert len((await client.get(PATH)).json()["findings"]) == 2
