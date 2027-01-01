"""Fixed defensive header contract, mocked responses only."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.evals.qa_history import derive_findings
from app.evals.qa_runner import CheckConfig, run_check
from app.schemas.qa_runner import QaCheckResult, QaRunnerReport, QaStoredReport

BASELINE = {
    "Content-Security-Policy": "default-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Frame-Options": "DENY",
}
CONFIG = CheckConfig(
    id="headers-v1", url="https://fixture.invalid/healthz", header_policy="api-security-v1",
)


@pytest.mark.parametrize(("headers", "issues"), [
    (BASELINE, []),
    ({}, ["csp_missing", "nosniff_missing_or_mismatch", "hsts_missing_or_mismatch",
          "frame_options_missing_or_mismatch"]),
    ({**BASELINE, "X-Content-Type-Options": "PRIVATE_RAW_MARKER"}, ["nosniff_missing_or_mismatch"]),
    ({**BASELINE, "Strict-Transport-Security": "max-age=0"}, ["hsts_missing_or_mismatch"]),
    ({**BASELINE, "X-Frame-Options": "ALLOWALL"}, ["frame_options_missing_or_mismatch"]),
])
async def test_header_policy_one_get_no_raw_evidence(
    headers: dict[str, str], issues: list[str],
) -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.method == "GET"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        return httpx.Response(200, headers=headers, content=b"PRIVATE_RAW_MARKER")

    result = await run_check(CONFIG, httpx.MockTransport(handle))
    assert result.outcome == ("failed" if issues else "passed")
    assert result.code == ("header_policy_mismatch" if issues else "ok")
    assert result.header_issues == issues
    assert len(calls) == 1
    assert "PRIVATE_RAW_MARKER" not in result.model_dump_json()


async def test_header_policy_no_redirect_and_duplicate_conflict() -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://elsewhere.invalid"})

    result = await run_check(CONFIG, httpx.MockTransport(handle))
    assert result.code == "status_mismatch" and result.header_issues == []
    assert len(calls) == 1
    conflicting = list(BASELINE.items()) + [("X-Frame-Options", "SAMEORIGIN")]
    result = await run_check(CONFIG, httpx.MockTransport(
        lambda _: httpx.Response(200, headers=conflicting)
    ))
    assert result.header_issues == ["frame_options_missing_or_mismatch"]


def test_reject_mixed_config_and_invalid_evidence() -> None:
    with pytest.raises(ValueError):
        CheckConfig(
            id="mixed", url="https://fixture.invalid/healthz", header_policy="api-security-v1",
            json_key="status", json_value="ok",
        )
    standard = dict(
        check_id="headers-v1", outcome="failed", code="header_policy_mismatch",
        expected_status=200, actual_status=200, latency_ms=1,
    )
    for extra in [
        {}, {"header_policy": "api-security-v1", "header_issues": ["raw-secret"]},
        {"header_policy": "api-security-v1", "header_issues": ["csp_missing", "csp_missing"]},
        {"header_policy": "api-security-v1", "header_issues": ["csp_missing"], "outcome": "passed"},
    ]:
        with pytest.raises(ValueError):
            QaCheckResult.model_validate({**standard, **extra})


def test_legacy_status_pass_does_not_close_header_failure() -> None:
    base = datetime.now(UTC)
    failure = QaCheckResult(
        check_id="headers-v1", outcome="failed", code="header_policy_mismatch",
        actual_status=200, expected_status=200, latency_ms=1, header_policy="api-security-v1",
        header_issues=["csp_missing"],
    )
    legacy = QaCheckResult(
        check_id="headers-v1", outcome="passed", code="ok",
        actual_status=200, expected_status=200, latency_ms=1,
    )
    passing = legacy.model_copy(update={"header_policy": "api-security-v1"})

    def report(check: QaCheckResult, offset: int) -> QaStoredReport:
        finish = base + timedelta(seconds=offset)
        return QaStoredReport(received_at=finish.isoformat(), report=QaRunnerReport(
            project_id="harness", run_id=uuid4(), schema_version=1,
            started_at=finish, finished_at=finish, checks=[check],
        ))

    assert derive_findings([report(legacy, 2), report(failure, 1)])[0].status == "open"
    results = derive_findings([report(passing, 3), report(legacy, 2), report(failure, 1)])
    assert results[0].status == "retested_pass"


async def test_header_failure_report_and_retest_ingestion(
    client: httpx.AsyncClient, db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from app.config import get_settings
    from tests.test_security_findings import login

    await login(client, db_session_factory, "qa-headers@example.invalid", admin=True)
    settings = get_settings()
    token = "fixture-header-qa-token-" + "x" * 32
    monkeypatch.setattr(settings, "qa_runner_token", SecretStr(token))
    monkeypatch.setattr(settings, "qa_runner_projects", "harness")
    first = await run_check(CONFIG, httpx.MockTransport(lambda _: httpx.Response(200)))
    second = await run_check(
        CONFIG, httpx.MockTransport(lambda _: httpx.Response(200, headers=BASELINE))
    )
    base = datetime.now(UTC) - timedelta(seconds=2)
    for i, check in enumerate((first, second)):
        stamp = base + timedelta(seconds=i)
        report = QaRunnerReport(
            schema_version=1, project_id="harness", run_id=uuid4(),
            started_at=stamp, finished_at=stamp, checks=[check],
        )
        res = await client.post("/qa/runner/report", headers={
            "Authorization": f"Bearer {token}",
        }, json=report.model_dump(mode="json"))
        assert res.status_code == 202
        history = (await client.get("/admin/qa/runner/history", params={"project_id": "harness"}))
        assert history.status_code == 200
        finding = history.json()["findings"][0]
        assert finding["status"] == ("open" if i == 0 else "retested_pass")
        assert "csp_missing" in finding["last_failure"]["header_issues"]
        assert token not in history.text
