"""RDV d'un ticket (TASK-015.21, Philippe 2026-11-20 : « si je prends un rendez-vous à partir d'un ticket c'est ce ticket
là qui continue avec plusieurs rendez-vous […] ou le déplacer […] un courriel est envoyé rendez-vous déplacé »).

Un RDV = une ligne de `appointments` (ticket_id, son contact, son evenement Google). Un ticket en a plusieurs ;
chacun a son propre contact (Victor) sans changer celui du ticket (Joanne). `tickets.rdv_start` n'est plus qu'un
resume pour la cloche (TASK-047.12) : l'heure du prochain RDV a venir du ticket, sinon du dernier passe.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.appointment import Appointment
from app.models.ticket import Ticket, TicketContact


def kind_of(title: str | None, kind: str | None = None) -> str:
    if kind in ("rdv", "appel", "distance"):
        return kind
    return "appel" if (title or "").strip().lower().startswith("appel") else "rdv"


async def by_event(db, event_id: str, calendar_id: str | None = None) -> Appointment | None:
    """RDV d'un evenement Google. Les RDV crees ici sont enregistres « primary » mais Google les relit sous leur vrai id
    (agenda@simpleip.tel) : l'id de l'evenement suffit (TASK-026.8)."""
    rows = (await db.execute(select(Appointment).where(Appointment.google_event_id == event_id)
                             .order_by(Appointment.ticket_id.is_(None)))).scalars().all()
    if calendar_id:
        exact = [a for a in rows if a.google_calendar_id in (calendar_id, "primary", None)]
        rows = exact or rows
    return rows[0] if rows else None


async def refresh_rdv_start(db, ticket_id: uuid.UUID) -> None:
    """tickets.rdv_start = le prochain RDV confirme a venir du ticket, sinon le dernier passe, sinon rien."""
    t = await db.get(Ticket, ticket_id)
    if not t:
        return
    rows = (await db.execute(select(Appointment.start_at).where(
        Appointment.ticket_id == ticket_id, Appointment.status == "confirme"))).scalars().all()
    now = datetime.now(timezone.utc)
    future = [s for s in rows if s > now]
    t.rdv_start = min(future) if future else (max(rows) if rows else None)


async def ticket_contact_ids(db, t: Ticket) -> list[uuid.UUID]:
    """Contact principal d'abord, puis ceux qui suivent le ticket."""
    ids = [t.contact_id] if t.contact_id else []
    rows = (await db.execute(select(TicketContact.contact_id).where(TicketContact.ticket_id == t.id)
                             .order_by(TicketContact.created_at))).scalars().all()
    return ids + [c for c in rows if c not in ids]


async def add_follower(db, t: Ticket, contact_id: uuid.UUID) -> bool:
    """Ajoute ce contact au ticket s'il n'y est pas deja (principal ou suivi). True = ajoute."""
    if contact_id == t.contact_id:
        return False
    if t.contact_id is None:
        t.contact_id = contact_id
        return True
    exists = (await db.execute(select(TicketContact.id).where(TicketContact.ticket_id == t.id,
                                                              TicketContact.contact_id == contact_id))).first()
    if exists:
        return False
    db.add(TicketContact(ticket_id=t.id, contact_id=contact_id))
    return True
