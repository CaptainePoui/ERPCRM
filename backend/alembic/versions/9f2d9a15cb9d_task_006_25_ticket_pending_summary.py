"""task_006_25 ticket pending summary

Revision ID: 9f2d9a15cb9d
Revises: ad53f0d47f79
Create Date: 2026-11-17 14:19:48.416322

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9f2d9a15cb9d'
down_revision: Union[str, Sequence[str], None] = 'ad53f0d47f79'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("tickets", sa.Column("pending_summary_kind", sa.String(length=10), nullable=True))
    op.add_column("tickets", sa.Column("pending_summary_user_id", sa.UUID(), nullable=True))
    op.add_column("tickets", sa.Column("pending_summary_error", sa.Text(), nullable=True))
    op.create_foreign_key("fk_tickets_pending_summary_user_id", "tickets", "users", ["pending_summary_user_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_tickets_pending_summary_kind", "tickets", ["pending_summary_kind"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_tickets_pending_summary_kind", table_name="tickets")
    op.drop_constraint("fk_tickets_pending_summary_user_id", "tickets", type_="foreignkey")
    op.drop_column("tickets", "pending_summary_error")
    op.drop_column("tickets", "pending_summary_user_id")
    op.drop_column("tickets", "pending_summary_kind")
