"""task_006_46 minutes incluses partagees entre maison mere et succursales

Revision ID: a3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a3b4c5d6e7f8'
down_revision: Union[str, Sequence[str], None] = 'f2a3b4c5d6e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Cochée par défaut (Philippe 2026-12-01 : « de base on va le mettre coché »)."""
    op.add_column("companies", sa.Column("support_minutes_shared", sa.Boolean(), server_default="true", nullable=False))


def downgrade() -> None:
    op.drop_column("companies", "support_minutes_shared")
