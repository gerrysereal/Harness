"""Derive recent QA findings from bounded, sanitized runner evidence only."""

from app.schemas.qa_runner import HeaderPolicy, QaFinding, QaStoredReport

RETENTION_RUNS = 100
DISPLAY_RUNS = 20


def derive_findings(reports: list[QaStoredReport]) -> list[QaFinding]:
    """Reports are newest first. Omitted checks never close a finding."""
    findings: dict[tuple[str, int, HeaderPolicy | None], QaFinding] = {}
    observed_pass: set[tuple[str, int, HeaderPolicy | None]] = set()
    for row in reversed(reports):
        run = row.report
        for check in run.checks:
            key = (check.check_id, check.expected_status, check.header_policy)
            existing = findings.get(key)
            if check.outcome == "passed":
                observed_pass.add(key)
                if existing is not None:
                    if existing.status == "open":
                        existing.status = "retested_pass"
                        existing.retested_at = run.finished_at
                    existing.last_observed_at = run.finished_at
                continue
            if existing is None or existing.status == "retested_pass":
                findings[key] = QaFinding(
                    check_id=check.check_id,
                    expected_status=check.expected_status,
                    status="open",
                    regression=key in observed_pass,
                    first_failure_at=run.finished_at,
                    last_failure_at=run.finished_at,
                    last_failure_run_id=run.run_id,
                    last_failure=check,
                    failure_count=1,
                    last_observed_at=run.finished_at,
                )
            else:
                existing.last_failure_at = run.finished_at
                existing.last_failure_run_id = run.run_id
                existing.last_failure = check
                existing.failure_count += 1
                existing.last_observed_at = run.finished_at
    latest_checks = (
        {(c.check_id, c.expected_status, c.header_policy) for c in reports[0].report.checks}
        if reports else set()
    )
    for key, finding in findings.items():
        finding.checked_in_latest_run = key in latest_checks
    # Most recent observations first, with open findings always ahead of retested ones.
    result = sorted(findings.values(), key=lambda f: f.last_observed_at, reverse=True)
    return sorted(result, key=lambda f: f.status != "open")
