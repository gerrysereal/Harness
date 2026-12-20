import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["auto", "ollama", "openai"] = "auto"
    base_url: str = Field(min_length=7, max_length=500)
    api_key: str = Field(default="", max_length=500)
    default_concurrency: int = Field(default=1, ge=1, le=100)
    auto_sync: bool = True


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: Literal["auto", "ollama", "openai"] | None = None
    base_url: str | None = Field(default=None, min_length=7, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    default_concurrency: int | None = Field(default=None, ge=1, le=100)
    auto_sync: bool | None = None
    enabled: bool | None = None


class ProviderOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    base_url: str
    has_api_key: bool
    default_concurrency: int
    auto_sync: bool
    enabled: bool
    model_count: int
    last_synced_at: datetime | None
    last_error: str | None


class ProviderSyncOut(BaseModel):
    provider: ProviderOut
    synced: int
    added: int
    updated: int
    disabled: int
    error: str | None = None
