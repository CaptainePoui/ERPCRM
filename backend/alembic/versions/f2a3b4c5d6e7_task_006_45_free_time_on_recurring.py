"""task_006_45 temps gratuit des tickets sur la facture recurrente

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'f2a3b4c5d6e7'
down_revision: Union[str, Sequence[str], None] = 'e1f2a3b4c5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ticket_support_minutes", sa.Column("recurring_invoice_id", postgresql.UUID(as_uuid=True),
                                                      sa.ForeignKey("invoices.id", ondelete="SET NULL")))


def downgrade() -> None:
    op.drop_column("ticket_support_minutes", "recurring_invoice_id")
