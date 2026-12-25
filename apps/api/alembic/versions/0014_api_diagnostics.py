"""Add safe API profile and failure diagnostics.

Revision ID: 0014_api_diagnostics
Revises: 0013_api_usage_breakdown
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0014_api_diagnostics"
down_revision: str | None = "0013_api_usage_breakdown"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("usage_logs", sa.Column("api_profile", sa.String(16), nullable=True))
    op.add_column("usage_logs", sa.Column("context_saved_estimate", sa.Integer(), nullable=True))
    op.add_column("usage_logs", sa.Column("error_code", sa.String(40), nullable=True))
    op.add_column("usage_logs", sa.Column("upstream_status", sa.Integer(), nullable=True))
    op.add_column("usage_logs", sa.Column("request_id", sa.String(40), nullable=True))


def downgrade() -> None:
    for name in (
        "request_id",
        "upstream_status",
        "error_code",
        "context_saved_estimate",
        "api_profile",
    ):
        op.drop_column("usage_logs", name)
