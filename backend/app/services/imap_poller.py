"""
IMAP poller: checks inbox every 30s -- boites qui ont la fonction « tickets » (Administration -> Integrations,
TASK-047.1 ; avant : la seule boite IMAP_* de la configuration du serveur, reprise dans l'ecran au demarrage).
- Subject matches [Ticket #XXXXXXXX] → adds a client message to the ticket's conversation (TASK-006.5)
- Otherwise → finds contact by sender email → creates new ticket
"""
import imaplib
import email
import email.header
import asyncio
import re
import logging
from datetime import date, datetime, timezone
from sqlalchemy import select, cast, Text, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import clock
from app.core.numbering import assign_ticket_number
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.ticket import Ticket, TicketMessage
from app.models.contact import Contact
from app.models.contact_company import ContactCompany

log = logging.getLogger("imap_poller")

# Numero de ticket (11000…) ou, pour les courriels envoyes avant 2026-10-18, debut de l'identifiant (8 caracteres hex)
_TICKET_RE = re.compile(r'\[Ticket #([A-Z]{0,6}-?\d{1,10}|[A-F0-9]{8})\]', re.IGNORECASE)
_POLL_INTERVAL = 30  # seconds


def _decode_header(value: str) -> str:
    parts = email.header.decode_header(value)
    result = []
    for b, enc in parts:
        if isinstance(b, bytes):
            result.append(b.decode(enc or 'utf-8', errors='replace'))
        else:
            result.append(b)
    return ''.join(result)


def _extract_sender_email(from_header: str) -> str | None:
    m = re.search(r'[\w.+-]+@[\w.-]+\.\w+', from_header)
    return m.group(0).lower() if m else None


def _get_text_body(msg: email.message.Message) -> str:
    """Extract plain text, strip quoted reply lines."""
    body = ''
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == 'text/plain' and part.get('Content-Disposition') is None:
                charset = part.get_content_charset() or 'utf-8'
                body = part.get_payload(decode=True).decode(charset, errors='replace')
                break
    else:
        charset = msg.get_content_charset() or 'utf-8'
        body = msg.get_payload(decode=True).decode(charset, errors='replace')

    # Strip quoted reply lines (lines starting with ">")
    lines = [l for l in body.splitlines() if not l.startswith('>')]
    # Remove trailing blank lines
    text = '\n'.join(lines).strip()
    # Truncate at common reply separators
    for sep in ['On ', '-----Original Message-----', '________________________________']:
        idx = text.find(sep)
        if idx > 50:
            text = text[:idx].strip()
    return text[:2000]  # max 2000 chars for entry description


# TASK-015.21 (2026-11-20) : reponse a une invitation de RDV (« Accepted: Appel - Vi — Simple IP » de Victor a ouvert
# Ticket-11034) -- elle va dans le ticket du RDV, jamais un nouveau ticket
_RSVP_SUBJECT = re.compile(r'^\s*(accepted|declined|tentative|tentatively accepted|accept[ée]|refus[ée]|provisoire|'
                           r'accept[ée] provisoirement|updated invitation|invitation mise à jour)\s*:', re.IGNORECASE)


def _get_calendar(msg: email.message.Message) -> dict | None:
    """Partie text/calendar d'une reponse d'invitation : METHOD, UID, PARTSTAT."""
    for part in msg.walk():
        if part.get_content_type() == 'text/calendar' or (part.get_filename() or '').lower().endswith('.ics'):
            try:
                raw = part.get_payload(decode=True).decode(part.get_content_charset() or 'utf-8', errors='replace')
            except Exception:
                continue
            raw = re.sub(r'\r?\n[ \t]', '', raw)          # lignes repliees (RFC 5545)
            get = lambda k: (re.search(rf'^{k}[^:\n]*:(.*)$', raw, re.MULTILINE | re.IGNORECASE) or [None, None])[1]
            part_m = re.search(r'PARTSTAT=([A-Z-]+)', raw, re.IGNORECASE)
            return {'method': (get('METHOD') or '').strip().upper(), 'uid': (get('UID') or '').strip(),
                    'partstat': part_m.group(1).upper() if part_m else None}
    return None


def _fetch_emails_sync(box: dict) -> list[dict]:
    """Blocking IMAP fetch — runs in a thread. box : {host, port, user, password}."""
    results = []
    try:
        conn = imaplib.IMAP4_SSL(box["host"], box["port"])
        conn.login(box["user"], box["password"])
        conn.select('INBOX')
        _, data = conn.search(None, 'UNSEEN')
        msg_ids = data[0].split()
        for mid in msg_ids:
            _, mdata = conn.fetch(mid, '(RFC822)')
            raw = mdata[0][1]
            msg = email.message_from_bytes(raw)
            subject = _decode_header(msg.get('Subject', ''))
            from_hdr = msg.get('From', '')
            sender = _extract_sender_email(from_hdr)
            body = _get_text_body(msg)
            calendar = _get_calendar(msg)
            # Mark as seen
            conn.store(mid, '+FLAGS', '\\Seen')
            results.append({'subject': subject, 'sender': sender, 'body': body, 'from_hdr': from_hdr, 'calendar': calendar})
        conn.logout()
    except Exception as exc:
        log.warning("IMAP fetch error: %s", exc)
    return results


_PARTSTAT_FR = {"ACCEPTED": "a accepté", "DECLINED": "a refusé", "TENTATIVE": "a accepté provisoirement"}


async def _process_rsvp(db: AsyncSession, subject: str, sender: str | None, calendar: dict | None) -> None:
    """Reponse a une invitation de RDV : une note dans le ticket du RDV (UID = id du RDV, ou titre + personne)."""
    import uuid as _uuid
    from app.core import clock
    from app.models.appointment import Appointment
    appt = None
    uid = (calendar or {}).get('uid') or ''
    try:
        appt = await db.get(Appointment, _uuid.UUID(uid.split('@')[0]))
    except ValueError:
        appt = None
    if appt is None and sender:                         # sans invitation jointe : titre du RDV + courriel de la personne
        title = _RSVP_SUBJECT.sub('', subject).split(' — ')[0].split(' @ ')[0].strip()
        rows = (await db.execute(select(Appointment).join(Contact, Contact.id == Appointment.contact_id)
                                 .where(func.lower(Contact.email) == sender, Appointment.ticket_id.is_not(None))
                                 .order_by(Appointment.start_at.desc()))).scalars().all()
        appt = next((a for a in rows if (a.title or '').strip().lower() == title.lower()), None)
    if appt is None or appt.ticket_id is None:
        log.info("RSVP de %s (%s) : aucun RDV retrouve -- ignore, pas de nouveau ticket", sender, subject)
        return
    who = None
    if appt.contact_id:
        c = await db.get(Contact, appt.contact_id)
        who = f"{c.first_name} {c.last_name}".strip() if c else None
    verb = _PARTSTAT_FR.get((calendar or {}).get('partstat') or '', None)
    if not verb:
        low = subject.lower()
        verb = "a refusé" if ("declined" in low or "refus" in low) else "a accepté provisoirement" if ("tentative" in low or "provisoire" in low) else "a accepté"
    when = appt.start_at.astimezone(clock.business_tz()).strftime("%Y-%m-%d à %H:%M")
    db.add(TicketMessage(ticket_id=appt.ticket_id, user_id=None, author_kind="systeme", contact_id=appt.contact_id,
                         body=f"{who or sender or 'Le client'} {verb} le rendez-vous « {appt.title or ''} » du {when}."))
    await db.commit()
    log.info("RSVP de %s ajoute au ticket %s", sender, appt.ticket_id)


async def _process_email(db: AsyncSession, subject: str, sender: str | None, body: str, calendar: dict | None = None) -> None:
    if (calendar and calendar.get('method') == 'REPLY') or _RSVP_SUBJECT.match(subject or ''):
        await _process_rsvp(db, subject, sender, calendar)
        return
    # 1. Try to match existing ticket by reference in subject
    m = _TICKET_RE.search(subject)
    if m:
        ref = m.group(1).upper()
        ticket = (await db.execute(select(Ticket).where(func.upper(Ticket.number) == ref))).scalars().first()
        if not ticket and re.fullmatch(r"[A-F0-9]{8}", ref):     # courriel envoye avant les numeros de ticket
            ticket = (await db.execute(select(Ticket).where(cast(Ticket.id, Text).ilike(f'{ref.lower()}%')))).scalars().first()
        if ticket and body:
            # TASK-015.21 : plusieurs contacts peuvent repondre -- on retient lequel a ecrit (son courriel)
            from app.core.ticket_appointments import ticket_contact_ids
            writer = None
            if sender:
                ids = await ticket_contact_ids(db, ticket)
                if ids:
                    writer = (await db.execute(select(Contact.id).outerjoin(ContactCompany, ContactCompany.contact_id == Contact.id)
                                               .where(Contact.id.in_(ids), or_(func.lower(Contact.email) == sender,
                                                                               func.lower(ContactCompany.email) == sender))
                                               .limit(1))).scalar()
            db.add(TicketMessage(ticket_id=ticket.id, user_id=None, author_kind="client", body=body, contact_id=writer))
            # Une reponse client sur un ticket ferme/facture le reouvre (demande
            # explicite de l'utilisateur) -- le closed_at reste tel quel, seul le
            # statut change ; l'ancienne facture (le cas echeant) n'est pas touchee.
            if ticket.status in ("ferme", "facture"):
                ticket.status = "ouvert"
                log.info("Reopened ticket %s from client reply", ticket.id)
            # TASK-006.30 : on attendait sa réponse -> le ticket repart « En cours » et la cloche du technicien
            # qui attendait le lui dit (jusqu'à ce qu'il ouvre le ticket)
            elif ticket.status == "en_attente_client":
                ticket.status = "en_cours"
                log.info("Ticket %s back to en_cours from client reply", ticket.id)
            if ticket.waiting_user_id:
                ticket.client_reply_at = datetime.now(timezone.utc)
            await db.commit()
            log.info("Added email reply to ticket %s", ticket.id)
            return

    # 2. No match or no reference — try to create new ticket from sender email
    if not sender:
        return

    # Search by CC email first, then fallback to Contact.email
    cc_result = await db.execute(
        select(ContactCompany)
        .options(
            selectinload(ContactCompany.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.company),
            selectinload(ContactCompany.company),
        )
        .where(func.lower(ContactCompany.email) == sender, ContactCompany.is_active == True)
    )
    cc_match = cc_result.scalar_one_or_none()

    if cc_match:
        contact = cc_match.contact
        cc = cc_match
        ticket_title = subject.strip() or f"Email de {sender}"
        ticket = Ticket(
            company_id=cc.company_id,
            contact_id=contact.id,
            title=ticket_title[:255],
            description=body or None,
            priority='normal',
            status='ouvert',
        )
        db.add(ticket)
        await assign_ticket_number(db, ticket)
        await db.commit()
        log.info("Created ticket from CC email of %s (company %s): %s", sender, cc.company_id, ticket_title)
        return

    result = await db.execute(
        select(Contact)
        .options(selectinload(Contact.contact_companies).selectinload(ContactCompany.company))
        .where(func.lower(Contact.email) == sender)
    )
    contact = result.scalar_one_or_none()
    if not contact or not contact.contact_companies:
        log.info("Email from unknown sender %s — skipped", sender)
        return

    # Pick primary company or first
    cc = next((c for c in contact.contact_companies if c.is_primary and c.is_active), None)
    if not cc:
        cc = next((c for c in contact.contact_companies if c.is_active), None)
    if not cc:
        return

    ticket_title = subject.strip() or f"Email de {sender}"
    ticket = Ticket(
        company_id=cc.company_id,
        contact_id=contact.id,
        title=ticket_title[:255],
        description=body or None,
        priority='normal',
        status='ouvert',
    )
    db.add(ticket)
    await assign_ticket_number(db, ticket)
    await db.commit()
    log.info("Created ticket from email of %s: %s", sender, ticket_title)


async def poll_once() -> None:
    from app.core import mailboxes as mbx
    async with AsyncSessionLocal() as db:
        boxes = [{"host": b.host, "port": b.imap_port, "user": b.username, "password": mbx.password_of(b)}
                 for b in await mbx.active(db, "tickets")]
    emails = []
    for box in boxes:
        emails += await asyncio.to_thread(_fetch_emails_sync, box)
    if not emails:
        return
    async with AsyncSessionLocal() as db:
        for e in emails:
            try:
                await _process_email(db, e['subject'], e['sender'], e['body'], e.get('calendar'))
            except Exception as exc:
                log.error("Error processing email: %s", exc)


async def run_poller() -> None:
    from app.core.mailboxes import seed_from_server_config
    try:        # les deux services (http et https) demarrent en meme temps : un seul cree la boite
        async with AsyncSessionLocal() as db:
            await seed_from_server_config(db)
    except Exception:
        pass
    log.info("IMAP poller started (boites « tickets », interval=%ds)", _POLL_INTERVAL)
    while True:
        try:
            await poll_once()
        except Exception as exc:
            log.error("Poller error: %s", exc)
        await asyncio.sleep(_POLL_INTERVAL)
