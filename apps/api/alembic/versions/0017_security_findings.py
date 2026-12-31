"""Private, bounded security finding metadata collections.

Revision ID: 0017_security_findings
Revises: 0016_qa_runner_history
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017_security_findings"
down_revision: str | None = "0016_qa_runner_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "security_finding_collections",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.Column("findings_json", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("security_finding_collections")
