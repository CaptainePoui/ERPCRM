"""task_006_48 temps offert deja montre sur une facture du ticket

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b4c5d6e7f8a9'
down_revision: Union[str, Sequence[str], None] = 'a3b4c5d6e7f8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Valeur de départ : pour un ticket déjà facturé, son temps offert actuel compte comme déjà montré (avant cette
    tâche, le cadeau était retiré de la facture sans ligne) -- un ticket rouvert ne le remontre donc pas."""
    op.add_column("tickets", sa.Column("invoiced_offered_seconds", sa.Integer(), server_default="0", nullable=False))
    op.execute("""UPDATE tickets t SET invoiced_offered_seconds = o.s
                  FROM (SELECT ticket_id, SUM(delta_seconds) s FROM ticket_time_adjustments WHERE kind = 'offert' GROUP BY ticket_id) o
                  WHERE o.ticket_id = t.id AND COALESCE(t.invoiced_seconds, 0) > 0""")


def downgrade() -> None:
    op.drop_column("tickets", "invoiced_offered_seconds")
