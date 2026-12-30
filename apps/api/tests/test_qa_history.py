from datetime import UTC, datetime, timedelta
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.models import QaRunnerHistory, User
from app.routes import qa_runner
from app.schemas.qa_runner import QaCheckResult, QaRunnerReport

KEY = "fixture-history-" + "x" * 40
PATH = "/admin/qa/runner/history"


async def test_history_retention_and_findings(
    client: httpx.AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "qa_runner_token", SecretStr(KEY))
    monkeypatch.setattr(settings, "qa_runner_projects", "harness,other")
    monkeypatch.setattr(qa_runner, "RETENTION_RUNS", 5)
    assert (await client.get(PATH, params={"project_id": "harness"})).status_code == 401
    await client.post(
        "/auth/signup",
        json={"email": "history@example.invalid", "password": "Password123!", "display_name": "QA"},
    )
    assert (await client.get(PATH, params={"project_id": "harness"})).status_code == 403
    async with db_session_factory() as db:
        user = (await db.scalars(select(User).where(User.email == "history@example.invalid"))).one()
        user.role = "admin"
        await db.commit()

    base = datetime.now(UTC) - timedelta(minutes=1)

    def report(
        index: int,
        outcome: str,
        project: str = "harness",
        check_id: str = "health",
        expected: int = 200,
    ) -> QaRunnerReport:
        passed = outcome == "passed"
        failed = outcome == "failed"
        return QaRunnerReport(
            schema_version=1,
            project_id=project,
            run_id=uuid4(),
            started_at=base + timedelta(seconds=index - 1),
            finished_at=base + timedelta(seconds=index),
            checks=[
                QaCheckResult(
                    check_id=check_id,
                    outcome=outcome,  # type: ignore[arg-type]
                    code="ok" if passed else "status_mismatch" if failed else "timeout",
                    expected_status=expected,
                    actual_status=expected if passed else 503 if failed else None,
                    latency_ms=12,
                )
            ],
        )

    async def submit(r: QaRunnerReport) -> bool:
        res = await client.post(
            "/qa/runner/report",
            json=r.model_dump(mode="json"),
            headers={"Authorization": f"Bearer {KEY}"},
        )
        assert res.status_code == 202, res.text
        return bool(res.json()["stored"])

    async def history(project: str = "harness") -> dict:  # type: ignore[type-arg]
        res = await client.get(PATH, params={"project_id": project})
        assert res.status_code == 200, res.text
        assert res.headers["Cache-Control"] == "private, no-store"
        assert KEY not in res.text
        return res.json()  # type: ignore[no-any-return]

    assert (await history())["retained_runs"] == 0
    assert await submit(report(0, "passed", "other"))
    first = report(1, "passed")
    second = report(2, "failed")
    assert await submit(first)
    assert await submit(second)
    assert not await submit(second)  # duplicate
    assert not await submit(first)  # stale
    assert await submit(report(3, "error"))
    assert await submit(report(4, "passed", check_id="ready"))
    f = (await history())["findings"][0]
    assert f["status"] == "open" and f["regression"] is True
    assert f["failure_count"] == 2
    assert f["last_failure"]["code"] == "timeout"
    assert f["checked_in_latest_run"] is False
    assert await submit(report(5, "passed", expected=201))
    f = (await history())["findings"][0]
    assert f["status"] == "open"  # changed HTTP contract is not a retest
    assert await submit(report(6, "passed"))
    h = await history()
    f = h["findings"][0]
    assert f["status"] == "retested_pass" and f["retested_at"]
    # The initial pass aged out; the bounded window can no longer prove a regression.
    assert f["regression"] is False
    assert h["retained_runs"] == 5
    assert (
        h["reports"][0]["report"]["finished_at"]
        == report(6, "passed").model_dump(mode="json")["finished_at"]
    )
    assert await submit(report(7, "failed"))
    f = (await history())["findings"][0]
    assert f["status"] == "open" and f["regression"] is True
    assert f["failure_count"] == 1 and f["retested_at"] is None
    assert (await history("other"))["retained_runs"] == 1
    async with db_session_factory() as db:
        assert len((await db.scalars(select(QaRunnerHistory))).all()) == 6
    assert (await client.get(PATH, params={"project_id": "unknown"})).status_code == 404
    monkeypatch.setattr(settings, "qa_runner_projects", "other")
    assert (await client.get(PATH, params={"project_id": "harness"})).status_code == 404
    monkeypatch.setattr(settings, "qa_runner_token", SecretStr(""))
    assert (await client.get(PATH, params={"project_id": "other"})).status_code == 404


def test_migration_seed_preserves_latest() -> None:
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    old = run_path(str(versions / "0015_qa_runner_latest.py"))
    new = run_path(str(versions / "0016_qa_runner_history.py"))
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        context = MigrationContext.configure(conn)
        with Operations.context(context):
            old["upgrade"]()
            conn.exec_driver_sql(
                "INSERT INTO qa_runner_latest VALUES (?, ?, ?, ?)",
                (
                    "harness",
                    "2026-12-30T00:00:00.000000+00:00",
                    "2026-12-30T00:00:01.000000+00:00",
                    "{}",
                ),
            )
            new["upgrade"]()
        assert conn.exec_driver_sql("SELECT * FROM qa_runner_history").all() == (
            conn.exec_driver_sql("SELECT * FROM qa_runner_latest").all()
        )
    engine.dispose()


async def test_default_retention_and_display_limit(
    client: httpx.AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.evals.qa_history import DISPLAY_RUNS, RETENTION_RUNS

    settings = get_settings()
    monkeypatch.setattr(settings, "qa_runner_token", SecretStr(KEY))
    monkeypatch.setattr(settings, "qa_runner_projects", "harness")
    await client.post(
        "/auth/signup",
        json={
            "email": "retention@example.invalid",
            "password": "Password123!",
            "display_name": "QA",
        },
    )
    async with db_session_factory() as db:
        user = (
            await db.scalars(select(User).where(User.email == "retention@example.invalid"))
        ).one()
        user.role = "admin"
        await db.commit()
    base = datetime.now(UTC) - timedelta(minutes=5)
    ids = []
    for i in range(RETENTION_RUNS + 1):
        finish = base + timedelta(seconds=i)
        report = QaRunnerReport(
            schema_version=1,
            project_id="harness",
            run_id=uuid4(),
            started_at=finish - timedelta(seconds=1),
            finished_at=finish,
            checks=[
                QaCheckResult(
                    check_id="health",
                    outcome="passed",
                    code="ok",
                    expected_status=200,
                    actual_status=200,
                    latency_ms=12,
                )
            ],
        )
        ids.append(str(report.run_id))
        response = await client.post(
            "/qa/runner/report",
            json=report.model_dump(mode="json"),
            headers={"Authorization": f"Bearer {KEY}"},
        )
        assert response.json() == {"stored": True}
    res = await client.get(PATH, params={"project_id": "harness"})
    assert res.status_code == 200
    data = res.json()
    assert data["retained_runs"] == RETENTION_RUNS
    assert len(data["reports"]) == DISPLAY_RUNS
    assert [r["report"]["run_id"] for r in data["reports"]] == ids[-DISPLAY_RUNS:][::-1]
    assert data["findings"] == []
    async with db_session_factory() as db:
        rows = (
            await db.scalars(select(QaRunnerHistory).order_by(QaRunnerHistory.finished_at))
        ).all()
        assert len(rows) == RETENTION_RUNS
        assert str(QaRunnerReport.model_validate_json(rows[0].report_json).run_id) == ids[1]
