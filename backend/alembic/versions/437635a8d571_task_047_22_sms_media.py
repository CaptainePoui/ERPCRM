"""task_047_22 sms media

Revision ID: 437635a8d571
Revises: 0367f421d10d
Create Date: 2026-11-19 11:56:46.666357

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '437635a8d571'
down_revision: Union[str, Sequence[str], None] = '0367f421d10d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from sqlalchemy.dialects.postgresql import JSONB
    op.add_column("sms_messages", sa.Column("media", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("sms_messages", "media")
