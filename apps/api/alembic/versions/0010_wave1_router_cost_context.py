"""Add Wave 1 columns: pricing, cost/cache telemetry, context summary, user cost cap.

Revision ID: 0010_wave1_router_cost
Revises: 0009_user_byok
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_wave1_router_cost"
down_revision: str | None = "0009_user_byok"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "models",
        sa.Column("price_input_per_1m", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "models",
        sa.Column("price_cached_per_1m", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "models",
        sa.Column("price_output_per_1m", sa.Float(), nullable=False, server_default="0"),
    )

    op.add_column(
        "usage_logs",
        sa.Column("cached_tokens", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "usage_logs",
        sa.Column("tokens_saved", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "usage_logs",
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "usage_logs",
        sa.Column("cache_layer", sa.String(24), nullable=False, server_default="none"),
    )

    op.add_column(
        "conversations",
        sa.Column("context_summary", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "context_summary_upto_count", sa.Integer(), nullable=False, server_default="0"
        ),
    )

    op.add_column(
        "users",
        sa.Column("daily_cost_limit_usd", sa.Float(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "daily_cost_limit_usd")
    op.drop_column("conversations", "context_summary_upto_count")
    op.drop_column("conversations", "context_summary")
    op.drop_column("usage_logs", "cache_layer")
    op.drop_column("usage_logs", "cost_usd")
    op.drop_column("usage_logs", "tokens_saved")
    op.drop_column("usage_logs", "cached_tokens")
    op.drop_column("models", "price_output_per_1m")
    op.drop_column("models", "price_cached_per_1m")
    op.drop_column("models", "price_input_per_1m")
