"""TASK-006.77 : documents d'un ticket et de sa compagnie, lus là où ils sont (jamais copiés).

- Ticket : fichiers des courriels reliés au ticket (« Faire un ticket », courriels reçus par la boîte des tickets) --
  pièces jointes ET images collées dans le texte (captures d'écran), sans les petits logos de signature --, puis les
  fichiers mis dans les messages du ticket.
- Compagnie : la même chose pour ses autres tickets (les documents classés par Zéko et les photos d'installation se lisent
  par leurs propres routes).
"""
import email
import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.mail_store import decode
from app.models.mailbox import MailMessage
from app.models.ticket import Ticket, TicketAttachment, TicketMessage

LOGO_MAX = 15_000          # image collée plus petite : logo / icône de signature, pas un document


def mail_files(path: str) -> list[dict]:
    """Fichiers d'un courriel gardé : pièces jointes, et images collées dans le texte assez grandes pour compter."""
    p = Path(path or "")
    if not path or not p.is_file():
        return []
    msg = email.message_from_bytes(p.read_bytes())
    out = []
    for i, part in enumerate(msg.walk()):
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disp = (part.get("Content-Disposition") or "").lower()
        name = decode(part.get_filename()) if part.get_filename() else None
        if ctype in ("text/plain", "text/html") and not name and "attachment" not in disp:
            continue
        if ctype in ("text/calendar", "application/ics") and not name:
            continue
        data = part.get_payload(decode=True) or b""
        inline = bool(part.get("Content-ID")) and "attachment" not in disp
        if ctype.startswith("image/") and inline and len(data) < LOGO_MAX:
            continue
        out.append({"i": i, "filename": name or f"image-{i}.{ctype.split('/')[-1]}", "ctype": ctype, "size": len(data),
                    "inline": inline, "sha": hashlib.sha1(data).hexdigest()})
    return out


def mail_file(path: str, index: int) -> tuple[str, str, bytes]:
    msg = email.message_from_bytes(Path(path).read_bytes())
    for i, part in enumerate(msg.walk()):
        if i == index and not part.is_multipart():
            ctype = part.get_content_type()
            name = decode(part.get_filename()) if part.get_filename() else f"image-{i}.{ctype.split('/')[-1]}"
            return name, ctype, part.get_payload(decode=True) or b""
    raise KeyError(index)


async def documents(db: AsyncSession, t: Ticket) -> dict:
    tickets = {x.id: x.number for x in (await db.execute(select(Ticket).where(Ticket.company_id == t.company_id))).scalars()}
    mails = (await db.execute(select(MailMessage).where(MailMessage.ticket_id.in_(list(tickets)))
                              .order_by(MailMessage.sent_at.desc().nulls_last(), MailMessage.created_at.desc()))).scalars().all()
    msg_of = dict((await db.execute(select(TicketMessage.mail_message_id, TicketMessage.id)
                                    .where(TicketMessage.ticket_id == t.id, TicketMessage.mail_message_id.is_not(None)))).all())
    out = {"ticket": [], "company": []}
    files = {m.id: mail_files(m.stored_path) for m in mails}
    # la même image (citée dans chaque réponse d'un fil) n'est montrée qu'une fois : au courriel le plus ancien
    first = {}
    for m in reversed(mails):
        for f in files[m.id]:
            first.setdefault(f["sha"], (m.id, f["i"]))
    for m in mails:
        own = m.ticket_id == t.id
        for f in files[m.id]:
            if first.get(f["sha"]) != (m.id, f["i"]):
                continue
            out["ticket" if own else "company"].append({
                "kind": "mail", "mail_id": str(m.id), "index": f["i"], "filename": f["filename"], "ctype": f["ctype"],
                "size": f["size"], "date": (m.sent_at or m.created_at).isoformat(), "sender": m.from_name or m.from_email,
                "subject": m.subject, "message_id": str(msg_of[m.id]) if own and m.id in msg_of else None,
                "ticket_id": str(m.ticket_id), "ticket_number": tickets.get(m.ticket_id)})
    atts = (await db.execute(select(TicketAttachment, TicketMessage.ticket_id).join(TicketMessage, TicketMessage.id == TicketAttachment.message_id)
                             .where(TicketMessage.ticket_id.in_(list(tickets))).order_by(TicketAttachment.created_at.desc()))).all()
    for a, tid in atts:
        out["ticket" if tid == t.id else "company"].append({
            "kind": "ticket", "id": str(a.id), "filename": a.original_name or a.filename, "ctype": a.media_type,
            "size": a.size, "date": a.created_at.isoformat(), "message_id": str(a.message_id),
            "ticket_id": str(tid), "ticket_number": tickets.get(tid)})
    return out
