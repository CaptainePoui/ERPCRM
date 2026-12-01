"""task_012_2 voip calls

Revision ID: 844faaba7cd8
Revises: 437635a8d571
Create Date: 2026-11-19 13:15:09.246731

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '844faaba7cd8'
down_revision: Union[str, Sequence[str], None] = '437635a8d571'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('voip_ringing',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('server_id', sa.String(length=36), nullable=False),
    sa.Column('extension', sa.String(length=20), nullable=False),
    sa.Column('channel', sa.String(length=120), nullable=False),
    sa.Column('caller_num', sa.String(length=40), nullable=True),
    sa.Column('caller_name', sa.String(length=120), nullable=True),
    sa.Column('contact_id', sa.UUID(), nullable=True),
    sa.Column('company_id', sa.UUID(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'channel', name='uq_voip_ringing_user_channel')
    )
    op.create_index(op.f('ix_voip_ringing_user_id'), 'voip_ringing', ['user_id'], unique=False)
    op.add_column("users", sa.Column("voip_extension", sa.String(length=20), nullable=True))
    op.add_column("users", sa.Column("voip_server_id", sa.String(length=36), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "voip_server_id")
    op.drop_column("users", "voip_extension")
    op.drop_index(op.f("ix_voip_ringing_user_id"), table_name="voip_ringing")
    op.drop_table("voip_ringing")
