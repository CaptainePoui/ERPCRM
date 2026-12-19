"""TASK-006.72 : réponse à un vieux ticket -> nouveau ticket « Suite du Ticket-… » ; état d'avant la réouverture gardé sur le message

Revision ID: 4f4a9aab242f
Revises: 31e4169e1c2d
Create Date: 2026-12-16 12:52:12.603629

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4f4a9aab242f'
down_revision: Union[str, Sequence[str], None] = '31e4169e1c2d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('follows_ticket_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_tickets_follows_ticket_id', 'tickets', 'tickets', ['follows_ticket_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_tickets_follows_ticket_id', 'tickets', ['follows_ticket_id'])
    op.add_column('ticket_messages', sa.Column('reopened_from', sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column('ticket_messages', 'reopened_from')
    op.drop_index('ix_tickets_follows_ticket_id', table_name='tickets')
    op.drop_constraint('fk_tickets_follows_ticket_id', 'tickets', type_='foreignkey')
    op.drop_column('tickets', 'follows_ticket_id')
