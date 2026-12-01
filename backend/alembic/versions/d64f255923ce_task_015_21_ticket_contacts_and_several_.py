"""task_015_21 ticket contacts and several rdv

Revision ID: d64f255923ce
Revises: c3059bc8568c
Create Date: 2026-11-20 14:49:40.107641

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd64f255923ce'
down_revision: Union[str, Sequence[str], None] = 'c3059bc8568c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """TASK-015.21 : plusieurs contacts et plusieurs RDV par ticket.
    Le RDV unique de chaque ticket (tickets.google_calendar_event_id) devient une ligne de `appointments` reliee au ticket :
    celle de la prise en ligne si elle existe deja, sinon une nouvelle dont l'id est CELUI DU TICKET (l'invitation
    envoyee au client portait cet id comme UID : « Rendez-vous déplacé » met donc encore a jour la meme invitation).
    Heure de fin inconnue ici : 60 min (30 pour un appel), relue ensuite de Google (core/ticket_appointments.py)."""
    op.create_table(
        "ticket_contacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("ticket_id", "contact_id", name="uq_ticket_contact"),
    )
    op.create_index("ix_ticket_contacts_ticket_id", "ticket_contacts", ["ticket_id"])
    op.create_index("ix_ticket_contacts_contact_id", "ticket_contacts", ["contact_id"])
    op.add_column("ticket_messages", sa.Column("contact_id", postgresql.UUID(as_uuid=True),
                                               sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True))
    op.add_column("appointments", sa.Column("google_calendar_id", sa.String(255), nullable=True))
    op.add_column("appointments", sa.Column("ticket_id", postgresql.UUID(as_uuid=True),
                                            sa.ForeignKey("tickets.id", ondelete="SET NULL"), nullable=True))
    op.add_column("appointments", sa.Column("title", sa.String(255), nullable=True))
    op.create_index("ix_appointments_ticket_id", "appointments", ["ticket_id"])

    # 1. RDV pris en ligne : la ligne existe deja
    op.execute("""
        update appointments a set ticket_id = t.id, google_calendar_id = coalesce(t.google_calendar_id, 'primary'), title = t.title
        from tickets t
        where t.google_calendar_event_id is not null and a.google_event_id = t.google_calendar_event_id and a.ticket_id is null
    """)
    # 2. les autres (agenda, Zeko, RDV relie) : une ligne par ticket
    op.execute("""
        insert into appointments (id, type, status, start_at, duration_minutes, description, contact_id, company_id,
                                  google_event_id, google_calendar_id, ticket_id, title, created_at)
        select t.id, case when t.title ilike 'appel%' then 'appel' else 'rdv' end, 'confirme',
               coalesce(t.rdv_start, t.created_at), case when t.title ilike 'appel%' then 30 else 60 end, t.description,
               t.contact_id, t.company_id, t.google_calendar_event_id, coalesce(t.google_calendar_id, 'primary'), t.id, t.title,
               t.created_at
        from tickets t
        where t.google_calendar_event_id is not null
          and not exists (select 1 from appointments a where a.ticket_id = t.id)
    """)


def downgrade() -> None:
    op.execute("delete from appointments where id = ticket_id")      # les lignes creees par la migration
    op.drop_index("ix_appointments_ticket_id", table_name="appointments")
    op.drop_column("appointments", "title")
    op.drop_column("appointments", "ticket_id")
    op.drop_column("appointments", "google_calendar_id")
    op.drop_column("ticket_messages", "contact_id")
    op.drop_index("ix_ticket_contacts_contact_id", table_name="ticket_contacts")
    op.drop_index("ix_ticket_contacts_ticket_id", table_name="ticket_contacts")
    op.drop_table("ticket_contacts")
