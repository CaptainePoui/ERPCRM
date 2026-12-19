"""TASK-006.62 : articles ajoutés à un ticket (mis sur la facture à la fermeture)

Revision ID: 4bd8439f1a61
Revises: b00d3020388d
Create Date: 2026-12-15

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '4bd8439f1a61'
down_revision: Union[str, Sequence[str], None] = 'b00d3020388d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ticket_lines',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('ticket_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tickets.id', ondelete='CASCADE'), nullable=False),
        sa.Column('catalogue_item_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('catalogue_items.id', ondelete='SET NULL'), nullable=True),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('qty', sa.Numeric(12, 4), nullable=True),
        sa.Column('unit_price', sa.Numeric(14, 2), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=True),
        sa.Column('invoice_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('invoices.id', ondelete='SET NULL'), nullable=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_ticket_lines_ticket_id', 'ticket_lines', ['ticket_id'])


def downgrade() -> None:
    op.drop_index('ix_ticket_lines_ticket_id', 'ticket_lines')
    op.drop_table('ticket_lines')
