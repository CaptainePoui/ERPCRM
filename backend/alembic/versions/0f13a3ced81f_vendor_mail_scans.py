"""TASK-044.9 : factures fournisseurs lues dans les courriels (Philippe 2026-11-11 : « oui go, essaie avec ScopServ puis
laisse rouler la nuit » ; « qu'il note les courriels qu'il a déjà scannés »).
Nouvelle table + 2 colonnes optionnelles sur receipt_documents : rien d'existant ne change.

Revision ID: 0f13a3ced81f
Revises: 72cb4661fbba
Create Date: 2026-11-12
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0f13a3ced81f"
down_revision = "72cb4661fbba"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "vendor_mail_scans",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("mail_message_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("mail_messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("result", sa.String(20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_vendor_mail_scans_mail_message_id", "vendor_mail_scans", ["mail_message_id"], unique=True)
    op.add_column("receipt_documents", sa.Column("mail_message_id", postgresql.UUID(as_uuid=True),
                                                 sa.ForeignKey("mail_messages.id", ondelete="SET NULL"), nullable=True))
    op.add_column("receipt_documents", sa.Column("bill_id", postgresql.UUID(as_uuid=True),
                                                 sa.ForeignKey("bills.id", ondelete="SET NULL"), nullable=True))


def downgrade():
    op.drop_column("receipt_documents", "bill_id")
    op.drop_column("receipt_documents", "mail_message_id")
    op.drop_index("ix_vendor_mail_scans_mail_message_id", table_name="vendor_mail_scans")
    op.drop_table("vendor_mail_scans")
