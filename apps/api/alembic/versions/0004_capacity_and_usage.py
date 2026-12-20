"""Add user quota overrides and usage_logs table.

Revision ID: 0004_capacity_usage
Revises: 0003_files_chunks
Create Date: 2026-12-19
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_capacity_usage"
down_revision: str | None = "0003_files_chunks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("daily_token_quota", sa.Integer(), nullable=True))
    op.add_column("users", sa.Column("rate_limit_rpm", sa.Integer(), nullable=True))

    op.create_table(
        "usage_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("model_id", sa.String(120), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="web"),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="ok"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_usage_logs_user_id", "usage_logs", ["user_id"])
    op.create_index("ix_usage_logs_model_id", "usage_logs", ["model_id"])
    op.create_index("ix_usage_logs_created_at", "usage_logs", ["created_at"])


def downgrade() -> None:
    op.drop_table("usage_logs")
    op.drop_column("users", "rate_limit_rpm")
    op.drop_column("users", "daily_token_quota")
