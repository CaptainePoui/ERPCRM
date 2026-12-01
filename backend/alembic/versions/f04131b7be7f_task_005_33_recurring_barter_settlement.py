"""task_005_33 recurring barter_settlement

Revision ID: f04131b7be7f
Revises: fe6e11cae6c2
Create Date: 2026-11-16 13:32:23.683372

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f04131b7be7f'
down_revision: Union[str, Sequence[str], None] = 'fe6e11cae6c2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("company_recurring_billings", sa.Column("barter_settlement", sa.Boolean(), nullable=False, server_default="false"))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("company_recurring_billings", "barter_settlement")
