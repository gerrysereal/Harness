import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UsageLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    model_id: str
    source: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    status: str
    created_at: datetime


class ModelUsageSummary(BaseModel):
    model_id: str
    requests: int
    tokens_in: int
    tokens_out: int
    avg_latency_ms: int


class UserUsageSummary(BaseModel):
    today_tokens_used: int
    daily_token_quota: int
    rate_limit_rpm: int
    total_requests: int
    total_tokens_in: int
    total_tokens_out: int
    by_model: list[ModelUsageSummary]
    recent: list[UsageLogOut]
