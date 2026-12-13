"""bank_accounts user_id compte de remboursement de l'employe

Revision ID: 6d7ffdaf8035
Revises: 29f8567ee268
Create Date: 2026-12-12 13:59:30.277133

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '6d7ffdaf8035'
down_revision: Union[str, Sequence[str], None] = '29f8567ee268'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('bank_accounts', sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key('fk_bank_accounts_user_id', 'bank_accounts', 'users', ['user_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('fk_bank_accounts_user_id', 'bank_accounts', type_='foreignkey')
    op.drop_column('bank_accounts', 'user_id')
