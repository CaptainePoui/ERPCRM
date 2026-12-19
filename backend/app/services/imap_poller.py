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
from app.core.mail_store import decode_bytes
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
            result.append(decode_bytes(b, enc))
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
                body = decode_bytes(part.get_payload(decode=True) or b'', part.get_content_charset())
                break
        # TASK-047.32 : la version HTML d'abord (la version texte d'Outlook est coupée à ~76 caractères par ligne)
        from app.core.mail_store import html_to_text
        for part in msg.walk():
            if part.get_content_type() == 'text/html' and part.get('Content-Disposition') is None:
                body = html_to_text(decode_bytes(part.get_payload(decode=True) or b'', part.get_content_charset())) or body
                break
    else:
        body = decode_bytes(msg.get_payload(decode=True) or b'', msg.get_content_charset())
        if msg.get_content_type() == 'text/html':
            from app.core.mail_store import html_to_text
            body = html_to_text(body)

    # Strip quoted reply lines (lines starting with ">")
    lines = [l for l in body.splitlines() if not l.startswith('>')]
    # Remove trailing blank lines
    text = '\n'.join(lines).strip()
    # Truncate at common reply separators -- TASK-047.32 : au début d'une ligne seulement (« On peut… » au milieu d'une
    # phrase coupait le texte), avec « Le … a écrit : », « De : » d'Outlook (la version HTML garde l'historique cité)
    from app.core.ticket_mail_link import reply_text
    text = reply_text(text)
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
                raw = decode_bytes(part.get_payload(decode=True) or b'', part.get_content_charset())
            except Exception:
                continue
            raw = re.sub(r'\r?\n[ \t]', '', raw)          # lignes repliees (RFC 5545)
            get = lambda k: (re.search(rf'^{k}[^:\n]*:(.*)$', raw, re.MULTILINE | re.IGNORECASE) or [None, None])[1]
            part_m = re.search(r'PARTSTAT=([A-Z-]+)', raw, re.IGNORECASE)
            return {'method': (get('METHOD') or '').strip().upper(), 'uid': (get('UID') or '').strip(),
                    'partstat': part_m.group(1).upper() if part_m else None}
    return None


# TASK-006.70 (Philippe 2026-12-15) : accusé de réception d'un autre système de billets (« ScopCloud | Billet #12403
# reçu / Ticket received ») ou réponse d'absence -- jamais un nouveau ticket (sinon boucle : notre confirmation -> leur
# accusé -> notre ticket -> notre confirmation…)
_AUTO_SUBJECT = re.compile(
    r"(?i)((billet|ticket|request|demande|requ[êe]te|case|incident|dossier)\s*#\s*\d+.*\b(re[çc]u|received|cr[ée]{2}|created|ouvert|opened|logged|enregistr[ée]))"
    r"|accus[ée] de r[ée]ception|automatic reply|r[ée]ponse automatique|auto[- ]?reply|out of office|absent du bureau|absence du bureau")


def _is_auto_reply(msg: email.message.Message, subject: str) -> bool:
    auto = (msg.get('Auto-Submitted') or '').strip().lower()
    if auto and auto != 'no':
        return True
    if msg.get('X-Autoreply') or msg.get('X-Autorespond') or msg.get('X-Auto-Response-Suppress', '').lower() == 'all':
        return True
    if (msg.get('Precedence') or '').strip().lower() in ('auto_reply', 'bulk', 'junk'):
        return True
    # une réponse à NOTRE ticket ([Ticket #…] dans l'objet) n'est jugée que par ses en-têtes : un vrai client y répond
    return bool(_AUTO_SUBJECT.search(subject or '')) and not _TICKET_RE.search(subject or '')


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
            auto = _is_auto_reply(msg, subject)
            # Mark as seen
            conn.store(mid, '+FLAGS', '\\Seen')
            results.append({'subject': subject, 'sender': sender, 'body': body, 'from_hdr': from_hdr, 'calendar': calendar, 'auto': auto,
                            'raw': raw,
                            'message_id': (msg.get('Message-ID') or '').strip()[:500] or None})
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


async def _ticket_by_ref(db: AsyncSession, text: str | None):
    """Notre ticket nommé dans un texte (« [Ticket #Ticket-11060] »), sinon None."""
    m = _TICKET_RE.search(text or '')
    if not m:
        return None
    ref = m.group(1).upper()
    ticket = (await db.execute(select(Ticket).where(func.upper(Ticket.number) == ref))).scalars().first()
    if not ticket and re.fullmatch(r"[A-F0-9]{8}", ref):     # courriel envoye avant les numeros de ticket
        ticket = (await db.execute(select(Ticket).where(cast(Ticket.id, Text).ilike(f'{ref.lower()}%')))).scalars().first()
    return ticket


# TASK-006.71 : numéro d'un billet chez un autre (« Billet #12403 », Zoho Desk « [## 12403 ##] ») et ses avis sans réponse humaine
_EXT_REF = re.compile(r"(?i)(?:\b([a-zà-ÿ]+)\s*)?#{1,2}\s*(\d{3,})")
_EXT_NOTICE = re.compile(r"(?i)\b(re[çc]u|received|ferm[ée]|closed|r[ée]solu|resolved|cr[ée]{2}|created)\b")


def _domain(addr: str | None) -> str:
    return (addr or '').rsplit('@', 1)[-1].lower() if '@' in (addr or '') else ''


async def _external_ticket(db: AsyncSession, subject: str, sender: str | None, others: set | None = None):
    """Notre ticket lié au billet nommé dans l'objet par CE domaine (« ScopCloud | Billet #12403 … ») ; TASK-006.82 :
    ou par un domaine en destinataire / copie (leur client qui répond à tous)."""
    from app.models.ticket import TicketExternalRef
    doms = ({_domain(sender)} | set(others or ())) - {''}
    if not doms:
        return None
    for r in (await db.execute(select(TicketExternalRef).where(TicketExternalRef.domain.in_(doms)))).scalars().all():
        if re.search(rf"#{{1,2}}\s*{re.escape(r.ref)}\b", subject or ''):
            return await db.get(Ticket, r.ticket_id)
    return None


async def _link_external(db: AsyncSession, subject: str, sender: str | None, body: str, message_id: str | None) -> bool:
    """TASK-006.71 : accusé « Billet #12403 reçu » de leur système -> ce billet est lié à NOTRE ticket (celui que leur
    accusé cite, « [Ticket #Ticket-11060] » ; sinon le ticket ouvert pour eux dans les 30 dernières minutes)."""
    from datetime import timedelta
    from app.models.ticket import TicketExternalRef
    dom, m = _domain(sender), _EXT_REF.search(subject or '')
    if not dom or not m:
        return False
    ref = m.group(2)
    if (await db.execute(select(TicketExternalRef.id).where(TicketExternalRef.domain == dom, TicketExternalRef.ref == ref))).first():
        return True                                       # déjà lié
    if not _AUTO_SUBJECT.search(subject or ''):           # un nouveau lien : seulement sur un vrai accusé « Billet #N reçu »
        return False
    ticket = await _ticket_by_ref(db, body) or await _ticket_by_ref(db, subject)
    if ticket is None:
        since = datetime.now(timezone.utc) - timedelta(minutes=30)
        ticket = (await db.execute(
            select(Ticket).join(ContactCompany, ContactCompany.company_id == Ticket.company_id)
            .join(Contact, Contact.id == ContactCompany.contact_id)
            .where(Ticket.created_at >= since, or_(func.lower(Contact.email).like(f'%@{dom}'), func.lower(ContactCompany.email).like(f'%@{dom}')))
            .order_by(Ticket.created_at.desc()).limit(1))).scalars().first()
    if ticket is None:
        return False
    word = (m.group(1) or 'Billet').capitalize()
    label = f"{word} #{ref}"
    db.add(TicketExternalRef(ticket_id=ticket.id, domain=dom, ref=ref, label=label, address=sender, message_id=message_id))
    db.add(TicketMessage(ticket_id=ticket.id, user_id=None, author_kind="systeme",
                         body=f"Lié au {label} de {dom} ({sender}) : leurs réponses à ce billet arrivent dans ce ticket, "
                              f"et les courriels de ce ticket leur sont aussi envoyés."))
    await db.commit()
    log.info("Billet %s de %s lié au ticket %s", label, dom, ticket.number)
    return True


async def _process_email(db: AsyncSession, subject: str, sender: str | None, body: str, calendar: dict | None = None,
                         auto: bool = False, message_id: str | None = None, others: set | None = None):
    """Rend (ticket, message du client) quand le courriel est entré dans un ticket (TASK-006.77 : le courriel est alors
    gardé et relié), sinon None."""
    if auto:                    # TASK-006.70 : ni nouveau ticket, ni message ajouté (il rouvrirait le ticket)
        if await _link_external(db, subject, sender, body, message_id):     # TASK-006.71 : leur billet lié au nôtre
            # leur agent répond parfois par un courriel marqué automatique : un billet lié, sans « reçu/fermé », passe
            if _EXT_NOTICE.search(subject or '') or _AUTO_SUBJECT.search(subject or ''):
                return
            ticket = await _external_ticket(db, subject, sender)
            if ticket and body:
                return await _add_reply(db, ticket, sender, body)
            return
        log.info("Réponse automatique de %s ignorée : %s", sender, subject)
        return
    if (calendar and calendar.get('method') == 'REPLY') or _RSVP_SUBJECT.match(subject or ''):
        await _process_rsvp(db, subject, sender, calendar)
        return
    # 1. Our ticket number in the subject, or (TASK-006.71) the number of a linked ticket of their system, or
    #    (TASK-006.72) our ticket number anywhere in the body (subject changed, new e-mail quoting it)
    ticket = (await _ticket_by_ref(db, subject) or await _external_ticket(db, subject, sender, others)
              or await _ticket_by_ref(db, body))
    from app.core.ticket_mail_link import already_in
    if ticket and await already_in(db, ticket.id, message_id):    # TASK-006.82 : déjà entré par une autre boîte
        log.info("Courriel %s déjà dans %s", message_id, ticket.number)
        return
    if ticket and body:
        return await _add_reply(db, ticket, sender, body)

    # 2. No match or no reference — try to create new ticket from sender email
    return await _new_ticket(db, subject, sender, body)


async def _add_reply(db: AsyncSession, ticket, sender: str | None, body: str) -> None:
    """Réponse du client (ou de leur système de billets, TASK-006.71) ajoutée au ticket ; le rouvre au besoin."""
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
    # TASK-006.72 : ticket facturé, ou fermé depuis plus de N jours -> nouveau ticket « Suite du … », l'ancien reste fermé
    from app.core import ticket_followup
    if await ticket_followup.too_old(db, ticket):
        old = ticket
        ticket = await ticket_followup.new_follow_up(db, old, writer)
        when = old.closed_at.astimezone(clock.business_tz()).strftime("%Y-%m-%d") if old.closed_at else None
        state = "facturé" if old.status == "facture" else "fermé"
        db.add(TicketMessage(ticket_id=ticket.id, author_kind="systeme",
                             body=f"Suite du {ticket_followup.label(old)} ({state}{f' le {when}' if when else ''}) : "
                                  f"le client a répondu à un courriel de ce ticket."))
        msg = TicketMessage(ticket_id=ticket.id, user_id=None, author_kind="client", body=body, contact_id=writer)
        db.add(msg)
        db.add(TicketMessage(ticket_id=old.id, author_kind="systeme",
                             body=f"Le client a répondu à ce ticket {state} : sa réponse est dans le nouveau {ticket_followup.label(ticket)}."))
        await db.commit()
        log.info("Reply to old ticket %s -> new ticket %s", old.number, ticket.number)
        return ticket, msg
    msg = TicketMessage(ticket_id=ticket.id, user_id=None, author_kind="client", body=body, contact_id=writer)
    db.add(msg)
    # Une reponse client sur un ticket ferme/facture le reouvre (demande
    # explicite de l'utilisateur) -- le closed_at reste tel quel, seul le
    # statut change ; l'ancienne facture (le cas echeant) n'est pas touchee.
    # TASK-006.72 : l'état d'avant reste sur la réponse (« Faire un nouveau ticket avec ce message » le remet).
    if ticket.status in ("ferme", "facture"):
        msg.reopened_from = ticket.status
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
    return ticket, msg


async def _new_ticket(db: AsyncSession, subject: str, sender: str | None, body: str) -> None:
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
        return ticket, None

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
    return ticket, None


async def keep_mail(db: AsyncSession, box_id, raw: bytes, ticket, msg=None):
    """TASK-006.77 : le courriel entré dans un ticket est gardé tel quel (boîte des tickets, hors de l'écran Courriels)
    et relié au ticket -- et à la réponse du client qu'il a créée : ses pièces jointes se lisent dans le ticket, jamais
    copiées. Rend le courriel gardé."""
    import uuid as _uuid
    from app.core import mail_store
    from app.models.mailbox import MailMessage
    d = mail_store.STORE_DIR / str(box_id)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"ticket-{_uuid.uuid4().hex}.eml"
    path.write_bytes(raw)
    m = MailMessage(mailbox_id=box_id, direction="in", stored_path=str(path), is_read=ticket is not None,
                    ticket_id=ticket.id if ticket else None, company_id=ticket.company_id if ticket else None,
                    **mail_store.parse(raw))
    db.add(m)
    await db.flush()
    if msg is not None:
        msg.mail_message_id = m.id
        db.add(msg)
    await db.commit()
    return m


def _other_domains(raw: bytes) -> set:
    """TASK-006.82 : domaines des destinataires et copies du courriel."""
    from app.core import mail_store
    try:
        p = mail_store.parse(raw)
    except Exception:
        return set()
    return {d.lower() for d in re.findall(r"@([\w-]+(?:\.[\w-]+)+)", f"{p.get('to_addrs') or ''} {p.get('cc_addrs') or ''}")}


async def poll_once() -> None:
    from app.core import mailboxes as mbx
    async with AsyncSessionLocal() as db:
        boxes = [{"host": b.host, "port": b.imap_port, "user": b.username, "password": mbx.password_of(b), "id": b.id}
                 for b in await mbx.active(db, "tickets")]
    emails = []
    for box in boxes:
        emails += [dict(e, box_id=box["id"]) for e in await asyncio.to_thread(_fetch_emails_sync, box)]
    if not emails:
        return
    async with AsyncSessionLocal() as db:
        for e in emails:
            try:
                done = await _process_email(db, e['subject'], e['sender'], e['body'], e.get('calendar'), e.get('auto', False),
                                            e.get('message_id'), _other_domains(e['raw']))
            except Exception as exc:
                log.error("Error processing email: %s", exc)
                await db.rollback()
                done = None
            try:          # TASK-047.30 : tous les courriels de support@ sont gardés (Courriels), reliés à leur ticket s'il y en a un
                await keep_mail(db, e['box_id'], e['raw'], *(done or (None,)))
            except Exception as exc:
                log.error("Courriel de support@ pas gardé : %s", exc)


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
