"""task_060 assist groups and sessions

Revision ID: aa00a0b1fd1c
Revises: f04131b7be7f
Create Date: 2026-11-16 15:28:39.403790

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'aa00a0b1fd1c'
down_revision: Union[str, Sequence[str], None] = 'f04131b7be7f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table("assist_groups",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("company_id", sa.UUID(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("mesh_id", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True)))
    op.create_table("assist_sessions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("company_id", sa.UUID(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("portal_user_id", sa.UUID(), sa.ForeignKey("portal_users.id", ondelete="SET NULL")),
        sa.Column("code", sa.String(6), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("computer_name", sa.String(255)),
        sa.Column("node_id", sa.String(200)),
        sa.Column("code_entered_at", sa.DateTime(timezone=True)),
        sa.Column("consented_at", sa.DateTime(timezone=True)),
        sa.Column("launched_at", sa.DateTime(timezone=True)),
        sa.Column("connected_at", sa.DateTime(timezone=True)),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)))
    op.create_index("ix_assist_sessions_company_id", "assist_sessions", ["company_id"])
    op.create_index("ix_assist_sessions_code", "assist_sessions", ["code"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_assist_sessions_code", table_name="assist_sessions")
    op.drop_index("ix_assist_sessions_company_id", table_name="assist_sessions")
    op.drop_table("assist_sessions")
    op.drop_table("assist_groups")
