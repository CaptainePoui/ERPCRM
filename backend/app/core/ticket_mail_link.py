"""TASK-006.82 (Philippe 2026-12-18) : un courriel de Courriels entre dans un ticket existant (« 🔗 Lier à un ticket »).

ScopServ a ouvert un 2e billet (« Réf. :[## 12420 ##] ») pour le Ticket-11060 et écrit à service@, que le programme
des tickets ne lit pas. Lier un courriel à un ticket :
- le courriel entre dans le ticket comme réponse du client, à SON heure (pièces jointes dans Documents) ;
- le numéro de l'autre système dans son objet est lié au ticket (TASK-006.71) et les autres courriels de ce fil déjà
  reçus entrent aussi, chacun à son heure ;
- la suite (copie des boîtes, mail_sync) : un courriel avec ce numéro, envoyé par ce domaine ou avec lui en copie,
  entre seul dans le ticket.
Un même courriel reçu dans deux boîtes (même Message-ID) n'entre qu'une fois.
"""
import logging
import re
from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from app.models.contact import Contact
from app.models.contact_company import ContactCompany
from app.models.mailbox import Mailbox, MailMessage
from app.models.ticket import Ticket, TicketExternalRef, TicketMessage

log = logging.getLogger("ticket_mail_link")

# même forme que imap_poller._EXT_REF : « Billet #12403 », Zoho Desk « [## 12420 ##] »
_EXT_REF = re.compile(r"(?i)(?:\b([a-zà-ÿ]+)\s*)?#{1,2}\s*(\d{3,})")
_ADDR = re.compile(r"[\w.+'-]+@([\w-]+(?:\.[\w-]+)+)")
# début de l'historique cité d'une réponse (Outlook, Gmail, Apple)
_QUOTE = re.compile(r"(?im)^[ \t*]*(?:>|-{2,}[^\n]*(?:original|origine|écrit|wrote)|_{10,}|de\s*:|from\s*:|"
                    r"le\s[^\n]{5,200}?\sa\s+écrit\s*:|on\s[^\n]{5,200}?\swrote\s*:)")


def ref_in(subject: str | None) -> tuple[str, str] | None:
    """(libellé, numéro) du billet d'un autre système nommé dans l'objet, sinon None."""
    m = _EXT_REF.search(subject or '')
    if not m:
        return None
    return f"{(m.group(1) or 'Billet').capitalize()} #{m.group(2)}", m.group(2)


def _has_ref(subject: str | None, ref: str) -> bool:
    return bool(re.search(rf"#{{1,2}}\s*{re.escape(ref)}\b", subject or ''))


def domains(m: MailMessage) -> set[str]:
    """Domaines de l'expéditeur, des destinataires et des copies."""
    return {d.lower() for d in _ADDR.findall(" ".join(filter(None, [m.from_email, m.to_addrs, m.cc_addrs])))}


def reply_text(body: str | None) -> str:
    """Le texte de la réponse, sans l'historique cité en dessous."""
    t = (body or '').replace('\r\n', '\n')
    for q in _QUOTE.finditer(t):
        if q.start() > 20:
            t = t[:q.start()]
            break
    return re.sub(r"\n{3,}", "\n\n", t).strip()[:8000]


async def _own_domains(db) -> set[str]:
    return {e.rsplit('@', 1)[1].lower() for e in (await db.execute(select(Mailbox.email))).scalars().all() if '@' in (e or '')}


async def already_in(db, ticket_id, message_id: str | None) -> bool:
    """Ce courriel (même Message-ID, n'importe quelle boîte) est déjà entré dans ce ticket."""
    if not message_id:
        return False
    return (await db.execute(select(TicketMessage.id).join(MailMessage, MailMessage.id == TicketMessage.mail_message_id)
                             .where(TicketMessage.ticket_id == ticket_id, MailMessage.message_id == message_id).limit(1))).first() is not None


async def linked_ticket(db, m: MailMessage):
    """Le ticket lié au billet nommé dans l'objet, si ce domaine a écrit le courriel ou y est en copie."""
    if not ref_in(m.subject):
        return None
    doms = domains(m)
    for r in (await db.execute(select(TicketExternalRef).where(TicketExternalRef.domain.in_(doms)))).scalars().all() if doms else []:
        if _has_ref(m.subject, r.ref):
            return await db.get(Ticket, r.ticket_id)
    return None


async def _writer(db, sender: str | None):
    if not sender:
        return None
    s = sender.lower()
    return (await db.execute(select(Contact.id).outerjoin(ContactCompany, ContactCompany.contact_id == Contact.id)
                             .where(or_(func.lower(Contact.email) == s, func.lower(ContactCompany.email) == s)).limit(1))).scalar()


async def enter(db, m: MailMessage, ticket: Ticket, auto: bool = False) -> TicketMessage | None:
    """Le courriel entre dans le ticket comme réponse du client. Lien manuel : à l'heure du courriel, l'état du ticket
    ne change pas. Arrivée automatique : comme une réponse reçue (ticket fermé rouvert, « en attente » -> en cours).
    Rien si ce courriel y est déjà (rend None)."""
    if m.ticket_id is None:
        m.ticket_id = ticket.id
        if not (m.company_id or m.contact_id):
            m.company_id, m.classified_by = ticket.company_id, "manual"
    if await already_in(db, ticket.id, m.message_id) or (await db.execute(
            select(TicketMessage.id).where(TicketMessage.ticket_id == ticket.id, TicketMessage.mail_message_id == m.id))).first():
        return None
    writer = await _writer(db, m.from_email)
    body = reply_text(m.body_text)
    if not writer:                                  # pas un contact connu : son nom reste visible dans le ticket
        who = f"{m.from_name} <{m.from_email}>" if m.from_name and m.from_name != m.from_email else (m.from_email or '')
        body = f"De : {who}\n\n{body}"
    msg = TicketMessage(ticket_id=ticket.id, user_id=None, author_kind="client", body=body, contact_id=writer,
                        mail_message_id=m.id)
    if not auto and m.sent_at:
        msg.created_at = msg.updated_at = m.sent_at          # pas de « (modifié) » à l'écran
    db.add(msg)
    if auto:
        if ticket.status in ("ferme", "facture"):
            msg.reopened_from, ticket.status = ticket.status, "ouvert"
        elif ticket.status == "en_attente_client":
            ticket.status = "en_cours"
        if ticket.waiting_user_id:
            ticket.client_reply_at = datetime.now(timezone.utc)
    await db.flush()
    log.info("Courriel %s entré dans %s", m.id, ticket.number)
    return msg


async def link_ref(db, m: MailMessage, ticket: Ticket) -> TicketExternalRef | None:
    """Le billet de l'autre système nommé dans l'objet, lié au ticket. Son domaine, son adresse et l'accusé auquel nos
    courriels répondent viennent du premier courriel reçu de ce fil (pas de chez nous). Rend le lien (déjà là ou
    nouveau), None s'il n'y a pas de numéro. ValueError s'il est déjà lié à un autre ticket."""
    found = ref_in(m.subject)
    if not found:
        return None
    label, ref = found
    own = await _own_domains(db)
    rows = (await db.execute(select(MailMessage).where(MailMessage.subject.ilike(f"%{ref}%"), MailMessage.direction == "in")
                             .order_by(MailMessage.sent_at))).scalars().all()
    origin = next((x for x in rows if _has_ref(x.subject, ref) and (x.from_email or '').rsplit('@', 1)[-1].lower() not in own), m)
    dom = (origin.from_email or '').rsplit('@', 1)[-1].lower()
    if not dom:
        return None
    r = (await db.execute(select(TicketExternalRef).where(TicketExternalRef.domain == dom, TicketExternalRef.ref == ref))).scalars().first()
    if r:
        if r.ticket_id != ticket.id:
            other = await db.get(Ticket, r.ticket_id)
            raise ValueError(f"Le {r.label} de {dom} est déjà lié au {other.number if other else 'un autre ticket'}.")
        return r
    r = TicketExternalRef(ticket_id=ticket.id, domain=dom, ref=ref, label=label, address=origin.from_email,
                          message_id=origin.message_id)
    db.add(r)
    db.add(TicketMessage(ticket_id=ticket.id, user_id=None, author_kind="systeme",
                         body=f"Lié au {label} de {dom} ({origin.from_email}) : leurs réponses à ce billet arrivent dans ce "
                              f"ticket, et les courriels de ce ticket leur sont aussi envoyés."))
    await db.flush()
    return r


async def pull_thread(db, ticket: Ticket, r: TicketExternalRef) -> int:
    """Les autres courriels déjà reçus de ce fil (n'importe quelle boîte) entrent dans le ticket, chacun à son heure."""
    rows = (await db.execute(select(MailMessage).where(MailMessage.subject.ilike(f"%{r.ref}%"), MailMessage.direction == "in",
                                                       MailMessage.junk_at.is_(None)).order_by(MailMessage.sent_at))).scalars().all()
    own, n = await _own_domains(db), 0
    for x in rows:
        if _has_ref(x.subject, r.ref) and r.domain in domains(x) and (x.ticket_id in (None, ticket.id)) \
                and (x.from_email or '').rsplit('@', 1)[-1].lower() not in own:
            if await enter(db, x, ticket):
                n += 1
    return n
