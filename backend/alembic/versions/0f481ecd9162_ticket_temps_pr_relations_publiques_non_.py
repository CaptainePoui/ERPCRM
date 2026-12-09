"""ticket : temps PR (relations publiques) non facturable (TASK-006.58)

ticket_time_periods.kind (travail | pr) : le temps PR compte dans le temps du ticket mais jamais dans le facturable ;
tickets.pr_mode : le bouton PR est actif (les nouvelles periodes sont PR).

Revision ID: 0f481ecd9162
Revises: fa6421c3c7e2
Create Date: 2026-12-09 14:37:10.400491

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0f481ecd9162'
down_revision: Union[str, Sequence[str], None] = 'fa6421c3c7e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ticket_time_periods', sa.Column('kind', sa.String(length=10), nullable=False, server_default='travail'))
    op.add_column('tickets', sa.Column('pr_mode', sa.Boolean(), nullable=False, server_default='false'))


def downgrade() -> None:
    op.drop_column('tickets', 'pr_mode')
    op.drop_column('ticket_time_periods', 'kind')
