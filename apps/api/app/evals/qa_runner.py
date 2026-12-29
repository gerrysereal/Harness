"""Separate opt-in QA worker: bounded GET checks; no model, shell, or DB access."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import time
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.schemas.qa_runner import (
    MAX_CHECKS,
    HttpStatus,
    ProjectId,
    QaCheckResult,
    QaRunnerReport,
)
from app.security.public_http import PublicOnlyTransport, SSRFBlockedError

CHECK_DEADLINE = 8
MAX_BODY_BYTES = 16 * 1024


def checked_url(value: str) -> str:
    if len(value) > 512:
        raise ValueError("URL too long")
    url = httpx.URL(value)
    if (
        url.scheme != "https"
        or not url.host
        or url.port not in (443, None)
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError("Only explicit public HTTPS endpoints without query or credentials")
    return str(url)


class CheckConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: ProjectId
    url: str
    expected_status: HttpStatus = 200
    json_key: str | None = Field(default=None, max_length=64)
    json_value: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def validate_check(self) -> CheckConfig:
        self.url = checked_url(self.url)
        if (self.json_key is None) != (self.json_value is None):
            raise ValueError("Give both JSON key and value")
        if self.json_key is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.json_key):
            raise ValueError("Invalid JSON key")
        return self


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: ProjectId
    checks: list[CheckConfig] = Field(min_length=1, max_length=MAX_CHECKS)

    @model_validator(mode="after")
    def validate_project(self) -> ProjectConfig:
        if len({check.id for check in self.checks}) != len(self.checks):
            raise ValueError("Duplicate check ID")
        return self


class RunnerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    projects: list[ProjectConfig] = Field(min_length=1, max_length=4)
    interval_seconds: int = Field(default=300, strict=True, ge=60, le=3600)

    @model_validator(mode="after")
    def validate_projects(self) -> RunnerConfig:
        if len({project.id for project in self.projects}) != len(self.projects):
            raise ValueError("Duplicate project ID")
        return self


def new_transport() -> httpx.AsyncBaseTransport:
    return PublicOnlyTransport(https_only=True)


async def run_check(
    check: CheckConfig, transport: httpx.AsyncBaseTransport | None = None
) -> QaCheckResult:
    start = time.monotonic()
    actual: int | None = None
    outcome: str = "error"
    code: str = "network_error"
    try:
        async with asyncio.timeout(CHECK_DEADLINE):
            async with httpx.AsyncClient(
                transport=transport or new_transport(),
                trust_env=False,
                follow_redirects=False,
                timeout=5,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            ) as client:
                async with client.stream("GET", check.url) as response:
                    actual = response.status_code
                    if actual != check.expected_status:
                        outcome, code = "failed", "status_mismatch"
                    elif check.json_key is None:
                        outcome, code = "passed", "ok"
                    else:
                        outcome, code = "failed", "invalid_body"
                        body = bytearray()
                        if response.headers.get("content-encoding", "identity") == "identity":
                            async for chunk in response.aiter_raw():
                                if len(body) + len(chunk) > MAX_BODY_BYTES:
                                    break
                                body.extend(chunk)
                            else:
                                try:
                                    obj = json.loads(body)
                                    if isinstance(obj, dict):
                                        if obj.get(check.json_key) == check.json_value:
                                            outcome, code = "passed", "ok"
                                        else:
                                            outcome, code = "failed", "value_mismatch"
                                except (ValueError, UnicodeError):
                                    pass
    except (TimeoutError, httpx.TimeoutException):
        outcome, code = "error", "timeout"
    except SSRFBlockedError:
        outcome, code = "error", "blocked_target"
    except (httpx.HTTPError, OSError, ValueError):
        outcome, code = "error", "network_error"
    return QaCheckResult.model_validate(
        dict(
            check_id=check.id,
            outcome=outcome,
            code=code,
            expected_status=check.expected_status,
            actual_status=actual,
            latency_ms=min(60000, round((time.monotonic() - start) * 1000)),
        )
    )


async def run_project(project: ProjectConfig) -> QaRunnerReport:
    started = datetime.now(UTC)
    checks = [await run_check(check) for check in project.checks]
    return QaRunnerReport(
        schema_version=1,
        project_id=project.id,
        run_id=uuid4(),
        started_at=started,
        finished_at=datetime.now(UTC),
        checks=checks,
    )


async def publish_report(
    url: str,
    key: str,
    report: QaRunnerReport,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    try:
        async with asyncio.timeout(CHECK_DEADLINE):
            async with httpx.AsyncClient(
                transport=transport or new_transport(),
                trust_env=False,
                follow_redirects=False,
                timeout=5,
            ) as client:
                async with client.stream(
                    "POST",
                    url,
                    content=report.model_dump_json(),
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                ) as response:
                    return response.status_code == 202
    except (TimeoutError, httpx.HTTPError, SSRFBlockedError, OSError, ValueError):
        return False


async def run_worker(config: RunnerConfig, url: str, key: str, once: bool) -> int:
    while True:
        delivered = True
        for project in config.projects:
            report = await run_project(project)
            sent = await publish_report(url, key, report)
            delivered = delivered and sent
            passed = sum(check.outcome == "passed" for check in report.checks)
            # Do not log paths, response bodies, headers, secrets, or exception text.
            print(
                f"QA project={project.id} checks_passed={passed}/{len(report.checks)} "
                f"report_delivered={str(sent).lower()}",
                flush=True,
            )
            if passed != len(report.checks):
                delivered = False
        if once:
            return 0 if delivered else 1
        await asyncio.sleep(config.interval_seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    try:
        config = RunnerConfig.model_validate_json(os.environ["QA_RUNNER_CONFIG"])
        url = checked_url(os.environ["QA_INGEST_URL"])
        if httpx.URL(url).path != "/qa/runner/report":
            raise ValueError("Wrong ingestion path")
        key = os.environ["QA_RUNNER_TOKEN"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", key):
            raise ValueError("Invalid token")
    except (KeyError, ValueError, ValidationError, httpx.InvalidURL):
        print("Invalid QA runner configuration. No requests made.", flush=True)
        return 2
    try:
        return asyncio.run(run_worker(config, url, key, args.once))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
