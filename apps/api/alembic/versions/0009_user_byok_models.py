"""Add owner_user_id and upstream_model_id to models for per-user BYOK support.

Revision ID: 0009_user_byok
Revises: 0008_mcp_servers
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_user_byok"
down_revision: str | None = "0008_mcp_servers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "models",
        sa.Column(
            "owner_user_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_models_owner_user_id", "models", ["owner_user_id"])
    op.add_column(
        "models",
        sa.Column("upstream_model_id", sa.String(160), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("models", "upstream_model_id")
    op.drop_index("ix_models_owner_user_id", table_name="models")
    op.drop_column("models", "owner_user_id")
