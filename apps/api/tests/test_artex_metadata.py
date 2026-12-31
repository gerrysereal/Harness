from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.evals.artex_metadata import (
    MAX_SOURCE_BYTES,
    MetadataError,
    convert_export,
    main,
)

FIXTURE = Path(__file__).resolve().parents[3] / "docs/examples/artex-findings.synthetic.json"
RAW = FIXTURE.read_bytes()
ROW = json.loads(RAW)[0]


def convert(raw: bytes, **overrides: str) -> bytes:
    return convert_export(raw, **{
        "project": "synthetic-lab",
        "source_instance": "artex-lab-01",
        "provenance": "synthetic",
        **overrides,
    })


def encode(*rows: object) -> bytes:
    return json.dumps(rows).encode()


def test_fixture_maps_only_allowlisted_metadata() -> None:
    out = convert(RAW)
    data = json.loads(out)
    assert data["format"] == "harness-security-preview"
    assert data["schema_version"] == 1
    assert len(data["findings"]) == 1
    finding = data["findings"][0]
    assert finding["finding_id"] == "artex-42"
    assert finding["severity"] == "medium"
    assert finding["provenance"] == "synthetic"
    assert finding["observed_at_utc"] == "2026-12-31T00:00:00Z"
    assert "DO_NOT_COPY" not in out.decode()
    assert "raw text marker" not in out.decode()
    assert "SYNTHETIC fixture only" not in out.decode()
    assert b"not verified" in out.lower()
    assert convert(RAW) == out


def test_ignores_sensitive_fields_even_if_nested() -> None:
    raw = encode({
        **ROW, "assets": [{"label": "PRIVATE_ASSET"}], "name": "PRIVATE_NAME",
        "traffic_bindings": [{"snapshot": {"request": "PRIVATE_DATA"}}],
        "extra": {"api_key": "PRIVATE_SECRET"}, "verification_note": "PRIVATE_NOTE",
    })
    assert b"PRIVATE" not in convert(raw)


@pytest.mark.parametrize("change", [
    {"finding_id": "43"}, {"id": 42}, {"finding_id": ""},
    {"finding_id": "9223372036854775808", "id": "9223372036854775808"},
    {"severity": "unknown"}, {"status": ["confirmed"]}, {"status": "resolved; private"},
    {"ts": "2026-02-30T00:00:00Z"}, {"ts": "2026-12-31T00:00:00+00:60"},
    {"ts": "2026-12-31"}, {"traffic_count": True}, {"traffic_count": -1},
    {"evidence_version": 1.5},
])
def test_invalid_records_rejected(change: dict[str, object]) -> None:
    with pytest.raises(MetadataError):
        convert(encode({**ROW, **change}))


def test_rejects_malformed_duplicate_and_oversized_input() -> None:
    for raw in [
        b"{}", b"[]", b"not JSON", b"\xff", b" " * (MAX_SOURCE_BYTES + 1),
        b'[{"id":"1","id":"2"}]', b"[NaN]", encode(ROW, ROW),
        encode(*[{**ROW, "id": str(i + 1), "finding_id": str(i + 1)} for i in range(101)]),
    ]:
        with pytest.raises(MetadataError):
            convert(raw)


def test_rejects_invalid_project_and_provenance() -> None:
    for overrides in [
        {"project": "https://internal.example"}, {"source_instance": ""},
        {"provenance": "verified"},
    ]:
        with pytest.raises(MetadataError):
            convert(RAW, **overrides)


def test_cli_never_overwrites_or_echoes_contents(tmp_path: Path, capsys: pytest.CaptureFixture[
    str
]) -> None:
    source = tmp_path / "native.json"
    source.write_bytes(RAW)
    target = tmp_path / "preview.json"
    argv = [
        "--input", str(source), "--output", str(target), "--project", "synthetic-lab",
        "--source-instance", "demo", "--provenance", "synthetic",
    ]
    assert main(argv) == 0
    first = target.read_bytes()
    assert main(argv) == 2
    assert target.read_bytes() == first
    assert source.read_bytes() == RAW
    assert "DO_NOT_COPY" not in capsys.readouterr().out
    assert main([*argv[:3], str(source), *argv[4:]]) == 2
    assert source.read_bytes() == RAW
