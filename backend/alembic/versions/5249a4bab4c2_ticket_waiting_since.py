"""TASK-006.74 : heure du « En attente d'une réponse » (cloche après N jours sans réponse du client)

Revision ID: 5249a4bab4c2
Revises: 4f4a9aab242f
Create Date: 2026-12-16 13:07:06.742932

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5249a4bab4c2'
down_revision: Union[str, Sequence[str], None] = '4f4a9aab242f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('waiting_since', sa.DateTime(timezone=True), nullable=True))
    # tickets déjà en attente : la dernière modification du ticket (meilleure trace disponible)
    op.execute("UPDATE tickets SET waiting_since = updated_at WHERE status = 'en_attente_client'")


def downgrade() -> None:
    op.drop_column('tickets', 'waiting_since')
