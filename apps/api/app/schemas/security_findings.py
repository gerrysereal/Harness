import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

MAX_FINDINGS = 100
MAX_COLLECTION_BYTES = 64 * 1024
MAX_REQUEST_BYTES = MAX_COLLECTION_BYTES + 1024

Identifier = Annotated[str, Field(min_length=1, max_length=80)]
Revision = Annotated[int, Field(ge=0, le=2_000_000_000)]
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", re.ASCII)
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{3})?Z", re.ASCII)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class FindingIdentity(StrictModel):
    project: Identifier
    source_instance: Identifier
    finding_id: Identifier

    @field_validator("project", "source_instance", "finding_id")
    @classmethod
    def identifier(cls, value: str) -> str:
        if not _ID.fullmatch(value):
            raise ValueError("Invalid finding identifier")
        return value

    def identity(self) -> tuple[str, str, str]:
        return self.project, self.source_instance, self.finding_id


class ReviewedFinding(FindingIdentity):
    provenance: Literal["operator-reviewed"]
    severity: Literal["critical", "high", "medium", "low", "info"]
    title: Annotated[str, Field(min_length=1, max_length=120)]
    summary: Annotated[str, Field(min_length=1, max_length=500)]
    remediation: Annotated[str, Field(min_length=1, max_length=500)]
    observed_at_utc: str

    @field_validator("title", "summary", "remediation")
    @classmethod
    def plain_text(cls, value: str) -> str:
        if not value.strip() or _UNSAFE.search(value):
            raise ValueError("Invalid metadata text")
        # Match JS UTF-16 code-unit limits, not Python code-point limits.
        try:
            units = len(value.encode("utf-16-le")) // 2
        except UnicodeError:
            raise ValueError("Invalid metadata text") from None
        if units > 500:
            raise ValueError("Metadata too long")
        return value

    @field_validator("title")
    @classmethod
    def title_units(cls, value: str) -> str:
        if len(value.encode("utf-16-le")) // 2 > 120:
            raise ValueError("Title too long")
        return value

    @field_validator("observed_at_utc")
    @classmethod
    def timestamp(cls, value: str) -> str:
        if not _UTC.fullmatch(value):
            raise ValueError("Invalid UTC timestamp")
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat(
                timespec="milliseconds"
            ).replace("+00:00", "Z")
        except ValueError:
            raise ValueError("Invalid UTC timestamp") from None


class SaveFindings(StrictModel):
    expected_revision: Revision
    reviewed: Literal[True]
    findings: Annotated[list[ReviewedFinding], Field(min_length=1, max_length=MAX_FINDINGS)]

    @field_validator("reviewed", mode="before")
    @classmethod
    def review_required(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Review required")
        return True


class RemoveFinding(FindingIdentity):
    expected_revision: Revision
    confirm: Literal[True]

    @field_validator("confirm", mode="before")
    @classmethod
    def confirmation_required(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Confirmation required")
        return True


class FindingsCollection(StrictModel):
    revision: Revision
    updated_at: str | None
    findings: Annotated[list[ReviewedFinding], Field(max_length=MAX_FINDINGS)]


finding_list = TypeAdapter(list[ReviewedFinding])


class FindingAnalysisRequest(FindingIdentity):
    expected_revision: Revision
    model_id: Annotated[str, Field(min_length=1, max_length=120)]
    locale: Literal["id", "en"] = "id"

    @field_validator("model_id")
    @classmethod
    def explicit_model(cls, value: str) -> str:
        if value == "auto" or value.strip() != value or not value:
            raise ValueError("Select explicit model")
        return value


class FindingAnalysisRun(FindingAnalysisRequest):
    preview_key: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    confirm: Literal[True]

    @field_validator("confirm", mode="before")
    @classmethod
    def confirmation_required(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Analysis approval required")
        return True
