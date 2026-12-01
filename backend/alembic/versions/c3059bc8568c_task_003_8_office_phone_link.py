"""task_003_8 office phone link

Revision ID: c3059bc8568c
Revises: 844faaba7cd8
Create Date: 2026-11-19 16:04:46.293402

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3059bc8568c'
down_revision: Union[str, Sequence[str], None] = '844faaba7cd8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("contact_companies", sa.Column("office_phone_channel_id", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_contact_companies_office_phone_channel", "contact_companies", "communication_channels",
                          ["office_phone_channel_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_contact_companies_office_phone_channel", "contact_companies", type_="foreignkey")
    op.drop_column("contact_companies", "office_phone_channel_id")
