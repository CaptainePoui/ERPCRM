"""TASK-006.71 : billet d'un autre système de billets lié à un ticket (ScopServ « Billet #12403 »)

Revision ID: 31e4169e1c2d
Revises: 4bd8439f1a61
Create Date: 2026-12-15 21:32:21.161458

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '31e4169e1c2d'
down_revision: Union[str, Sequence[str], None] = '4bd8439f1a61'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ticket_external_refs',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('ticket_id', sa.UUID(), sa.ForeignKey('tickets.id', ondelete='CASCADE'), nullable=False),
        sa.Column('domain', sa.String(255), nullable=False),
        sa.Column('ref', sa.String(50), nullable=False),
        sa.Column('label', sa.String(100), nullable=False),
        sa.Column('address', sa.String(255)),
        sa.Column('message_id', sa.String(500)),
        sa.Column('created_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('domain', 'ref', name='uq_ticket_external_refs_domain_ref'),
    )
    op.create_index('ix_ticket_external_refs_ticket_id', 'ticket_external_refs', ['ticket_id'])


def downgrade() -> None:
    op.drop_index('ix_ticket_external_refs_ticket_id', table_name='ticket_external_refs')
    op.drop_table('ticket_external_refs')
