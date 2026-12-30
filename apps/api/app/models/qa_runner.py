from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class QaRunnerLatest(Base):
    __tablename__ = "qa_runner_latest"

    project_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    # Fixed UTC ISO strings preserve chronological comparison on SQLite and PostgreSQL.
    finished_at: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[str] = mapped_column(String(32), nullable=False)
    report_json: Mapped[str] = mapped_column(Text, nullable=False)


class QaRunnerHistory(Base):
    __tablename__ = "qa_runner_history"

    project_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    finished_at: Mapped[str] = mapped_column(String(32), primary_key=True)
    received_at: Mapped[str] = mapped_column(String(32), nullable=False)
    report_json: Mapped[str] = mapped_column(Text, nullable=False)
