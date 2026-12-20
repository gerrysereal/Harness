import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_name: str
    content_type: str
    extension: str
    size_bytes: int
    total_tokens: int
    chunk_count: int
    status: str
    created_at: datetime


class ReadFileToolRequest(BaseModel):
    file_id: str = Field(min_length=1, max_length=64)
    start_chunk: int = Field(default=0, ge=0)
    max_chunks: int = Field(default=3, ge=1, le=6)


class SearchFilesToolRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    conversation_id: uuid.UUID | None = None
    max_results: int = Field(default=4, ge=1, le=8)


class ToolOutputResponse(BaseModel):
    output: str
    seen: list[dict[str, Any]]
