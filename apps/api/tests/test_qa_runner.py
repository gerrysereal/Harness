from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.evals import qa_runner
from app.evals.qa_runner import CheckConfig, RunnerConfig, publish_report, run_check, run_worker
from app.models import QaRunnerLatest, User
from app.schemas.qa_runner import MAX_REPORT_BYTES, QaRunnerReport
from app.security.public_http import PublicOnlyTransport

KEY = "fixture-qa-runner-key-" + "x" * 35
HEADERS = {"Authorization": f"Bearer {KEY}"}
REPORT_PATH = "/qa/runner/report"
ADMIN_PATH = "/admin/qa/runner"


def fixture_report(project: str = "harness", offset: int = 0) -> QaRunnerReport:
    finish = datetime.now(UTC) + timedelta(seconds=offset)
    return QaRunnerReport.model_validate(
        {
            "schema_version": 1,
            "project_id": project,
            "run_id": str(uuid4()),
            "started_at": finish - timedelta(seconds=1),
            "finished_at": finish,
            "checks": [
                {
                    "check_id": "health",
                    "outcome": "passed",
                    "code": "ok",
                    "expected_status": 200,
                    "actual_status": 200,
                    "latency_ms": 12,
                }
            ],
        }
    )


async def test_ingestion_scope_and_latest_report(
    client: httpx.AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "qa_runner_token", SecretStr(""))
    monkeypatch.setattr(settings, "qa_runner_projects", "")
    report = fixture_report()
    assert (await client.post(REPORT_PATH, json=report.model_dump(mode="json"))).status_code == 404
    assert (await client.get(ADMIN_PATH)).status_code == 401
    await client.post(
        "/auth/signup",
        json={
            "email": "qa-user@example.invalid",
            "password": "Password123!",
            "display_name": "QA user",
        },
    )
    assert (await client.get(ADMIN_PATH)).status_code == 403
    async with db_session_factory() as db:
        user = (await db.scalars(select(User).where(User.email == "qa-user@example.invalid"))).one()
        user.role = "admin"
        await db.commit()
    assert (await client.get(ADMIN_PATH)).json() == {
        "enabled": False,
        "projects": [],
        "reports": [],
    }
    monkeypatch.setattr(settings, "qa_runner_token", SecretStr(KEY))
    monkeypatch.setattr(settings, "qa_runner_projects", "harness,other")
    assert (await client.get(ADMIN_PATH)).json()["projects"] == ["harness", "other"]
    assert (await client.post(REPORT_PATH, json=report.model_dump(mode="json"))).status_code == 401
    assert (
        await client.post(
            REPORT_PATH, headers=HEADERS, json=fixture_report("unknown").model_dump(mode="json")
        )
    ).status_code == 403
    assert (
        await client.post(
            REPORT_PATH, headers=HEADERS, json=fixture_report(offset=-7200).model_dump(mode="json")
        )
    ).status_code == 422
    assert (
        await client.post(
            REPORT_PATH, headers=HEADERS, json=fixture_report(offset=120).model_dump(mode="json")
        )
    ).status_code == 422
    assert (
        await client.post(
            REPORT_PATH,
            headers=HEADERS,
            json={
                **report.model_dump(mode="json"),
                "raw_body": "do-not-store",
            },
        )
    ).status_code == 422
    assert (
        await client.post(
            REPORT_PATH,
            headers={
                **HEADERS,
                "Content-Type": "application/json",
            },
            content=b"x" * (MAX_REPORT_BYTES + 1),
        )
    ).status_code == 413
    assert (
        await client.post(REPORT_PATH, headers=HEADERS, json=report.model_dump(mode="json"))
    ).json() == {"stored": True}
    assert (
        await client.post(REPORT_PATH, headers=HEADERS, json=report.model_dump(mode="json"))
    ).json() == {"stored": False}
    newer = fixture_report(offset=1)
    assert (
        await client.post(REPORT_PATH, headers=HEADERS, json=newer.model_dump(mode="json"))
    ).json() == {"stored": True}
    assert (
        await client.post(REPORT_PATH, headers=HEADERS, json=report.model_dump(mode="json"))
    ).json() == {"stored": False}
    res = await client.get(ADMIN_PATH)
    assert res.headers["cache-control"] == "private, no-store"
    assert len(res.json()["reports"]) == 1
    assert res.json()["reports"][0]["report"]["run_id"] == str(newer.run_id)
    assert KEY not in res.text
    async with db_session_factory() as db:
        assert len((await db.scalars(select(QaRunnerLatest))).all()) == 1
    monkeypatch.setattr(settings, "qa_runner_projects", "other")
    assert (await client.get(ADMIN_PATH)).json()["reports"] == []

    # End-to-end worker -> actual API handler -> latest admin report; no network.
    async def fixture_transport(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert str(request.url) == "https://fixture.invalid/healthz"
            assert "authorization" not in request.headers
            return httpx.Response(200, stream=Body(b'{"status":"ok"}'))
        assert str(request.url) == "https://fixture.invalid/qa/runner/report"
        return await client.post(
            REPORT_PATH,
            content=request.content,
            headers={
                "Authorization": request.headers["authorization"],
                "Content-Type": "application/json",
            },
        )

    monkeypatch.setattr(qa_runner, "new_transport", lambda: httpx.MockTransport(fixture_transport))
    cfg = RunnerConfig.model_validate(
        {
            "projects": [
                {
                    "id": "other",
                    "checks": [
                        {
                            "id": "health",
                            "url": "https://fixture.invalid/healthz",
                            "json_key": "status",
                            "json_value": "ok",
                        }
                    ],
                }
            ]
        }
    )
    assert await run_worker(cfg, "https://fixture.invalid/qa/runner/report", KEY, True) == 0
    result = (await client.get(ADMIN_PATH)).json()["reports"][0]["report"]
    assert result["project_id"] == "other"
    assert result["checks"][0]["outcome"] == "passed"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/",
        "https://user:password@example.com/",
        "https://example.com:8443/",
        "https://example.com/?secret=1",
        "https://example.com/#fragment",
    ],
)
def test_reject_unsafe_configuration(url: str) -> None:
    with pytest.raises(ValueError):
        CheckConfig(id="health", url=url)


class Body(httpx.AsyncByteStream):
    def __init__(self, value: bytes) -> None:
        self.value = value

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        yield self.value


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, b'{"status":"ok"}', "ok"),
        (200, b'{"status":"bad"}', "value_mismatch"),
        (200, b"not-json", "invalid_body"),
        (200, b"x" * 17000, "invalid_body"),
        (302, b"", "status_mismatch"),
        (503, b"private error", "status_mismatch"),
    ],
)
async def test_actual_check_and_no_redirect(status: int, body: bytes, expected: str) -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        calls.append(request.url)
        return httpx.Response(
            status, headers={"Location": "https://other.example/"}, stream=Body(body)
        )

    result = await run_check(
        CheckConfig(
            id="health", url="https://example.com/health", json_key="status", json_value="ok"
        ),
        httpx.MockTransport(handle),
    )
    assert result.code == expected
    assert len(calls) == 1
    assert "private error" not in result.model_dump_json()


async def test_private_address_blocked_before_connection() -> None:
    transport = PublicOnlyTransport(https_only=True, resolver=lambda _host: ["127.0.0.1"])
    result = await run_check(CheckConfig(id="health", url="https://example.com/health"), transport)
    assert result.outcome == "error"
    assert result.code == "blocked_target"


async def test_publish_only_to_configured_ingestion() -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://example.com/qa/runner/report"
        assert request.method == "POST"
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert QaRunnerReport.model_validate_json(request.content).project_id == "harness"
        calls.append(request)
        return httpx.Response(202)

    assert await publish_report(
        "https://example.com/qa/runner/report",
        KEY,
        fixture_report(),
        httpx.MockTransport(handle),
    )
    assert len(calls) == 1
