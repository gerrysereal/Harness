import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class SecurityProject(Base):
    """Owner-scoped metadata intake label; not an executable target definition."""

    __tablename__ = "security_projects"
    __table_args__ = (
        UniqueConstraint("user_id", "slot", name="uq_security_projects_owner_slot"),
        UniqueConstraint(
            "user_id", "project", "source_instance", name="uq_security_projects_scope",
        ),
        CheckConstraint("slot >= 1 AND slot <= 20", name="ck_security_projects_slot"),
        CheckConstraint(
            "provenance IN ('synthetic', 'operator-reviewed')",
            name="ck_security_projects_provenance",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    slot: Mapped[int] = mapped_column(Integer, nullable=False)
    project: Mapped[str] = mapped_column(String(80), nullable=False)
    source_instance: Mapped[str] = mapped_column(String(80), nullable=False)
    provenance: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
