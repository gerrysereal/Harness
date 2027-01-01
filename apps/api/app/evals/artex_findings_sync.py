"""Push an explicitly reviewed, canonical metadata preview; never read ARTEX itself."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_BYTES = 64 * 1024
MAX_FINDINGS = 100
INGEST_PATH = "/security/artex/preview"
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", re.ASCII)
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}", re.ASCII)
FINDING_ID = re.compile(r"artex-([1-9][0-9]{0,18})", re.ASCII)
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
SUMMARY = re.compile(
    r"Source metadata only: ARTEX workflow status "
    r"(pending|in_progress|confirmed|resolved|fixed|"
    r"false_positive|ignored|duplicate|risk_accepted); "
    r"traffic count (0|[1-9][0-9]{0,9}); evidence version (0|[1-9][0-9]{0,9})\. "
    r"Not verified by Harness\. Original content remains in ARTEX\."
)
REMEDIATION = (
    "Review the original finding in ARTEX, then add a sanitized "
    "summary and remediation after operator review."
)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate metadata field")
        obj[key] = value
    return obj


def _constant(_: str) -> None:
    raise ValueError("Invalid JSON constant")


def validate_preview(raw: bytes, project: str, source: str) -> dict[str, Any]:
    """Accept only canonical output of the offline metadata converter, scoped to one project."""
    if not IDENTIFIER.fullmatch(project) or not IDENTIFIER.fullmatch(source):
        raise ValueError("Invalid configured scope")
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("Invalid preview size")
    try:
        obj = json.loads(raw, object_pairs_hook=_unique, parse_constant=_constant)
        if (
            not isinstance(obj, dict)
            or set(obj) != {"schema_version", "format", "findings"}
            or type(obj["schema_version"]) is not int
            or obj["schema_version"] != 1
            or obj["format"] != "harness-security-preview"
            or not isinstance(obj["findings"], list)
            or not 1 <= len(obj["findings"]) <= MAX_FINDINGS
        ):
            raise ValueError()
        seen: set[str] = set()
        provenance: str | None = None
        for row in obj["findings"]:
            if not isinstance(row, dict) or set(row) != {
                "project", "source_instance", "finding_id", "provenance", "severity", "title",
                "summary", "remediation", "observed_at_utc",
            } or not all(isinstance(v, str) for v in row.values()):
                raise ValueError()
            fid = FINDING_ID.fullmatch(row["finding_id"])
            summary = SUMMARY.fullmatch(row["summary"])
            if (
                row["project"] != project or row["source_instance"] != source
                or row["provenance"] not in ("synthetic", "operator-reviewed")
                or row["severity"] not in ("critical", "high", "medium", "low")
                or not fid or int(fid[1]) > 2**63 - 1
                or row["finding_id"] in seen or row["title"] != f"ARTEX finding #{fid[1]}"
                or not summary or int(summary[2]) > 1_000_000_000
                or int(summary[3]) > 1_000_000_000
                or row["remediation"] != REMEDIATION
                or not TIMESTAMP.fullmatch(row["observed_at_utc"])
                or (provenance is not None and row["provenance"] != provenance)
            ):
                raise ValueError()
            datetime.fromisoformat(row["observed_at_utc"].replace("Z", "+00:00"))
            seen.add(row["finding_id"])
            provenance = row["provenance"]
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid canonical scoped metadata") from None
    return obj


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> None:
        return None


def send_preview(url: str, token: str, raw: bytes, project: str, source: str) -> bool:
    try:
        parsed = urlsplit(url)
        if not (
            parsed.scheme == "https" and parsed.hostname and parsed.port in (None, 443)
            and parsed.username is None and parsed.password is None
            and not parsed.query and not parsed.fragment and parsed.path == INGEST_PATH
            and TOKEN.fullmatch(token)
        ):
            return False
        preview = validate_preview(raw, project, source)
        request = Request(
            url, method="POST", data=json.dumps(preview, separators=(",", ":")).encode(),
            headers={
                "Authorization": f"Bearer {token}", "Content-Type": "application/json",
                "X-Harness-Project": project,
            },
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=10) as response:
            return bool(response.status == 202)
    except (OSError, URLError, ValueError, HTTPException):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--source-instance", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Local validation only")
    mode.add_argument("--send-reviewed", action="store_true", help="Send reviewed metadata once")
    args = parser.parse_args()
    try:
        with args.input.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
        preview = validate_preview(raw, args.project, args.source_instance)
    except (OSError, ValueError):
        print("Preview rejected: invalid scope, size, or canonical metadata", file=sys.stderr)
        return 2
    print(f"Validated metadata count={len(preview['findings'])}", flush=True)
    if args.check:
        return 0
    delivered = send_preview(
        os.environ.get("ARTEX_FINDINGS_INGEST_URL", ""),
        os.environ.get("ARTEX_FINDINGS_TOKEN", ""),
        raw, args.project, args.source_instance,
    )
    print(f"ARTEX preview delivered={str(delivered).lower()}", flush=True)
    return 0 if delivered else 1


if __name__ == "__main__":
    raise SystemExit(main())
