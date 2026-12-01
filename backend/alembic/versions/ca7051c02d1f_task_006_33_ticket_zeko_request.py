"""task_006_33_ticket_zeko_request

Revision ID: ca7051c02d1f
Revises: 9f2d9a15cb9d
Create Date: 2026-11-18 03:52:56.762653

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'ca7051c02d1f'
down_revision: Union[str, Sequence[str], None] = '9f2d9a15cb9d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """TASK-006.33 : demande du client traitee par Zeko (etat, changement prevu, question, resultat)."""
    op.add_column('tickets', sa.Column('zeko_request', postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column('tickets', 'zeko_request')
