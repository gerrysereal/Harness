"""Offline ARTEX v0.7.2 Findings JSON -> Harness preview metadata.

Select only explicitly authorized findings. Do not copy free text or raw evidence.
No HTTP, subprocess, database, secrets, or model access.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_SOURCE_BYTES = 1024 * 1024
MAX_OUTPUT_BYTES = 64 * 1024
MAX_FINDINGS = 100
_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", re.ASCII)
_FINDING_ID = re.compile(r"[1-9][0-9]{0,18}", re.ASCII)
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})"
)
_SEVERITIES = frozenset(("critical", "high", "medium", "low"))
_STATUSES = frozenset((
    "pending", "in_progress", "confirmed", "resolved", "fixed",
    "false_positive", "ignored", "duplicate", "risk_accepted",
))
_PROVENANCES = frozenset(("synthetic", "operator-reviewed"))


class MetadataError(ValueError):
    """Static diagnostic; never includes input fields or contents."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise MetadataError("Duplicate JSON field")
        obj[key] = value
    return obj


def _invalid_constant(_: str) -> None:
    raise MetadataError("Invalid JSON constant")


def _safe_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise MetadataError("Invalid project or source instance identifier")
    return value


def _utc(value: object) -> str:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise MetadataError("Invalid ARTEX timestamp")
    # datetime.fromisoformat accepts some nonstandard timezone offsets; reject them.
    if not value.endswith("Z"):
        hour, minute = value[-5:].split(":")
        if int(hour) > 23 or int(minute) > 59:
            raise MetadataError("Invalid ARTEX timestamp")
    try:
        return (
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            .astimezone(UTC)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )
    except (ValueError, OverflowError):
        raise MetadataError("Invalid ARTEX timestamp") from None


def _count(value: object) -> int:
    if type(value) is not int or not 0 <= value <= 1_000_000_000:
        raise MetadataError("Invalid ARTEX count or version")
    return value


def convert_export(
    raw: bytes, *, project: str, source_instance: str, provenance: str,
) -> bytes:
    """Convert an untrusted, bounded native export to a narrow preview document."""
    project = _safe_identifier(project)
    source_instance = _safe_identifier(source_instance)
    if provenance not in _PROVENANCES:
        raise MetadataError("Explicit provenance required")
    if not raw or len(raw) > MAX_SOURCE_BYTES:
        raise MetadataError("Source exceeds size limit or is empty")
    try:
        data = json.loads(
            raw.decode("utf-8-sig"), object_pairs_hook=_unique_object,
            parse_constant=_invalid_constant,
        )
    except (UnicodeError, ValueError, RecursionError):
        raise MetadataError("Invalid JSON export") from None
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_FINDINGS:
        raise MetadataError("Select 1 to 100 findings in ARTEX JSON export")
    findings: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in data:
        if not isinstance(row, dict):
            raise MetadataError("Expected ARTEX finding metadata object")
        stable_id = row.get("finding_id")
        # Native Findings JSON sets both fields to the standalone row ID.
        if (
            not isinstance(stable_id, str)
            or not _FINDING_ID.fullmatch(stable_id)
            or int(stable_id) > 2**63 - 1
            or row.get("id") != stable_id
        ):
            raise MetadataError("Missing or inconsistent standalone finding ID")
        if stable_id in seen:
            raise MetadataError("Duplicate standalone finding ID in source")
        seen.add(stable_id)
        severity = row.get("severity")
        if not isinstance(severity, str) or severity not in _SEVERITIES:
            raise MetadataError("Unknown ARTEX severity")
        status = row.get("status")
        if not isinstance(status, str) or status not in _STATUSES:
            raise MetadataError("Unknown ARTEX workflow status")
        count = _count(row.get("traffic_count"))
        version = _count(row.get("evidence_version"))
        ts = _utc(row.get("ts"))
        # Never select name, vulnclass, assets, report, summary, evidence, notes, or bindings.
        # Counts and workflow labels are imported claims, not independent proof.
        findings.append({
            "project": project,
            "source_instance": source_instance,
            "finding_id": f"artex-{stable_id}",
            "provenance": provenance,
            "severity": severity,
            "title": f"ARTEX finding #{stable_id}",
            "summary": (
                f"Source metadata only: ARTEX workflow status {status}; "
                f"traffic count {count}; evidence version {version}. "
                "Not verified by Harness. Original content remains in ARTEX."
            ),
            "remediation": (
                "Review the original finding in ARTEX, then add a sanitized "
                "summary and remediation after operator review."
            ),
            "observed_at_utc": ts,
        })
    output = json.dumps(
        {"schema_version": 1, "format": "harness-security-preview", "findings": findings},
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8") + b"\n"
    if len(output) > MAX_OUTPUT_BYTES:
        raise MetadataError("Converted output exceeds preview limit; select fewer findings")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="ARTEX Findings JSON file")
    parser.add_argument("--output", required=True, type=Path, help="New Harness JSON file")
    parser.add_argument("--project", required=True, help="Stable authorized project identifier")
    parser.add_argument("--source-instance", required=True, help="Stable ARTEX instance identifier")
    parser.add_argument("--provenance", required=True, choices=sorted(_PROVENANCES))
    args = parser.parse_args(argv)
    try:
        with args.input.open("rb") as source:
            raw = source.read(MAX_SOURCE_BYTES + 1)
        converted = convert_export(
            raw, project=args.project, source_instance=args.source_instance,
            provenance=args.provenance,
        )
        # Never overwrite the native export or another existing file.
        with args.output.open("xb") as destination:
            destination.write(converted)
    except MetadataError as error:
        print(f"Conversion rejected: {error}", file=sys.stderr)
        return 2
    except OSError:
        print("Conversion failed: cannot read input or create a new output file", file=sys.stderr)
        return 2
    print("Metadata conversion complete. Review the new JSON before importing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
