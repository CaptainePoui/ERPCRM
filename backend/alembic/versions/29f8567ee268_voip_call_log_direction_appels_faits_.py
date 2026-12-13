"""voip_call_log direction appels faits par l'app TASK-064

Revision ID: 29f8567ee268
Revises: 0cbecd08ac28
Create Date: 2026-12-12 13:44:29.224362

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '29f8567ee268'
down_revision: Union[str, Sequence[str], None] = '0cbecd08ac28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('voip_call_log', sa.Column('direction', sa.String(length=3), nullable=False, server_default='in'))


def downgrade() -> None:
    op.drop_column('voip_call_log', 'direction')
