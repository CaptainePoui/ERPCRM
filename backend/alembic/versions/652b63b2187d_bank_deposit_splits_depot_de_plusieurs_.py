"""bank_deposit_splits depot de plusieurs clients TASK-042.22

Revision ID: 652b63b2187d
Revises: 565273c05b94
Create Date: 2026-11-13 16:37:39.119720

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '652b63b2187d'
down_revision: Union[str, Sequence[str], None] = '565273c05b94'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Depot reparti entre plusieurs clients (TASK-042.22)."""
    op.create_table(
        "bank_deposit_splits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("bank_transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("bank_transactions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_payment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("client_payments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("proof", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_bank_deposit_splits_bank_transaction_id", "bank_deposit_splits", ["bank_transaction_id"])
    op.create_index("ix_bank_deposit_splits_client_payment_id", "bank_deposit_splits", ["client_payment_id"])


def downgrade() -> None:
    op.drop_index("ix_bank_deposit_splits_client_payment_id", table_name="bank_deposit_splits")
    op.drop_index("ix_bank_deposit_splits_bank_transaction_id", table_name="bank_deposit_splits")
    op.drop_table("bank_deposit_splits")
