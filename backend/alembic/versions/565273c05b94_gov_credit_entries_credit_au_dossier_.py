"""gov_credit_entries credit au dossier TASK-043.8

Revision ID: 565273c05b94
Revises: 0f13a3ced81f
Create Date: 2026-11-13 12:51:18.722355

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '565273c05b94'
down_revision: Union[str, Sequence[str], None] = '0f13a3ced81f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Credit au dossier chez le gouvernement (TASK-043.8)."""
    op.create_table(
        "gov_credit_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("part", sa.String(5), nullable=True),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("bank_transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("bank_transactions.id", ondelete="CASCADE"), nullable=True),
        sa.Column("tax_payment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tax_payments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_gov_credit_entries_bank_transaction_id", "gov_credit_entries", ["bank_transaction_id"])
    op.create_index("ix_gov_credit_entries_tax_payment_id", "gov_credit_entries", ["tax_payment_id"])


def downgrade() -> None:
    op.drop_index("ix_gov_credit_entries_tax_payment_id", table_name="gov_credit_entries")
    op.drop_index("ix_gov_credit_entries_bank_transaction_id", table_name="gov_credit_entries")
    op.drop_table("gov_credit_entries")
