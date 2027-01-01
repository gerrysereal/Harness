"""Owner-scoped metadata intake registry.

Revision ID: 0018_security_projects
Revises: 0017_security_findings
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0018_security_projects"
down_revision: str | None = "0017_security_findings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "security_projects",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("slot", sa.Integer(), nullable=False),
        sa.Column("project", sa.String(80), nullable=False),
        sa.Column("source_instance", sa.String(80), nullable=False),
        sa.Column("provenance", sa.String(24), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.UniqueConstraint("user_id", "slot", name="uq_security_projects_owner_slot"),
        sa.UniqueConstraint("user_id", "project", "source_instance",
                            name="uq_security_projects_scope"),
        sa.CheckConstraint("slot >= 1 AND slot <= 20", name="ck_security_projects_slot"),
        sa.CheckConstraint("provenance IN ('synthetic', 'operator-reviewed')",
                           name="ck_security_projects_provenance"),
    )


def downgrade() -> None:
    op.drop_table("security_projects")
