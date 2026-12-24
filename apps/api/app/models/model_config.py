import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.user import utcnow


class ModelConfig(Base):
    __tablename__ = "models"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    provider_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("providers.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    provider_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    upstream_model_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    context_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=8192)
    max_output: Mapped[int] = mapped_column(Integer, nullable=False, default=2048)
    temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.3)
    supports_tools: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    concurrency_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    price_input_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    price_cached_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    price_output_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    @property
    def effective_upstream_id(self) -> str:
        return self.upstream_model_id or self.id
