"""TASK-044.10 : compte de carte de credit (Philippe 2026-11-11 : « oui go, construis le compte Mastercard »).
Un achat paye par la carte = paiement fournisseur / depense dont le compte est la carte (bank_accounts.account_type
'credit_card'). Un retrait BNC qui rembourse la carte (bank_transactions.card_account_id) est reparti sur ces achats,
plus vieux d'abord (card_repayment_allocations) ; ce qui n'est pas reparti = « a rembourser ».
Ajouts seulement (vides par defaut) ; la conversion des 48 remboursements est faite par un script a part.

Revision ID: 72cb4661fbba
Revises: fcc1adc94b99
Create Date: 2026-11-11
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "72cb4661fbba"
down_revision = "fcc1adc94b99"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("bank_accounts", sa.Column("repayment_payee", sa.String(100), nullable=True))
    op.add_column("bank_transactions", sa.Column("card_account_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("bank_transactions_card_account_id_fkey", "bank_transactions", "bank_accounts",
                          ["card_account_id"], ["id"], ondelete="SET NULL")
    op.add_column("vendors", sa.Column("default_card_account_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("vendors_default_card_account_id_fkey", "vendors", "bank_accounts",
                          ["default_card_account_id"], ["id"], ondelete="SET NULL")
    op.create_table(
        "card_repayment_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("bank_transaction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("bank_transactions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("card_account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("bank_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("vendor_payment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("vendor_payments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("expense_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("expenses.id", ondelete="CASCADE"), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("(vendor_payment_id IS NULL) <> (expense_id IS NULL)", name="ck_card_alloc_one_charge"),
    )
    op.create_index("ix_card_alloc_tx", "card_repayment_allocations", ["bank_transaction_id"])
    op.create_index("ix_card_alloc_vp", "card_repayment_allocations", ["vendor_payment_id"])
    op.create_index("ix_card_alloc_exp", "card_repayment_allocations", ["expense_id"])


def downgrade():
    op.drop_table("card_repayment_allocations")
    op.drop_constraint("vendors_default_card_account_id_fkey", "vendors", type_="foreignkey")
    op.drop_column("vendors", "default_card_account_id")
    op.drop_constraint("bank_transactions_card_account_id_fkey", "bank_transactions", type_="foreignkey")
    op.drop_column("bank_transactions", "card_account_id")
    op.drop_column("bank_accounts", "repayment_payee")
