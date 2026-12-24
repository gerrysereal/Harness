from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

EffortLevel = Literal["low", "medium", "high"]


class ModelPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    provider_name: str | None = None
    context_limit: int
    max_output: int
    temperature: float = 0.3
    supports_tools: bool
    concurrency_limit: int


class ChatRequest(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    model_id: str | None = Field(default=None, max_length=120)
    effort: EffortLevel = "medium"
    kb_collection_ids: list[str] = Field(default_factory=list, max_length=20)
    agent_mode: bool = False


class RegenerateRequest(BaseModel):
    model_id: str | None = Field(default=None, max_length=120)
    effort: EffortLevel = "medium"
    kb_collection_ids: list[str] = Field(default_factory=list, max_length=20)
    agent_mode: bool = False


class EditMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    model_id: str | None = Field(default=None, max_length=120)
    effort: EffortLevel = "medium"
    kb_collection_ids: list[str] = Field(default_factory=list, max_length=20)
    agent_mode: bool = False
