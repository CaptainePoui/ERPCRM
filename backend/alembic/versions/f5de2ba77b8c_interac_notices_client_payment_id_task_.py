"""interac_notices.client_payment_id (TASK-042.26)

Revision ID: f5de2ba77b8c
Revises: b4c5d6e7f8a9
Create Date: 2026-12-02 11:04:25.138872

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f5de2ba77b8c'
down_revision: Union[str, Sequence[str], None] = 'b4c5d6e7f8a9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Paiement en attente cree des la lecture de l'avis Interac (TASK-042.26)."""
    op.add_column("interac_notices", sa.Column("client_payment_id", sa.UUID(), nullable=True))
    op.create_foreign_key("interac_notices_client_payment_id_fkey", "interac_notices", "client_payments",
                          ["client_payment_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("interac_notices_client_payment_id_fkey", "interac_notices", type_="foreignkey")
    op.drop_column("interac_notices", "client_payment_id")
