"""devis reponse client, codes de connexion portail, IP bannies (TASK-005.40, 017.2)

Revision ID: c92b438bb4dd
Revises: f5de2ba77b8c
Create Date: 2026-12-04 12:40:59.451689

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c92b438bb4dd'
down_revision: Union[str, Sequence[str], None] = 'f5de2ba77b8c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """TASK-005.38 : descriptions de lignes sans limite (nom + description modifiee) ;
    TASK-005.40 : reponse du client au devis (accepte / refuse depuis le courriel ou le portail) ;
    TASK-017.2 : connexion au portail par code (texto ou courriel), alerte « ce n'est pas vous », IP bannies."""
    op.alter_column("devis_lines", "description", type_=sa.Text(), existing_type=sa.String(500), existing_nullable=False)
    op.alter_column("invoice_lines", "description", type_=sa.Text(), existing_type=sa.String(500), existing_nullable=False)

    op.add_column("devis", sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("devis", sa.Column("response_by", sa.String(255), nullable=True))      # courriel / nom de qui a répondu
    op.add_column("devis", sa.Column("response_ip", sa.String(64), nullable=True))
    op.add_column("devis", sa.Column("refusal_reason", sa.Text(), nullable=True))
    op.add_column("devis", sa.Column("bell_seen_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "portal_login_codes",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("portal_user_id", sa.UUID(), sa.ForeignKey("portal_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code_hash", sa.String(255), nullable=False),
        sa.Column("channel", sa.String(10), nullable=False),            # email | sms
        sa.Column("sent_to", sa.String(255), nullable=False),
        sa.Column("cancel_token", sa.String(64), nullable=False, unique=True),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),   # « ce n'est pas moi » -> alerte
        sa.Column("geo", sa.String(255), nullable=True),
        sa.Column("bell_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_portal_login_codes_user", "portal_login_codes", ["portal_user_id", "created_at"])

    op.create_table(
        "blocked_ips",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("ip", sa.String(64), nullable=False, unique=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("cloudflare_rule_id", sa.String(64), nullable=True),
        sa.Column("cloudflare_error", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("blocked_ips")
    op.drop_index("ix_portal_login_codes_user", table_name="portal_login_codes")
    op.drop_table("portal_login_codes")
    for c in ("bell_seen_at", "refusal_reason", "response_ip", "response_by", "responded_at"):
        op.drop_column("devis", c)
    # une description plus longue que 500 caracteres serait coupee au retour en arriere
    op.execute("UPDATE invoice_lines SET description = left(description, 500) WHERE length(description) > 500")
    op.execute("UPDATE devis_lines SET description = left(description, 500) WHERE length(description) > 500")
    op.alter_column("invoice_lines", "description", type_=sa.String(500), existing_type=sa.Text(), existing_nullable=False)
    op.alter_column("devis_lines", "description", type_=sa.String(500), existing_type=sa.Text(), existing_nullable=False)
