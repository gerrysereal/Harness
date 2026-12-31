import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class UsageLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    model_id: str
    source: str
    tokens_in: int
    tokens_out: int
    cached_tokens: int = 0
    tokens_saved: int = 0
    usage_kind: str | None = None
    estimated_system_tokens: int | None = None
    estimated_history_tokens: int | None = None
    estimated_tool_tokens: int | None = None
    api_profile: str | None = None
    context_saved_estimate: int | None = None
    error_code: str | None = None
    upstream_status: int | None = None
    request_id: str | None = None
    cost_usd: float = 0.0
    cache_layer: str = "none"
    latency_ms: int
    status: str
    created_at: datetime


class SourceUsageSummary(BaseModel):
    source: str
    requests: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int = 0


class ModelUsageSummary(BaseModel):
    model_id: str
    requests: int
    tokens_in: int
    tokens_out: int
    cached_tokens: int = 0
    tokens_saved: int = 0
    cost_usd: float = 0.0
    avg_latency_ms: int


class OutcomeUsageSummary(BaseModel):
    requests: int = 0
    tokens: int = 0


class ProfileUsageSummary(BaseModel):
    profile: str
    requests: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    cached_tokens: int = 0
    cache_hit_saved_estimate: int = 0
    context_saved_estimate: int = 0
    context_other_estimate: int = 0
    outcomes: dict[str, OutcomeUsageSummary] = Field(default_factory=dict)
    usage_kind_tokens: dict[str, int] = Field(default_factory=dict)


class GatewayDiagnostic(BaseModel):
    kind: Literal["local_rejection", "accounting_uncertain"]
    request_id: str
    code: str
    route: str
    http_status: int | None
    tokens_in: int
    tokens_out: int
    cached_tokens: int
    usage_kind: str
    created_at: datetime


class UserUsageSummary(BaseModel):
    today_tokens_used: int
    daily_token_quota: int
    today_cost_usd: float = 0.0
    daily_cost_limit_usd: float = 0.0
    rate_limit_rpm: int
    total_requests: int
    total_tokens_in: int
    total_tokens_out: int
    total_cached_tokens: int = 0
    total_tokens_saved: int = 0
    total_cost_usd: float = 0.0
    total_zero_cost_tokens: int = 0
    today_zero_cost_tokens: int = 0
    by_model: list[ModelUsageSummary]
    recent: list[UsageLogOut]
    gateway_diagnostics: list[GatewayDiagnostic] = Field(default_factory=list)
    today_by_source: list[SourceUsageSummary] = Field(default_factory=list)
    today_by_model: list[ModelUsageSummary] = Field(default_factory=list)
    today_usage_kind_tokens: dict[str, int] = Field(default_factory=dict)
    today_by_profile: list[ProfileUsageSummary] = Field(default_factory=list)
    quota_window_start: datetime
    quota_window_end: datetime
    as_of: datetime
