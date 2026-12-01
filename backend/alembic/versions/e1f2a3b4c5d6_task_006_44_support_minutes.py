"""task_006_44 minutes de support incluses

Revision ID: e1f2a3b4c5d6
Revises: d64f255923ce
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'e1f2a3b4c5d6'
down_revision: Union[str, Sequence[str], None] = 'd64f255923ce'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """TASK-006.44 : case « donne des minutes de support » au catalogue + minutes prises par les tickets.
    Valeur de départ de la case (règle de Philippe, 2026-12-01) : services du catalogue à 13,95 $ et plus ;
    il la décoche ensuite article par article."""
    op.add_column("catalogue_items", sa.Column("gives_support_minutes", sa.Boolean(), server_default="false", nullable=False))
    op.execute("UPDATE catalogue_items SET gives_support_minutes = true WHERE type = 'service' AND price >= 13.95")
    op.create_table(
        "ticket_support_minutes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("cycle_start", sa.Date(), nullable=False),
        sa.Column("cycle_end", sa.Date(), nullable=False),
        sa.Column("seconds", sa.Integer(), nullable=False),
        sa.Column("allowance_minutes", sa.Integer(), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("invoices.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_ticket_support_minutes_ticket_id", "ticket_support_minutes", ["ticket_id"])
    op.create_index("ix_ticket_support_minutes_company_id", "ticket_support_minutes", ["company_id"])


def downgrade() -> None:
    op.drop_index("ix_ticket_support_minutes_company_id", table_name="ticket_support_minutes")
    op.drop_index("ix_ticket_support_minutes_ticket_id", table_name="ticket_support_minutes")
    op.drop_table("ticket_support_minutes")
    op.drop_column("catalogue_items", "gives_support_minutes")
