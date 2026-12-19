"""TASK-006.72 : une réponse à un vieux ticket devient un nouveau ticket « Suite du Ticket-… ».

- Courriel reçu (services/imap_poller.py) : ticket facturé, ou fermé depuis plus de N jours (Administration ->
  Configuration générale -> Tickets, 30 par défaut) -> nouveau ticket ; sinon l'ancien se rouvre comme avant, et la
  réponse garde l'état d'avant (`ticket_messages.reopened_from`).
- « Faire un nouveau ticket avec ce message » : ce message du client et ceux d'après partent dans un nouveau ticket ;
  l'ancien reprend l'état d'avant la réouverture.
- « Ramener dans le Ticket-… » : l'inverse ; le nouveau ticket est supprimé (seulement s'il n'a ni temps, ni article,
  ni facture).
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base
from app.core.numbering import assign_ticket_number
from app.models.ticket import Ticket, TicketContact, TicketMessage

CLOSED = ("ferme", "facture")
# tables liées au ticket qui ne suivent pas un retour : contacts et assignés (le ticket d'origine a les siens),
# messages (déplacés à part), temps et articles (un ticket qui en a ne peut pas être ramené)
_NOT_MOVED = {"tickets", "ticket_messages", "ticket_contacts", "ticket_assignees", "ticket_time_periods",
              "ticket_time_adjustments", "ticket_lines"}


def label(t: Ticket) -> str:
    """« Ticket-11060 » (numéro tel quel), sinon « #ABCD1234 »."""
    return t.number or f"#{str(t.id)[:8].upper()}"


async def too_old(db: AsyncSession, t: Ticket) -> bool:
    """Une réponse à ce ticket doit-elle ouvrir un nouveau ticket plutôt que le rouvrir ?"""
    if t.status == "facture":
        return True
    if t.status != "ferme":
        return False
    from app.api.v1.endpoints.settings import ticket_reopen_days
    closed = t.closed_at or t.updated_at or t.created_at
    return closed < datetime.now(timezone.utc) - timedelta(days=await ticket_reopen_days(db))


async def new_follow_up(db: AsyncSession, old: Ticket, contact_id=None) -> Ticket:
    """Le nouveau ticket « Suite du Ticket-… » : même compagnie, même technicien, mêmes personnes en copie."""
    new = Ticket(company_id=old.company_id, contact_id=contact_id or old.contact_id, assigned_to_id=old.assigned_to_id,
                 title=old.title, priority="normal", status="ouvert", is_billable=old.is_billable,
                 catalogue_item_id=old.catalogue_item_id, follows_ticket_id=old.id)
    db.add(new)
    await assign_ticket_number(db, new)
    await db.flush()
    for cid in (await db.execute(select(TicketContact.contact_id).where(TicketContact.ticket_id == old.id))).scalars():
        if cid != new.contact_id:
            db.add(TicketContact(ticket_id=new.id, contact_id=cid))
    return new


async def move_messages(db: AsyncSession, src: Ticket, dst: Ticket, since: datetime | None = None) -> None:
    q = update(TicketMessage).where(TicketMessage.ticket_id == src.id)
    if since is not None:
        q = q.where(TicketMessage.created_at >= since)
    await db.execute(q.values(ticket_id=dst.id).execution_options(synchronize_session=False))


async def merge_back(db: AsyncSession, new: Ticket, old: Ticket) -> None:
    """Ramène tout le ticket `new` dans `old` puis supprime `new` (appelant : vérifie qu'il n'a ni temps ni facture)."""
    first = (await db.execute(select(TicketMessage).where(TicketMessage.ticket_id == new.id, TicketMessage.author_kind == "client")
                              .order_by(TicketMessage.created_at).limit(1))).scalars().first()
    if old.status in CLOSED:
        if first:
            first.reopened_from = old.status
        old.status = "ouvert"
    await db.execute(delete(TicketMessage).where(TicketMessage.ticket_id == new.id, TicketMessage.author_kind == "systeme",
                                                 TicketMessage.body.like("Suite du %")))
    await move_messages(db, new, old)
    for table in Base.metadata.tables.values():          # RDV, tâches, conversations, billets liés… suivent
        if table.name in _NOT_MOVED or "ticket_id" not in table.c:
            continue
        if any(fk.column.table.name == "tickets" for fk in table.c.ticket_id.foreign_keys):
            await db.execute(update(table).where(table.c.ticket_id == new.id).values(ticket_id=old.id))
    db.add(TicketMessage(ticket_id=old.id, author_kind="systeme",
                         body=f"Le {label(new)} (« {new.title} ») a été ramené ici ; il n'existe plus."))
    await db.execute(update(Ticket).where(Ticket.follows_ticket_id == new.id).values(follows_ticket_id=old.id))
    await db.execute(delete(Ticket).where(Ticket.id == new.id))
