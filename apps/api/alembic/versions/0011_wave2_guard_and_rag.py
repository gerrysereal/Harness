"""Add Wave 2 tables: guard_incidents and knowledge base (kb_collections, kb_documents, kb_chunks).

Revision ID: 0011_wave2_guard_rag
Revises: 0010_wave1_router_cost
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011_wave2_guard_rag"
down_revision: str | None = "0010_wave1_router_cost"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "guard_incidents",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(length=24), nullable=False, server_default="web"),
        sa.Column("direction", sa.String(length=24), nullable=False, server_default="input"),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("categories", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("rules", sa.String(length=400), nullable=False, server_default=""),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="medium"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_guard_incidents_user_id", "guard_incidents", ["user_id"])
    op.create_index("ix_guard_incidents_created_at", "guard_incidents", ["created_at"])

    op.create_table(
        "kb_collections",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "owner_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=400), nullable=False, server_default=""),
        sa.Column("is_global", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_collections_owner_user_id", "kb_collections", ["owner_user_id"])

    op.create_table(
        "kb_documents",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "collection_id",
            sa.Uuid(),
            sa.ForeignKey("kb_collections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "owner_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="note"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kb_documents_collection_id", "kb_documents", ["collection_id"])
    op.create_index("ix_kb_documents_owner_user_id", "kb_documents", ["owner_user_id"])

    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "collection_id",
            sa.Uuid(),
            sa.ForeignKey("kb_collections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("kb_documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_kb_chunks_collection_id", "kb_chunks", ["collection_id"])
    op.create_index("ix_kb_chunks_document_id", "kb_chunks", ["document_id"])


def downgrade() -> None:
    op.drop_index("ix_kb_chunks_document_id", table_name="kb_chunks")
    op.drop_index("ix_kb_chunks_collection_id", table_name="kb_chunks")
    op.drop_table("kb_chunks")
    op.drop_index("ix_kb_documents_owner_user_id", table_name="kb_documents")
    op.drop_index("ix_kb_documents_collection_id", table_name="kb_documents")
    op.drop_table("kb_documents")
    op.drop_index("ix_kb_collections_owner_user_id", table_name="kb_collections")
    op.drop_table("kb_collections")
    op.drop_index("ix_guard_incidents_created_at", table_name="guard_incidents")
    op.drop_index("ix_guard_incidents_user_id", table_name="guard_incidents")
    op.drop_table("guard_incidents")
