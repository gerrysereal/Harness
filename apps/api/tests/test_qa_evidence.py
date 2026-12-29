import json
from pathlib import Path

import pytest

from app.evals.compact_benchmark import build_scenarios, measure_scenario
from app.evals.qa_evidence import ESTIMATE, build_report, render_markdown


def test_report_pass_and_sanitized_counts(tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<testsuites><testsuite><testcase name="private"><system-out>SECRET</system-out>'
        '</testcase><testcase name="skip"><skipped message="PRIVATE"/></testcase>'
        '</testsuite></testsuites>',
        encoding="utf-8",
    )
    bench = tmp_path / "benchmark.json"
    from dataclasses import asdict

    bench.write_text(
        json.dumps(
            {
                "measurement": ESTIMATE,
                "provider_calls": 0,
                "scenarios": [asdict(measure_scenario(case)) for case in build_scenarios()],
            }
        ),
        encoding="utf-8",
    )
    report = build_report(
        scope="api",
        revision="a" * 40,
        run_id="123",
        outcomes=dict.fromkeys(("lint", "typecheck", "tests", "benchmark"), "success"),
        junit=junit,
        benchmark=bench,
    )
    assert report["status"] == "passed_with_skips"
    assert report["test_counts"] == dict(passed=1, failed=0, errors=0, skipped=1)
    assert report["revision"] == "a" * 40
    assert report["compact_benchmark"]["provider_calls"] == 0
    assert len(report["compact_benchmark"]["scenarios"]) == 5
    md = render_markdown(report)
    assert "repeated_workspace" in md
    assert "not provider billing" in md
    assert "SECRET" not in json.dumps(report) + md
    assert "PRIVATE" not in json.dumps(report) + md


@pytest.mark.parametrize(
    ("outcome", "xml", "expected"),
    [
        ("success", "<testsuite/>", "incomplete"),
        ("success", "<broken", "failed"),
        ("success", None, "failed"),
        ("success", "<testsuite><testcase><failure/></testcase></testsuite>", "failed"),
        ("failure", None, "failed"),
        ("failure", "<testsuite><testcase><error/></testcase></testsuite>", "failed"),
        ("skipped", "<testsuite><testcase/></testsuite>", "incomplete"),
        ("cancelled", "<testsuite><testcase/></testsuite>", "incomplete"),
        ("success", "<testsuite><testcase><skipped/></testcase></testsuite>", "incomplete"),
    ],
)
def test_not_a_pass(
    tmp_path: Path, outcome: str, xml: str | None, expected: str
) -> None:
    junit = tmp_path / "junit.xml"
    if xml is not None:
        junit.write_text(xml, encoding="utf-8")
    report = build_report(
        scope="web",
        revision="not-a-hash",
        run_id=None,
        outcomes={"lint": "success", "typecheck": "success", "tests": outcome},
        junit=junit,
    )
    assert report["status"] == expected
    assert report["revision"] is None
    if outcome in ("skipped", "cancelled"):
        assert report["test_counts"] is None


@pytest.mark.parametrize("status", ["success", "failure", "skipped"])
def test_missing_benchmark_never_passes(tmp_path: Path, status: str) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text("<testsuite><testcase/></testsuite>", encoding="utf-8")
    report = build_report(
        scope="api",
        revision=None,
        run_id=None,
        outcomes={"lint": "success", "typecheck": "success", "tests": "success",
                  "benchmark": status},
        junit=junit,
        benchmark=tmp_path / "missing.json",
    )
    assert report["status"] != "passed"
    assert report["compact_benchmark"] is None


def test_invalid_benchmark_not_trusted(tmp_path: Path) -> None:
    junit = tmp_path / "junit.xml"
    junit.write_text("<testsuite><testcase/></testsuite>", encoding="utf-8")
    bench = tmp_path / "bench.json"
    bench.write_text(
        json.dumps({"measurement": ESTIMATE, "provider_calls": 1, "scenarios": [{}]}),
        encoding="utf-8",
    )
    report = build_report(
        scope="api", revision=None, run_id=None,
        outcomes=dict.fromkeys(("lint", "typecheck", "tests", "benchmark"), "success"),
        junit=junit, benchmark=bench,
    )
    assert report["status"] == "failed"
    assert report["checks"]["benchmark"] == "invalid_evidence"
