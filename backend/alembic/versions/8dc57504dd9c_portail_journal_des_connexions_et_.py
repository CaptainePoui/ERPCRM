"""portail : journal des connexions et consultations, a un mot de passe (TASK-017.3)

Revision ID: 8dc57504dd9c
Revises: c92b438bb4dd
Create Date: 2026-12-04 13:14:44.644766

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8dc57504dd9c'
down_revision: Union[str, Sequence[str], None] = 'c92b438bb4dd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """TASK-017.3 : l'accès a-t-il un vrai mot de passe (sinon connexion par code seulement) ; journal du portail
    (connexions et ce que le client regarde) pour voir ce qui est utile."""
    op.add_column("portal_users", sa.Column("has_password", sa.Boolean(), nullable=False, server_default="false"))
    # accès existants : créés avant la connexion par code, donc avec un mot de passe tapé par un employé
    op.execute("UPDATE portal_users SET has_password = true WHERE created_at < now() - interval '1 hour' "
               "AND id NOT IN (SELECT DISTINCT portal_user_id FROM portal_login_codes)")
    op.create_table(
        "portal_events",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("portal_user_id", sa.UUID(), sa.ForeignKey("portal_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),             # login | view
        sa.Column("method", sa.String(20), nullable=True),            # login : code_email | code_sms | password
        sa.Column("what", sa.String(40), nullable=True),              # view : onglet ou genre de document
        sa.Column("object_id", sa.String(64), nullable=True),
        sa.Column("label", sa.String(255), nullable=True),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("geo", sa.String(255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_portal_events_user", "portal_events", ["portal_user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_portal_events_user", table_name="portal_events")
    op.drop_table("portal_events")
    op.drop_column("portal_users", "has_password")
