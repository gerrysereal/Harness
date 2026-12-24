import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.user import utcnow


class GuardIncident(Base):
    """Privacy-safe AI Guard audit log (stores rule metadata only, never raw prompts/secrets)."""

    __tablename__ = "guard_incidents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="web")
    direction: Mapped[str] = mapped_column(String(24), nullable=False, default="input")
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    categories: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    rules: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
