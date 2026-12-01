"""task_060_assist_contact_ticket_recordings

Revision ID: e71e06d55a9c
Revises: aa00a0b1fd1c
Create Date: 2026-11-17 11:48:39.661705

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e71e06d55a9c'
down_revision: Union[str, Sequence[str], None] = 'aa00a0b1fd1c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None



# TASK-060 (2026-11-17) : assistance depuis un contact ou un ticket, et enregistrement video des sessions.
# (L'autogeneration avait aussi ramasse des ecarts sans rapport : retires, seulement ce qui concerne l'assistance.)

def upgrade() -> None:
    op.create_table('assist_recordings',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('session_id', sa.UUID(), nullable=False),
    sa.Column('started_by', sa.String(length=10), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('duration_seconds', sa.Integer(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['assist_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_assist_recordings_session_id'), 'assist_recordings', ['session_id'], unique=False)
    op.add_column('assist_sessions', sa.Column('contact_id', sa.UUID(), nullable=True))
    op.add_column('assist_sessions', sa.Column('ticket_id', sa.UUID(), nullable=True))
    op.add_column('assist_sessions', sa.Column('record_wanted', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('assist_sessions', sa.Column('record_by', sa.String(length=10), nullable=True))
    op.create_index(op.f('ix_assist_sessions_contact_id'), 'assist_sessions', ['contact_id'], unique=False)
    op.create_index(op.f('ix_assist_sessions_ticket_id'), 'assist_sessions', ['ticket_id'], unique=False)
    op.create_foreign_key('assist_sessions_ticket_id_fkey', 'assist_sessions', 'tickets', ['ticket_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('assist_sessions_contact_id_fkey', 'assist_sessions', 'contacts', ['contact_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('assist_sessions_contact_id_fkey', 'assist_sessions', type_='foreignkey')
    op.drop_constraint('assist_sessions_ticket_id_fkey', 'assist_sessions', type_='foreignkey')
    op.drop_index(op.f('ix_assist_sessions_ticket_id'), table_name='assist_sessions')
    op.drop_index(op.f('ix_assist_sessions_contact_id'), table_name='assist_sessions')
    op.drop_column('assist_sessions', 'record_by')
    op.drop_column('assist_sessions', 'record_wanted')
    op.drop_column('assist_sessions', 'ticket_id')
    op.drop_column('assist_sessions', 'contact_id')
    op.drop_index(op.f('ix_assist_recordings_session_id'), table_name='assist_recordings')
    op.drop_table('assist_recordings')
