"""voip call log (TASK-012.5)

Revision ID: b6570e194346
Revises: fbd9215c739e
Create Date: 2026-12-10 12:33:17.548189

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b6570e194346'
down_revision: Union[str, Sequence[str], None] = 'fbd9215c739e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Additive : historique des appels reçus par poste (TASK-012.5)."""
    op.create_table(
        "voip_call_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("extension", sa.String(20), nullable=False),
        sa.Column("caller_num", sa.String(40)),
        sa.Column("caller_name", sa.String(120)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_voip_call_log_user_id", "voip_call_log", ["user_id"])
    op.create_index("ix_voip_call_log_started_at", "voip_call_log", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_voip_call_log_started_at", table_name="voip_call_log")
    op.drop_index("ix_voip_call_log_user_id", table_name="voip_call_log")
    op.drop_table("voip_call_log")
