import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class KbCollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    is_global: bool = False


class KbCollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    is_global: bool
    can_edit: bool = True
    doc_count: int = 0
    chunk_count: int = 0
    created_at: datetime


class KbNoteCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=200_000)


class KbDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    collection_id: uuid.UUID
    title: str
    source_type: str
    chunk_count: int
    total_tokens: int
    created_at: datetime


class KbSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    collection_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    top_k: int = Field(default=4, ge=1, le=10)


class KbSearchHitOut(BaseModel):
    citation: str
    collection_id: str
    collection_name: str
    document_id: str
    document_title: str
    chunk_index: int
    score: float
    token_count: int
    preview: str
