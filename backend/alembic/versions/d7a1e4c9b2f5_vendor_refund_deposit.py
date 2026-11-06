"""TASK-042.16 : un depot qui vient d'un fournisseur (essai PayPal, remboursement) = avoir fournisseur rembourse par ce
depot (Philippe 2026-11-06 : GO pour le « depot venant d'un fournisseur »). bank_transactions.vendor_credit_id relie le depot
a l'avoir ; vendor_credits.refunded = ce qui en est rembourse par des depots (reste a appliquer = total - applique - rembourse).
Ajout seulement (vide / 0 par defaut : rien d'existant ne change).

Revision ID: d7a1e4c9b2f5
Revises: c3e6a9d2f4b7
Create Date: 2026-11-06
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d7a1e4c9b2f5"
down_revision = "c3e6a9d2f4b7"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("vendor_credits", sa.Column("refunded", sa.Numeric(14, 2), nullable=False, server_default="0"))
    op.add_column("bank_transactions", sa.Column("vendor_credit_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("bank_transactions_vendor_credit_id_fkey", "bank_transactions", "vendor_credits",
                          ["vendor_credit_id"], ["id"], ondelete="SET NULL")


def downgrade():
    op.drop_constraint("bank_transactions_vendor_credit_id_fkey", "bank_transactions", type_="foreignkey")
    op.drop_column("bank_transactions", "vendor_credit_id")
    op.drop_column("vendor_credits", "refunded")
