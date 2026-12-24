"""Add optional API usage provenance and estimated prompt components.

Revision ID: 0013_api_usage_breakdown
Revises: 0012_wave3_eval_qa
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0013_api_usage_breakdown"
down_revision: str | None = "0012_wave3_eval_qa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("usage_logs", sa.Column("usage_kind", sa.String(16), nullable=True))
    for name in ("estimated_system_tokens", "estimated_history_tokens", "estimated_tool_tokens"):
        op.add_column("usage_logs", sa.Column(name, sa.Integer(), nullable=True))


def downgrade() -> None:
    for name in (
        "estimated_tool_tokens",
        "estimated_history_tokens",
        "estimated_system_tokens",
        "usage_kind",
    ):
        op.drop_column("usage_logs", name)
