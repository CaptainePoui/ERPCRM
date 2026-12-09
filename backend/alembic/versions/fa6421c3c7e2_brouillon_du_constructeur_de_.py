"""brouillon du constructeur de configuration telephonique (TASK-063 etape 3)

Une ligne par compagnie : la liste des changements proposes (pas une copie de la configuration, qui vit dans SIPV).
Migration reduite a cette seule table : l'autogeneration ramassait aussi des ecarts sans rapport (index, colonnes,
table _account_numbers_45a500) qui ne doivent pas etre touches ici.

Revision ID: fa6421c3c7e2
Revises: 99959f4518ee
Create Date: 2026-12-06 21:43:18.622548

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'fa6421c3c7e2'
down_revision: Union[str, Sequence[str], None] = '99959f4518ee'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('telephony_drafts',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('company_id', sa.UUID(), nullable=False),
    sa.Column('edits', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('updated_by_type', sa.String(length=10), nullable=True),
    sa.Column('updated_by_label', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('company_id')
    )


def downgrade() -> None:
    op.drop_table('telephony_drafts')
