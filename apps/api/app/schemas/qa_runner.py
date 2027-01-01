"""Bounded QA runner report contract; no URLs, credentials or raw responses."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

ProjectId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")]
HttpStatus = Annotated[int, Field(strict=True, ge=100, le=599)]
MAX_REPORT_BYTES = 32 * 1024
MAX_PROJECTS = 20
MAX_CHECKS = 6
HeaderPolicy = Literal["api-security-v1"]
HeaderIssue = Literal[
    "csp_missing", "nosniff_missing_or_mismatch", "hsts_missing_or_mismatch",
    "frame_options_missing_or_mismatch",
]


class QaCheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_id: ProjectId
    outcome: Literal["passed", "failed", "error"]
    code: Literal[
        "ok",
        "status_mismatch",
        "value_mismatch",
        "invalid_body",
        "header_policy_mismatch",
        "timeout",
        "network_error",
        "blocked_target",
    ]
    expected_status: HttpStatus
    actual_status: HttpStatus | None = None
    latency_ms: int = Field(strict=True, ge=0, le=60000)
    header_policy: HeaderPolicy | None = None
    header_issues: list[HeaderIssue] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def validate_result(self) -> "QaCheckResult":
        if len(set(self.header_issues)) != len(self.header_issues):
            raise ValueError("Duplicate header issues")
        if self.code == "header_policy_mismatch":
            if self.header_policy is None or not self.header_issues:
                raise ValueError("Missing header policy evidence")
        elif self.header_issues:
            raise ValueError("Unexpected header policy evidence")
        if self.header_policy is not None and self.code in ("value_mismatch", "invalid_body"):
            raise ValueError("Header policy cannot have JSON failure")
        if self.outcome == "passed":
            if self.code != "ok" or self.actual_status != self.expected_status:
                raise ValueError("Invalid passing check")
        elif self.outcome == "failed":
            if self.code not in (
                "status_mismatch", "value_mismatch", "invalid_body", "header_policy_mismatch",
            ):
                raise ValueError("Invalid failed check")
            if self.actual_status is None:
                raise ValueError("Missing HTTP status")
            if (self.code == "status_mismatch") != (self.actual_status != self.expected_status):
                raise ValueError("Inconsistent HTTP status")
        elif self.code not in ("timeout", "network_error", "blocked_target"):
            raise ValueError("Invalid error check")
        return self


class QaRunnerReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    project_id: ProjectId
    run_id: UUID
    started_at: AwareDatetime
    finished_at: AwareDatetime
    checks: list[QaCheckResult] = Field(min_length=1, max_length=MAX_CHECKS)

    @model_validator(mode="after")
    def validate_run(self) -> "QaRunnerReport":
        elapsed = (self.finished_at - self.started_at).total_seconds()
        if not 0 <= elapsed <= 300:
            raise ValueError("Invalid run interval")
        if len({check.check_id for check in self.checks}) != len(self.checks):
            raise ValueError("Duplicate checks")
        return self


class QaStoredReport(BaseModel):
    report: QaRunnerReport
    received_at: str


class QaRunnerSummary(BaseModel):
    enabled: bool
    projects: list[ProjectId]
    reports: list[QaStoredReport]


class QaFinding(BaseModel):
    check_id: ProjectId
    expected_status: HttpStatus
    status: Literal["open", "retested_pass"]
    regression: bool
    first_failure_at: AwareDatetime
    last_failure_at: AwareDatetime
    last_failure_run_id: UUID
    last_failure: QaCheckResult
    failure_count: int
    last_observed_at: AwareDatetime
    retested_at: AwareDatetime | None = None
    checked_in_latest_run: bool = False


class QaHistorySummary(BaseModel):
    project_id: ProjectId
    retention_runs: int
    retained_runs: int
    reports: list[QaStoredReport]
    findings: list[QaFinding]
