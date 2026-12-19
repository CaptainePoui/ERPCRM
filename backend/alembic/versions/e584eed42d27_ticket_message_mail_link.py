"""TASK-006.77 : réponse du client reçue par courriel -> le courriel gardé (ses pièces jointes, lues là, jamais copiées)

Revision ID: e584eed42d27
Revises: 5249a4bab4c2
Create Date: 2026-12-16 13:55:35.827297

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e584eed42d27'
down_revision: Union[str, Sequence[str], None] = '5249a4bab4c2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ticket_messages', sa.Column('mail_message_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_ticket_messages_mail_message_id', 'ticket_messages', 'mail_messages', ['mail_message_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('fk_ticket_messages_mail_message_id', 'ticket_messages', type_='foreignkey')
    op.drop_column('ticket_messages', 'mail_message_id')
