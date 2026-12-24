import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class EvalCaseInput(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    prompt: str = Field(min_length=1, max_length=4000)
    expected_keywords: list[str] = Field(default_factory=list, max_length=20)
    forbidden_keywords: list[str] = Field(default_factory=list, max_length=20)
    max_tokens: int = Field(default=512, ge=64, le=2048)


class EvalSuiteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    cases: list[EvalCaseInput] = Field(min_length=1, max_length=20)


class EvalSuiteOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    cases: list[dict[str, Any]]
    created_at: datetime


class EvalRunRequest(BaseModel):
    model_ids: list[str] = Field(min_length=1, max_length=6)
    effort: Literal["low", "medium", "high"] = "low"


class EvalRunOut(BaseModel):
    id: uuid.UUID
    suite_id: uuid.UUID
    suite_name: str = ""
    model_ids: list[str]
    status: str
    summary: list[dict[str, Any]]
    results: list[dict[str, Any]]
    created_at: datetime
