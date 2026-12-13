"""mobile sip accounts (TASK-064 point 2)

Revision ID: 1b95b7c0d539
Revises: 15a7f5537e08
Create Date: 2026-12-10 13:14:23.412018

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '1b95b7c0d539'
down_revision: Union[str, Sequence[str], None] = '15a7f5537e08'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Additive : poste SIP de l'app mobile (mot de passe chiffré)."""
    op.create_table(
        "mobile_sip_accounts",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("extension", sa.String(20), nullable=False),
        sa.Column("password_enc", sa.Text, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("mobile_sip_accounts")
