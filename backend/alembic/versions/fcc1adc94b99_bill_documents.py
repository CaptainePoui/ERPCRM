"""TASK-044.7 : documents des factures fournisseurs (Philippe 2026-11-11 : « oui go, fais la section Documents »).
Nouvelle table seulement : rien d'existant ne change.

Revision ID: fcc1adc94b99
Revises: d7a1e4c9b2f5
Create Date: 2026-11-11
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "fcc1adc94b99"
down_revision = "d7a1e4c9b2f5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bill_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("bills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("mime", sa.String(100), nullable=True),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("source", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("uploaded_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_bill_documents_bill_id", "bill_documents", ["bill_id"])


def downgrade():
    op.drop_index("ix_bill_documents_bill_id", table_name="bill_documents")
    op.drop_table("bill_documents")
