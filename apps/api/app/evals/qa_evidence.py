"""Build a sanitized, versioned QA evidence report from actual CI outputs.

No model calls, production credentials, network requests, or raw test logs.
Run as a standalone Python script (stdlib only) from either CI job.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OUTCOMES = ("success", "failure", "skipped", "cancelled")
ESTIMATE = "synthetic_local_input_estimate"
BENCHMARK_NOTE = "Synthetic local input estimates; not provider billing or model quality."


def test_counts(path: Path) -> dict[str, int]:
    root = ET.parse(path).getroot()
    if root.tag not in ("testsuites", "testsuite"):
        raise ValueError("Invalid JUnit root")
    counts = dict(passed=0, failed=0, errors=0, skipped=0)
    for case in root.iter("testcase"):
        if case.find("error") is not None:
            counts["errors"] += 1
        elif case.find("failure") is not None:
            counts["failed"] += 1
        elif case.find("skipped") is not None:
            counts["skipped"] += 1
        else:
            counts["passed"] += 1
    return counts


def benchmark_rows(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(data, dict)
        or data.get("measurement") != ESTIMATE
        or type(data.get("provider_calls")) is not int
        or data["provider_calls"] != 0
        or not isinstance(data.get("scenarios"), list)
        or not data["scenarios"]
    ):
        raise ValueError("Invalid offline benchmark evidence")
    rows = []
    seen = set()
    for row in data["scenarios"]:
        name = row["name"]
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name)
            or name in seen
        ):
            raise ValueError("Invalid scenario name")
        seen.add(name)
        fields = (
            "request_count_per_profile",
            "standard_input_estimate",
            "compact_input_estimate",
            "saved_estimate",
        )
        values = {key: row[key] for key in fields}
        if any(type(v) is not int or v < 0 for v in values.values()):
            raise ValueError("Invalid benchmark counts")
        standard = values["standard_input_estimate"]
        compact = values["compact_input_estimate"]
        saved = values["saved_estimate"]
        if (
            not values["request_count_per_profile"]
            or not standard
            or standard - compact != saved
            or compact > standard
        ):
            raise ValueError("Inconsistent benchmark counts")
        rows.append(
            {"name": name, **values, "saved_percent_estimate": round(100 * saved / standard, 2)}
        )
    return rows


def build_report(
    *,
    scope: str,
    revision: str | None,
    run_id: str | None,
    outcomes: dict[str, str],
    junit: Path,
    benchmark: Path | None = None,
) -> dict[str, Any]:
    checks = dict(outcomes)
    counts = None
    rows = None
    test_outcome = checks["tests"]
    if test_outcome in ("success", "failure"):
        try:
            counts = test_counts(junit)
        except (OSError, ET.ParseError, ValueError):
            if test_outcome == "success":
                checks["tests"] = "invalid_evidence"
        if counts is not None and test_outcome == "success":
            if counts["failed"] or counts["errors"]:
                checks["tests"] = "invalid_evidence"
            elif not counts["passed"]:
                checks["tests"] = "no_passing_tests"
    if scope == "api" and checks["benchmark"] == "success":
        try:
            if benchmark is None:
                raise ValueError("Missing benchmark")
            rows = benchmark_rows(benchmark)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            checks["benchmark"] = "invalid_evidence"
    if any(v in ("failure", "invalid_evidence") for v in checks.values()):
        status = "failed"
    elif all(v == "success" for v in checks.values()):
        status = "passed_with_skips" if counts and counts["skipped"] else "passed"
    else:
        status = "incomplete"
    return {
        "schema_version": 1,
        "scope": scope,
        "revision": revision if revision and re.fullmatch(r"[0-9a-f]{40,64}", revision) else None,
        "ci_run_id": run_id if run_id and run_id.isdecimal() else None,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "status": status,
        "checks": checks,
        "test_counts": counts,
        "compact_benchmark": (
            {
                "measurement": ESTIMATE,
                "provider_calls": 0,
                "note": BENCHMARK_NOTE,
                "scenarios": rows,
            }
            if rows is not None
            else None
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"## Harness QA — {report['scope'].upper()}",
        "",
        f"**Result: {report['status']}**",
        f"- Revision: `{report['revision'] or 'unknown'}`",
        f"- CI run: {report['ci_run_id'] or 'local / unknown'}",
        f"- Recorded: {report['generated_at_utc']}",
        "",
        "| Check | Outcome |",
        "| --- | --- |",
    ]
    lines.extend(f"| {name} | {status} |" for name, status in report["checks"].items())
    counts = report["test_counts"]
    lines.extend(["", "### Regression tests", ""])
    if counts is None:
        lines.append("No test counts available. Missing evidence is not a pass.")
    else:
        lines.append(
            f"Passed: **{counts['passed']}** · Failed: **{counts['failed']}** · "
            f"Errors: **{counts['errors']}** · Skipped: **{counts['skipped']}**"
        )
    benchmark = report["compact_benchmark"]
    if benchmark is not None:
        lines.extend(
            [
                "",
                "### Compact benchmark (offline)",
                "",
                "Provider calls: **0**. " + BENCHMARK_NOTE,
                "",
                "| Scenario | Requests/profile | Standard | Compact | Saved | Saved % |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in benchmark["scenarios"]:
            lines.append(
                f"| {row['name']} | {row['request_count_per_profile']} | "
                f"{row['standard_input_estimate']} | {row['compact_input_estimate']} | "
                f"{row['saved_estimate']} | {row['saved_percent_estimate']:.2f}% |"
            )
    elif report["scope"] == "api":
        lines.extend(["", "Compact benchmark evidence unavailable."])
    lines.extend(
        ["", "Evidence covers CI fixtures only, not production readiness or live models.", ""]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("api", "web"), required=True)
    parser.add_argument("--lint", choices=OUTCOMES, required=True)
    parser.add_argument("--typecheck", choices=OUTCOMES, required=True)
    parser.add_argument("--tests", choices=OUTCOMES, required=True)
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--benchmark-status", choices=OUTCOMES)
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    checks = {"lint": args.lint, "typecheck": args.typecheck, "tests": args.tests}
    if args.scope == "api":
        if args.benchmark_status is None:
            parser.error("API scope requires --benchmark-status")
        checks["benchmark"] = args.benchmark_status
    report = build_report(
        scope=args.scope,
        revision=os.getenv("GITHUB_SHA"),
        run_id=os.getenv("GITHUB_RUN_ID"),
        outcomes=checks,
        junit=args.junit,
        benchmark=args.benchmark,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "qa-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    md = render_markdown(report)
    (args.output_dir / "qa-report.md").write_text(md, encoding="utf-8")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as file:
            file.write(md)
    print(md)
    return 0 if report["status"] in ("passed", "passed_with_skips") else 1


if __name__ == "__main__":
    raise SystemExit(main())
