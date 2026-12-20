"""Add providers table and model provider/temperature columns.

Revision ID: 0007_providers_temp
Revises: 0006_tool_settings
Create Date: 2026-12-20
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007_providers_temp"
down_revision: str | None = "0006_tool_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "providers",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False, unique=True),
        sa.Column("kind", sa.String(20), nullable=False, server_default="auto"),
        sa.Column("base_url", sa.String(500), nullable=False),
        sa.Column("api_key_encrypted", sa.Text(), nullable=False, server_default=""),
        sa.Column("default_concurrency", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("auto_sync", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column(
        "models",
        sa.Column(
            "provider_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("providers.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_models_provider_id", "models", ["provider_id"])
    op.add_column("models", sa.Column("provider_name", sa.String(120), nullable=True))
    op.add_column(
        "models",
        sa.Column("temperature", sa.Float(), nullable=False, server_default="0.3"),
    )


def downgrade() -> None:
    op.drop_column("models", "temperature")
    op.drop_column("models", "provider_name")
    op.drop_index("ix_models_provider_id", table_name="models")
    op.drop_column("models", "provider_id")
    op.drop_table("providers")
