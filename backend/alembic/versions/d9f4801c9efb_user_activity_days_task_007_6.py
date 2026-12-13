"""user activity days (TASK-007.6)

Revision ID: d9f4801c9efb
Revises: 1b95b7c0d539
Create Date: 2026-12-10 13:53:01.236565

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd9f4801c9efb'
down_revision: Union[str, Sequence[str], None] = '1b95b7c0d539'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Additive : utilisation par jour (ERPCRM à l'écran, app du cellulaire) pour le tableau de bord de l'employé."""
    op.create_table(
        "user_activity_days",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("channel", sa.String(8), primary_key=True),
        sa.Column("hits", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_activity_days")
