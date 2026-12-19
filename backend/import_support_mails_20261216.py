"""TASK-047.30 (2026-12-16) : rattrapage -- les courriels encore sur support@ entrent dans Courriels (boîte support@),
reliés à leur ticket quand on le retrouve sûrement. Lecture seule sur le serveur (BODY.PEEK : rien n'est marqué lu,
déplacé ni effacé). Un courriel déjà gardé (même Message-ID) est sauté : le script peut être relancé.

Ticket retrouvé :
- nouveau ticket : même titre que l'objet, créé entre 2 min avant et 15 min après la date du courriel ;
- réponse : une seule réponse du client dans ce créneau, dont le texte commence comme celui du courriel.

    venv/bin/python import_support_mails_20261216.py          # essai à blanc
    venv/bin/python import_support_mails_20261216.py --go     # pour vrai
"""
import asyncio
import email
import email.utils
import imaplib
import sys
from datetime import timedelta

from sqlalchemy import select

from app.core import mailboxes as mbx
from app.core.database import AsyncSessionLocal
from app.core.mail_store import decode
from app.models.mailbox import MailMessage
from app.models.ticket import Ticket, TicketMessage
from app.services.imap_poller import _get_text_body, keep_mail

GO = "--go" in sys.argv


def _start(text: str) -> str:
    return " ".join((text or "").split())[:60]


async def main() -> None:
    async with AsyncSessionLocal() as db:
        box = (await mbx.active(db, "tickets"))[0]
        conn = imaplib.IMAP4_SSL(box.host, box.imap_port)
        conn.login(box.username, mbx.password_of(box))
        conn.select("INBOX", readonly=True)
        _, data = conn.search(None, "ALL")
        n = {"gardé": 0, "relié": 0, "déjà là": 0}
        for mid in data[0].split():
            _, md = conn.fetch(mid, "(BODY.PEEK[])")
            raw = md[0][1]
            msg = email.message_from_bytes(raw)
            message_id = (msg.get("Message-ID") or "").strip()[:500] or None
            if message_id and (await db.execute(select(MailMessage.id).where(MailMessage.mailbox_id == box.id,
                                                                             MailMessage.message_id == message_id))).first():
                n["déjà là"] += 1
                continue
            subject = (decode(msg.get("Subject")) or "").strip()
            ticket = tmsg = None
            try:
                when = email.utils.parsedate_to_datetime(msg.get("Date"))
            except (TypeError, ValueError, IndexError):
                when = None
            if when:
                lo, hi = when - timedelta(minutes=2), when + timedelta(minutes=15)
                ticket = (await db.execute(select(Ticket).where(Ticket.title == subject[:255],
                                                                Ticket.created_at.between(lo, hi)))).scalars().first()
                if ticket is None:
                    rows = (await db.execute(select(TicketMessage).where(TicketMessage.author_kind == "client",
                                                                         TicketMessage.mail_message_id.is_(None),
                                                                         TicketMessage.created_at.between(lo, hi)))).scalars().all()
                    body = _start(_get_text_body(msg))
                    rows = [r for r in rows if body and _start(r.body) == body]
                    if len(rows) == 1:
                        tmsg = rows[0]
                        ticket = await db.get(Ticket, tmsg.ticket_id)
            label = f"{ticket.number} ({'réponse' if tmsg else 'demande'})" if ticket else "—"
            print(f"{when:%Y-%m-%d %H:%M} | {(msg.get('From') or '')[:45]:45} | {subject[:45]:45} | {label}" if when
                  else f"? | {subject[:60]} | {label}")
            n["gardé"] += 1
            n["relié"] += bool(ticket)
            if GO:
                m = await keep_mail(db, box.id, raw, ticket, tmsg)
                m.is_read = True                      # vieux courriels : déjà traités
                await db.commit()
        conn.logout()
        print(("FAIT" if GO else "ESSAI À BLANC (rien d'enregistré)"), n)


if __name__ == "__main__":
    asyncio.run(main())
