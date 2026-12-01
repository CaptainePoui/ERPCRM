"""task_006_25 ticket message client text

Revision ID: ad53f0d47f79
Revises: 074fc22dd94f
Create Date: 2026-11-17 14:05:40.920238

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ad53f0d47f79'
down_revision: Union[str, Sequence[str], None] = '074fc22dd94f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("ticket_messages", sa.Column("client_text", sa.Text(), nullable=True))
    op.add_column("ticket_messages", sa.Column("client_text_ai", sa.Text(), nullable=True))
    op.add_column("ticket_messages", sa.Column("client_text_state", sa.String(length=10), nullable=True))
    op.create_index("ix_ticket_messages_client_text_state", "ticket_messages", ["client_text_state"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_ticket_messages_client_text_state", table_name="ticket_messages")
    op.drop_column("ticket_messages", "client_text_state")
    op.drop_column("ticket_messages", "client_text_ai")
    op.drop_column("ticket_messages", "client_text")
