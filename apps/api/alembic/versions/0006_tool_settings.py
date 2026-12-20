"""Add app_settings table for admin tool toggles.

Revision ID: 0006_tool_settings
Revises: 0005_api_keys
Create Date: 2026-12-19
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_tool_settings"
down_revision: str | None = "0005_api_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.String(255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
