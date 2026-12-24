import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.usage import ModelUsageSummary, UsageLogOut


class AdminUserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    is_active: bool
    daily_token_quota: int
    daily_cost_limit_usd: float = 0.0
    rate_limit_rpm: int
    today_tokens_used: int
    created_at: datetime


class AdminUserUpdate(BaseModel):
    is_active: bool | None = None
    role: Literal["user", "admin"] | None = None
    daily_token_quota: int | None = Field(default=None, ge=1, le=50_000_000)
    daily_cost_limit_usd: float | None = Field(default=None, ge=0.0, le=10_000.0)
    rate_limit_rpm: int | None = Field(default=None, ge=1, le=10_000)


class AdminModelCreate(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    display_name: str = Field(min_length=1, max_length=160)
    base_url: str = Field(min_length=7, max_length=500)
    api_key: str = Field(default="", max_length=500)
    context_limit: int = Field(default=8192, ge=512, le=2_000_000)
    max_output: int = Field(default=2048, ge=64, le=128_000)
    temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    supports_tools: bool = False
    concurrency_limit: int = Field(default=1, ge=1, le=100)
    price_input_per_1m: float = Field(default=0.0, ge=0.0, le=1000.0)
    price_cached_per_1m: float = Field(default=0.0, ge=0.0, le=1000.0)
    price_output_per_1m: float = Field(default=0.0, ge=0.0, le=1000.0)
    enabled: bool = True


class AdminModelUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    base_url: str | None = Field(default=None, min_length=7, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    context_limit: int | None = Field(default=None, ge=512, le=2_000_000)
    max_output: int | None = Field(default=None, ge=64, le=128_000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    supports_tools: bool | None = None
    concurrency_limit: int | None = Field(default=None, ge=1, le=100)
    price_input_per_1m: float | None = Field(default=None, ge=0.0, le=1000.0)
    price_cached_per_1m: float | None = Field(default=None, ge=0.0, le=1000.0)
    price_output_per_1m: float | None = Field(default=None, ge=0.0, le=1000.0)
    enabled: bool | None = None


class AdminModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    provider_name: str | None = None
    base_url: str
    has_api_key: bool
    context_limit: int
    max_output: int
    temperature: float = 0.3
    supports_tools: bool
    concurrency_limit: int
    price_input_per_1m: float = 0.0
    price_cached_per_1m: float = 0.0
    price_output_per_1m: float = 0.0
    enabled: bool


class AdminUsageSummary(BaseModel):
    total_users: int
    active_users: int
    total_requests: int
    total_tokens_in: int
    total_tokens_out: int
    total_cached_tokens: int = 0
    total_tokens_saved: int = 0
    total_cost_usd: float = 0.0
    by_model: list[ModelUsageSummary]
    recent: list[UsageLogOut]


class AdminToolFlagsOut(BaseModel):
    calculator: bool
    web_fetch: bool
    web_search: bool


class AdminToolFlagsUpdate(BaseModel):
    calculator: bool | None = None
    web_fetch: bool | None = None
    web_search: bool | None = None


class AdminModelDiscoverRequest(BaseModel):
    base_url: str = Field(min_length=7, max_length=500)
    api_key: str = Field(default="", max_length=500)


class AdminModelDiscoverResponse(BaseModel):
    models: list[str]


class AdminGuardSettingsOut(BaseModel):
    redact_secrets: bool
    redact_pii_id: bool = True
    injection_mode: Literal["off", "warn", "block"]
    output_filter: bool
    custom_blocklist: str = ""
    cooldown_threshold: int = 5
    cooldown_sec: int = 60


class AdminGuardSettingsUpdate(BaseModel):
    redact_secrets: bool | None = None
    redact_pii_id: bool | None = None
    injection_mode: Literal["off", "warn", "block"] | None = None
    output_filter: bool | None = None
    custom_blocklist: str | None = Field(default=None, max_length=2000)
    cooldown_threshold: int | None = Field(default=None, ge=0, le=50)
    cooldown_sec: int | None = Field(default=None, ge=10, le=3600)


class GuardIncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID | None
    source: str
    direction: str
    action: str
    categories: str
    rules: str
    severity: str
    created_at: datetime


class GuardIncidentSummaryOut(BaseModel):
    total: int
    blocked: int
    redacted: int
    warned: int
    recent: list[GuardIncidentOut]
