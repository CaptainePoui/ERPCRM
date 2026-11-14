"""client_refunds remboursement a un client TASK-042.23

Revision ID: fe6e11cae6c2
Revises: 652b63b2187d
Create Date: 2026-11-14 13:14:28.009776

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'fe6e11cae6c2'
down_revision: Union[str, Sequence[str], None] = '652b63b2187d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Remboursement a un client par un retrait (TASK-042.23)."""
    op.create_table(
        "client_refunds",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("bank_transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("bank_transactions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_payment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("client_payments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("credit_invoice_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    for c in ("bank_transaction_id", "client_payment_id", "credit_invoice_id"):
        op.create_index(f"ix_client_refunds_{c}", "client_refunds", [c])


def downgrade() -> None:
    for c in ("bank_transaction_id", "client_payment_id", "credit_invoice_id"):
        op.drop_index(f"ix_client_refunds_{c}", table_name="client_refunds")
    op.drop_table("client_refunds")
