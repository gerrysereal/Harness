import asyncio
import re
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import Insert as PgInsert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import Insert as SqliteInsert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.evals.qa_history import DISPLAY_RUNS, RETENTION_RUNS, derive_findings
from app.models import QaRunnerHistory, QaRunnerLatest, User
from app.schemas.qa_runner import (
    MAX_PROJECTS,
    MAX_REPORT_BYTES,
    ProjectId,
    QaHistorySummary,
    QaRunnerReport,
    QaRunnerSummary,
    QaStoredReport,
)
from app.security.deps import require_admin

router = APIRouter(tags=["qa-runner"])


def runner_config() -> tuple[str, list[str]]:
    settings = get_settings()
    key = settings.qa_runner_token.get_secret_value()
    projects = [part.strip() for part in settings.qa_runner_projects.split(",") if part.strip()]
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", key)
        or not 1 <= len(projects) <= MAX_PROJECTS
        or len(set(projects)) != len(projects)
        or any(not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", p) for p in projects)
    ):
        return "", []
    return key, projects


def stamp(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="microseconds")


@router.post("/qa/runner/report", status_code=202)
async def ingest_runner_report(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    key, projects = runner_config()
    if not key:
        raise HTTPException(404, "QA runner disabled")
    supplied = request.headers.get("Authorization", "")
    if not secrets.compare_digest(supplied.encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "Invalid runner credentials")
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "JSON required")
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_REPORT_BYTES:
                    raise HTTPException(413, "Report too large")
                body.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Report upload timeout") from exc
    try:
        report = QaRunnerReport.model_validate_json(bytes(body))
    except (ValidationError, ValueError) as exc:
        raise HTTPException(422, "Invalid runner report") from exc
    if report.project_id not in projects:
        raise HTTPException(403, "Unknown runner project")
    now = datetime.now(UTC)
    if not now - timedelta(hours=1) <= report.finished_at <= now + timedelta(seconds=60):
        raise HTTPException(422, "Report timestamp outside accepted window")
    finished = stamp(report.finished_at)
    values = dict(
        project_id=report.project_id,
        finished_at=finished,
        received_at=stamp(now),
        report_json=report.model_dump_json(),
    )
    insert: PgInsert | SqliteInsert
    if db.get_bind().dialect.name == "postgresql":
        insert = pg_insert(QaRunnerLatest).values(**values)
    elif db.get_bind().dialect.name == "sqlite":
        insert = sqlite_insert(QaRunnerLatest).values(**values)
    else:
        raise HTTPException(503, "Unsupported QA storage")
    stmt = insert.on_conflict_do_update(
        index_elements=["project_id"],
        set_={name: value for name, value in values.items() if name != "project_id"},
        where=QaRunnerLatest.finished_at < finished,
    ).returning(QaRunnerLatest.project_id)
    stored = (await db.execute(stmt)).scalar_one_or_none() is not None
    if stored:
        # The latest-row upsert serializes accepted writes for the same project.
        # Append and prune within that transaction; stale reports never enter history.
        db.add(QaRunnerHistory(**values))
        await db.flush()
        cutoff = (
            select(QaRunnerHistory.finished_at)
            .where(QaRunnerHistory.project_id == report.project_id)
            .order_by(QaRunnerHistory.finished_at.desc())
            .offset(RETENTION_RUNS - 1)
            .limit(1)
            .scalar_subquery()
        )
        await db.execute(
            delete(QaRunnerHistory).where(
                QaRunnerHistory.project_id == report.project_id,
                QaRunnerHistory.finished_at < cutoff,
            )
        )
    await db.commit()
    return {"stored": stored}


@router.get("/admin/qa/runner", response_model=QaRunnerSummary)
async def runner_summary(
    response: Response,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> QaRunnerSummary:
    response.headers["Cache-Control"] = "private, no-store"
    key, projects = runner_config()
    if not key:
        return QaRunnerSummary(enabled=False, projects=[], reports=[])
    records = (
        await db.scalars(
            select(QaRunnerLatest)
            .where(QaRunnerLatest.project_id.in_(projects))
            .order_by(QaRunnerLatest.project_id)
        )
    ).all()
    return QaRunnerSummary(
        enabled=True,
        projects=projects,
        reports=[
            QaStoredReport(
                report=QaRunnerReport.model_validate_json(row.report_json),
                received_at=row.received_at,
            )
            for row in records
        ],
    )


@router.get("/admin/qa/runner/history", response_model=QaHistorySummary)
async def runner_history(
    project_id: ProjectId,
    response: Response,
    _admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> QaHistorySummary:
    response.headers["Cache-Control"] = "private, no-store"
    key, projects = runner_config()
    if not key or project_id not in projects:
        raise HTTPException(404, "QA project unavailable")
    records = (
        await db.scalars(
            select(QaRunnerHistory)
            .where(QaRunnerHistory.project_id == project_id)
            .order_by(QaRunnerHistory.finished_at.desc())
            .limit(RETENTION_RUNS)
        )
    ).all()
    reports = [
        QaStoredReport(
            report=QaRunnerReport.model_validate_json(row.report_json),
            received_at=row.received_at,
        )
        for row in records
    ]
    return QaHistorySummary(
        project_id=project_id,
        retention_runs=RETENTION_RUNS,
        retained_runs=len(reports),
        reports=reports[:DISPLAY_RUNS],
        findings=derive_findings(reports),
    )
