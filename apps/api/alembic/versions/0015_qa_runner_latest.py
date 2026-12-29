"""Store bounded latest QA runner evidence per authorized project.

Revision ID: 0015_qa_runner_latest
Revises: 0014_api_diagnostics
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0015_qa_runner_latest"
down_revision: str | None = "0014_api_diagnostics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "qa_runner_latest",
        sa.Column("project_id", sa.String(48), primary_key=True),
        sa.Column("finished_at", sa.String(32), nullable=False),
        sa.Column("received_at", sa.String(32), nullable=False),
        sa.Column("report_json", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("qa_runner_latest")
