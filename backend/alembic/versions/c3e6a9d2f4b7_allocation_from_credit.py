"""TASK-042.17 : une repartition faite par le credit du client (core/client_credit.pay_invoice) est marquee, pour que
le vrai depot du client, a son arrivee, la retire et rende le credit disponible (Philippe 2026-11-05 : « si un credit
paye une facture et que la compagnie paye la facture, le credit se desattribue et revient disponible pour une autre
facture » ; « je ne veux pas que ca en cree un autre »). Ajout seulement (faux par defaut : rien d'existant ne change).

Revision ID: c3e6a9d2f4b7
Revises: b2d5f8a1c3e6
Create Date: 2026-11-05
"""
from alembic import op
import sqlalchemy as sa

revision = "c3e6a9d2f4b7"
down_revision = "b2d5f8a1c3e6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("payment_allocations", sa.Column("from_credit", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("payment_allocations", "from_credit")
