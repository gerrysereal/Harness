"""Retain bounded QA run history, including the previously stored latest reports.

Revision ID: 0016_qa_runner_history
Revises: 0015_qa_runner_latest
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0016_qa_runner_history"
down_revision: str | None = "0015_qa_runner_latest"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    history = op.create_table(
        "qa_runner_history",
        sa.Column("project_id", sa.String(48), primary_key=True),
        sa.Column("finished_at", sa.String(32), primary_key=True),
        sa.Column("received_at", sa.String(32), nullable=False),
        sa.Column("report_json", sa.Text(), nullable=False),
    )
    latest = sa.table(
        "qa_runner_latest",
        sa.column("project_id"),
        sa.column("finished_at"),
        sa.column("received_at"),
        sa.column("report_json"),
    )
    op.execute(
        history.insert().from_select(
            ["project_id", "finished_at", "received_at", "report_json"],
            sa.select(
                latest.c.project_id,
                latest.c.finished_at,
                latest.c.received_at,
                latest.c.report_json,
            ),
        )
    )


def downgrade() -> None:
    op.drop_table("qa_runner_history")
