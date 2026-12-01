"""task_006_30 ticket waiting user and client reply

Revision ID: 074fc22dd94f
Revises: e71e06d55a9c
Create Date: 2026-11-17 12:59:53.437493

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '074fc22dd94f'
down_revision: Union[str, Sequence[str], None] = 'e71e06d55a9c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("tickets", sa.Column("waiting_user_id", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_tickets_waiting_user_id", "tickets", "users", ["waiting_user_id"], ["id"], ondelete="SET NULL")
    op.add_column("tickets", sa.Column("client_reply_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("tickets", "client_reply_at")
    op.drop_constraint("fk_tickets_waiting_user_id", "tickets", type_="foreignkey")
    op.drop_column("tickets", "waiting_user_id")
