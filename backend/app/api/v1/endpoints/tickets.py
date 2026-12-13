import uuid
import asyncio
import math
import logging
from datetime import date, datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from pydantic import BaseModel
from app.core import clock
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.models.ticket import Ticket, TicketContact, TicketMessage, TicketAttachment, TicketTimePeriod, TicketTimeAdjustment
from app.core import ticket_attachments
from app.core.numbering import assign_ticket_number
from app.models.company import Company
from app.models.contact import Contact
from app.models.contact_company import ContactCompany
from app.models.user import User
from app.models.invoice import Invoice, InvoiceLine
from app.models.catalogue import CatalogueItem
from app.core.email import send_ticket_summary_email, send_ticket_open_email
from app.core.config import settings
from app.core.tracking import get_open_stats
from app.api.v1.endpoints.settings import get_setting, payment_terms_days
from app.api.v1.endpoints.contacts import office_phone_of

router = APIRouter()

PRIORITIES = ["faible", "normal", "urgent", "critique"]
STATUSES   = ["ouvert", "en_cours", "en_attente", "en_attente_client", "facture", "ferme"]


# ── Schemas ──────────────────────────────────────────────────────────────────
# TASK-006.5 etape 1 (2026-10-17) : le ticket = une conversation libre (messages + images, horodates) et UN seul
# temps. Ce temps = somme des periodes de chrono (heures ecrites par le serveur) + corrections tracees (clic sur
# le chrono). Plus de « saisies de temps » : un message ne porte jamais de duree.

class AttachmentOut(BaseModel):
    id: uuid.UUID
    original_name: str | None
    media_type: str
    size: int

class MessageOut(BaseModel):
    id: uuid.UUID
    author_kind: str
    user_id: uuid.UUID | None
    author_name: str | None
    body: str
    created_at: datetime
    updated_at: datetime
    attachments: list[AttachmentOut]
    client_text_state: str | None = None     # TASK-006.25
    client_text_ai: str | None = None
    client_text: str | None = None           # TASK-006.40 : corrigé dans l'aperçu

class AdjustmentOut(BaseModel):
    id: uuid.UUID
    kind: str
    user_name: str | None
    before_seconds: int
    after_seconds: int
    delta_seconds: int
    reason: str | None
    created_at: datetime

class PeriodOut(BaseModel):
    id: uuid.UUID
    user_name: str | None
    started_at: datetime
    ended_at: datetime | None
    stop_source: str | None
    kind: str = "travail"   # TASK-006.58 : « pr » = relations publiques (non facturable)

class TicketContactOut(BaseModel):
    """TASK-015.21 : une personne du ticket (principale ou qui suit) -- ses numeros lus a leur seule source."""
    id: uuid.UUID
    name: str
    email: str | None = None
    phone: str | None = None
    extension: str | None = None
    mobile: str | None = None
    is_primary: bool = False

class RdvOut(BaseModel):
    """TASK-015.21 : un RDV du ticket (plusieurs par ticket), avec son contact."""
    id: uuid.UUID
    kind: str
    status: str
    title: str | None
    start: datetime
    end: datetime
    minutes: int
    location: str | None
    description: str | None
    contact_id: uuid.UUID | None
    contact_name: str | None
    contact_has_email: bool = False
    calendar_id: str | None
    event_id: str | None

class TicketOut(BaseModel):
    id: uuid.UUID
    number: str
    company_id: uuid.UUID
    company_name: str
    contact_id: uuid.UUID | None
    contact_name: str | None
    contact_email: str | None
    # Carte « Joindre » (2026-11-20) : numéros lus à leur seule source (téléphone bureau du contact = lien vers sa
    # compagnie, TASK-003.8) ; jamais copiés dans le ticket
    company_phone: str | None = None
    contact_phone: str | None = None
    contact_extension: str | None = None
    contact_mobile: str | None = None
    assigned_to_id: uuid.UUID | None
    assigned_name: str | None
    title: str
    description: str | None
    priority: str
    status: str
    invoice_id: uuid.UUID | None
    is_billable: bool
    catalogue_item_id: uuid.UUID | None
    catalogue_item_name: str | None
    created_at: datetime
    closed_at: datetime | None
    messages: list[MessageOut]
    # Chrono : worked_seconds = temps du ticket au moment de la reponse ; open_periods = chronos qui tournent
    # (tous techniciens) -- l'ecran ajoute open_periods seconde par seconde, sans lire l'horloge de l'appareil.
    worked_seconds: int
    open_periods: int
    my_running: bool
    offered_seconds: int
    invoiced_seconds: int
    billable_seconds: int
    total_minutes: int
    periods: list[PeriodOut]
    pr_mode: bool = False      # TASK-006.58 : bouton PR actif
    pr_seconds: int = 0        # temps PR du ticket (questions, prévente) : jamais facturé, pour les statistiques
    adjustments: list[AdjustmentOut]
    draft_message: str | None
    pending_summary_kind: str | None = None       # TASK-006.25 : courriel qui attend que Zéko ait fini
    pending_summary_error: str | None = None
    zeko_request: dict | None = None              # TASK-006.33 : demande que Zéko règle (core/zeko_request.py)
    support_minutes: dict | None = None           # TASK-006.44 : minutes incluses du mois de la compagnie (None = aucune)
    last_opened_at: datetime | None = None
    open_count: int = 0
    contacts: list[TicketContactOut] = []          # TASK-015.21 : principal d'abord, puis ceux qui suivent
    rdvs: list[RdvOut] = []

class TicketListItem(BaseModel):
    id: uuid.UUID
    number: str
    company_id: uuid.UUID
    company_name: str
    contact_id: uuid.UUID | None = None
    contact_name: str | None
    assigned_name: str | None
    title: str
    priority: str
    status: str
    is_billable: bool
    created_at: datetime
    total_minutes: int
    running: bool
    last_opened_at: datetime | None = None
    open_count: int = 0
    # TASK-059 : filtres du tableau de bord
    assigned_to_id: uuid.UUID | None = None
    closed_at: datetime | None = None
    last_activity_at: datetime | None = None
    to_bill_seconds: int = 0

class TicketCreate(BaseModel):
    company_id: uuid.UUID
    contact_id: uuid.UUID | None = None
    assigned_to_id: uuid.UUID | None = None
    title: str
    description: str | None = None
    priority: str = "normal"

class TicketUpdate(BaseModel):
    contact_id: uuid.UUID | None = None
    assigned_to_id: uuid.UUID | None = None
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    status: str | None = None
    is_billable: bool | None = None
    catalogue_item_id: uuid.UUID | None = None
    # Brouillon du message en cours (enregistre pendant la frappe)
    draft_message: str | None = None

class TimerStart(BaseModel):
    # Autres chronos de CE technicien qui tournent : True = les mettre en pause, False = les laisser tourner
    pause_others: bool = False

class TimeCorrection(BaseModel):
    seconds: int
    reason: str | None = None

class TimeOffer(BaseModel):
    seconds: int
    reason: str | None = None

class MessageUpdate(BaseModel):
    body: str

class SendSummaryPayload(BaseModel):
    close: bool = False
    wait_for_client: bool = False

class CreateInvoicePayload(BaseModel):
    catalogue_item_id: uuid.UUID | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _short(t: Ticket) -> str:
    # « #11000 » pour un numero sans prefixe ; avec prefixe, le numero tel quel (« T-11001 »)
    if t.number:
        return f"#{t.number}" if t.number[0].isdigit() else t.number
    return f"#{str(t.id)[:8].upper()}"


async def _get_ticket(ticket_id: uuid.UUID, db: AsyncSession) -> Ticket:
    result = await db.execute(
        select(Ticket)
        .options(
            selectinload(Ticket.company),
            selectinload(Ticket.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.company),
            selectinload(Ticket.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.office_phone_channel),
            selectinload(Ticket.followers).selectinload(TicketContact.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.company),
            selectinload(Ticket.followers).selectinload(TicketContact.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.office_phone_channel),
            # 2026-12-01 (TASK-006.51) : l'auteur d'un message est souvent LE contact du ticket -- même personne, deux chemins.
            # Ce chemin doit charger la même chose que le premier, sinon selon l'ordre de chargement ses compagnies
            # manquent et la page du ticket plante (MissingGreenlet dans _email_of).
            selectinload(Ticket.messages).selectinload(TicketMessage.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.company),
            selectinload(Ticket.messages).selectinload(TicketMessage.contact).selectinload(Contact.contact_companies).selectinload(ContactCompany.office_phone_channel),
            selectinload(Ticket.assigned_to),
            selectinload(Ticket.catalogue_item),
            selectinload(Ticket.messages).selectinload(TicketMessage.user),
            selectinload(Ticket.messages).selectinload(TicketMessage.attachments),
            selectinload(Ticket.periods).selectinload(TicketTimePeriod.user),
            selectinload(Ticket.adjustments).selectinload(TicketTimeAdjustment.user),
        )
        .where(Ticket.id == ticket_id)
        .execution_options(populate_existing=True)
    )
    t = result.scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="Ticket introuvable")
    return t


def _email_of(c: Contact | None, company_id) -> str | None:
    """Courriel de la personne pour cette compagnie (courriel du lien), sinon son courriel personnel."""
    if not c:
        return None
    for cc in c.contact_companies:
        if cc.company_id == company_id and cc.email:
            return cc.email
    return c.email


def _contact_email(t: Ticket) -> str | None:
    """Return the contact's email for this ticket's company (CC email), fallback to personal."""
    return _email_of(t.contact, t.company_id)


def _cc_emails(t: Ticket) -> list[str]:
    """TASK-015.21 : les autres contacts du ticket recoivent ses courriels en copie (sans doublon du principal)."""
    to = (_contact_email(t) or "").lower()
    out = []
    for f in t.followers:
        e = _email_of(f.contact, t.company_id)
        if e and e.lower() != to and e.lower() not in (x.lower() for x in out):
            out.append(e)
    return out


def _full(c: Contact | None) -> str | None:
    return f"{c.first_name or ''} {c.last_name or ''}".strip() if c else None


def _contacts_out(t: Ticket) -> list[TicketContactOut]:
    people = ([(t.contact, True)] if t.contact else []) + [(f.contact, False) for f in t.followers if f.contact]
    return [TicketContactOut(id=c.id, name=_full(c) or "", email=_email_of(c, t.company_id), phone=office_phone_of(c),
                             extension=c.extension, mobile=c.mobile, is_primary=p) for c, p in people]


async def _rdvs_out(db: AsyncSession, t: Ticket) -> list[RdvOut]:
    from datetime import timedelta
    from app.models.appointment import Appointment
    # 2026-11-23 : courriels de compagnie chargés d'avance — le contact d'un RDV peut ne plus être sur le ticket
    # (retiré de la liste d'envoi) ; sans ça, lecture paresseuse -> MissingGreenlet -> ticket en erreur 500
    rows = (await db.execute(select(Appointment).options(selectinload(Appointment.contact).selectinload(Contact.contact_companies))
                             .where(Appointment.ticket_id == t.id).order_by(Appointment.start_at))).scalars().all()
    return [RdvOut(id=a.id, kind=a.type, status=a.status, title=a.title, start=a.start_at,
                   end=a.start_at + timedelta(minutes=a.duration_minutes), minutes=a.duration_minutes, location=a.address,
                   description=a.description, contact_id=a.contact_id, contact_name=_full(a.contact),
                   contact_has_email=bool(_email_of(a.contact, t.company_id)) if a.contact else False,
                   calendar_id=a.google_calendar_id, event_id=a.google_event_id) for a in rows]


def _worked_seconds(t: Ticket, now: datetime | None = None) -> int:
    """Temps du ticket : periodes de chrono (celles qui tournent comptees jusqu'a maintenant) + corrections."""
    now = now or _now()
    secs = sum(int(((p.ended_at or now) - p.started_at).total_seconds()) for p in t.periods)
    secs += sum(a.delta_seconds for a in t.adjustments if a.kind == "correction")
    return max(0, secs)


def _pr_seconds(t: Ticket, now: datetime | None = None) -> int:
    """Temps PR (relations publiques : questions du client, prévente) — TASK-006.58 (Philippe, 2026-12-09 : « du temps pas
    chargeable … le ticket serait identifié comme le client a pris du temps à poser des questions »). Compté dans le
    temps du ticket, jamais dans le temps à facturer."""
    now = now or _now()
    return max(0, sum(int(((p.ended_at or now) - p.started_at).total_seconds()) for p in t.periods if p.kind == "pr"))


def _offered_seconds(t: Ticket) -> int:
    return sum(a.delta_seconds for a in t.adjustments if a.kind == "offert")


def _billable_seconds(t: Ticket, now: datetime | None = None) -> int:
    """Temps a facturer qui ne l'a pas encore ete (0 si le ticket n'est pas facturable)."""
    if not t.is_billable:
        return 0
    return max(0, _worked_seconds(t, now) - _pr_seconds(t, now) - _offered_seconds(t) - (t.invoiced_seconds or 0))


class PrIn(BaseModel):
    on: bool
    include_past: bool = False   # en activant : mettre aussi le temps déjà fait du ticket en PR


@router.post("/{ticket_id}/pr")
async def toggle_pr(ticket_id: uuid.UUID, payload: PrIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Bouton PR (TASK-006.58, Philippe 2026-12-09) : activé, le chrono continue mais le temps compte comme PR (non
    facturable) ; désactivé, le temps suivant compte pour la configuration. Les chronos qui tournent sont coupés à cet
    instant (une période se termine, une autre commence avec le bon type) : rien n'est perdu."""
    t = await _get_ticket(ticket_id, db)
    now = _now()
    kind = "pr" if payload.on else "travail"
    if payload.on and payload.include_past:
        for p in t.periods:
            p.kind = "pr"
    for p in [x for x in t.periods if x.ended_at is None and x.kind != kind]:
        p.ended_at = now
        p.stop_source = "bascule_pr"
        db.add(TicketTimePeriod(ticket_id=t.id, user_id=p.user_id, started_at=now, kind=kind))
    t.pr_mode = payload.on
    await db.commit()
    return await _reply(ticket_id, db, current_user)


def _close_open_periods(t: Ticket, source: str, user_id: uuid.UUID | None = None) -> None:
    """Arrete les chronos qui tournent sur ce ticket (d'un technicien, ou de tous)."""
    now = _now()
    for p in t.periods:
        if p.ended_at is None and (user_id is None or p.user_id == user_id):
            p.ended_at = now
            p.stop_source = source


def _build_message(m: TicketMessage, t: Ticket | None = None) -> MessageOut:
    # Philippe 2026-11-17 : la réponse du client porte son nom (pas « Client ») et sa signature n'allonge pas le fil
    # (affichage seulement : le courriel reçu reste entier dans la base)
    # TASK-015.21 : plusieurs contacts peuvent repondre -- le nom de celui qui a ecrit
    who = m.contact if m.contact_id and m.contact else (t.contact if t is not None else None)
    client = _full(who) or None
    body = m.body
    if m.author_kind == "client" and client:
        from app.core.ticket_client_text import strip_signature
        body = strip_signature(body, [client, who.first_name])
    return MessageOut(
        id=m.id, author_kind=m.author_kind, user_id=m.user_id,
        author_name=m.user.full_name if m.user else client if m.author_kind == "client" else None,
        body=body, created_at=m.created_at, updated_at=m.updated_at,
        attachments=[AttachmentOut(id=a.id, original_name=a.original_name, media_type=a.media_type, size=a.size) for a in m.attachments],
        client_text_state=m.client_text_state, client_text_ai=m.client_text_ai, client_text=m.client_text,
    )


async def _support_out(db: AsyncSession, t: Ticket) -> dict | None:
    from app.core import support_minutes
    a = await support_minutes.allowance(db, t.company_id, clock.today())
    return a.out() if a else None


async def _build_out(t: Ticket, db: AsyncSession, user: User | None = None) -> TicketOut:
    now = _now()
    worked = _worked_seconds(t, now)
    stats = await get_open_stats(db, "ticket", [t.id])
    last_opened_at, open_count = stats.get(t.id, (None, 0))
    return TicketOut(
        id=t.id, number=_short(t), company_id=t.company_id, company_name=t.company.name,
        contact_id=t.contact_id,
        contact_name=f"{t.contact.first_name} {t.contact.last_name}" if t.contact else None,
        contact_email=_contact_email(t),
        company_phone=t.company.office_phone,
        contact_phone=office_phone_of(t.contact) if t.contact else None,
        contact_extension=t.contact.extension if t.contact else None,
        contact_mobile=t.contact.mobile if t.contact else None,
        assigned_to_id=t.assigned_to_id,
        assigned_name=t.assigned_to.full_name if t.assigned_to else None,
        title=t.title, description=t.description,
        priority=t.priority, status=t.status,
        invoice_id=t.invoice_id, is_billable=t.is_billable,
        catalogue_item_id=t.catalogue_item_id,
        catalogue_item_name=t.catalogue_item.name if t.catalogue_item else None,
        created_at=t.created_at, closed_at=t.closed_at,
        messages=[_build_message(m, t) for m in t.messages],
        worked_seconds=worked,
        open_periods=sum(1 for p in t.periods if p.ended_at is None),
        my_running=bool(user) and any(p.ended_at is None and p.user_id == user.id for p in t.periods),
        offered_seconds=_offered_seconds(t), invoiced_seconds=t.invoiced_seconds or 0,
        billable_seconds=_billable_seconds(t, now),
        total_minutes=worked // 60,
        periods=[PeriodOut(id=p.id, user_name=p.user.full_name if p.user else None, started_at=p.started_at,
                           ended_at=p.ended_at, stop_source=p.stop_source, kind=p.kind or "travail") for p in t.periods],
        pr_mode=bool(t.pr_mode), pr_seconds=_pr_seconds(t, now),
        adjustments=[AdjustmentOut(id=a.id, kind=a.kind, user_name=a.user.full_name if a.user else None,
                                   before_seconds=a.before_seconds, after_seconds=a.after_seconds,
                                   delta_seconds=a.delta_seconds, reason=a.reason, created_at=a.created_at)
                     for a in t.adjustments],
        draft_message=t.draft_message,
        pending_summary_kind=t.pending_summary_kind, pending_summary_error=t.pending_summary_error,
        zeko_request=_zeko_request_out(t.zeko_request),
        support_minutes=await _support_out(db, t),
        last_opened_at=last_opened_at, open_count=open_count,
        contacts=_contacts_out(t), rdvs=await _rdvs_out(db, t),
    )


async def _reply(ticket_id: uuid.UUID, db: AsyncSession, user: User) -> TicketOut:
    return await _build_out(await _get_ticket(ticket_id, db), db, user)


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("", response_model=list[TicketListItem])
async def list_tickets(
    company_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = (
        select(Ticket)
        .options(selectinload(Ticket.company), selectinload(Ticket.contact), selectinload(Ticket.assigned_to),
                 selectinload(Ticket.periods), selectinload(Ticket.adjustments))
        .order_by(Ticket.created_at.desc())
    )
    if company_id:
        q = q.where(Ticket.company_id == company_id)
    if status:
        q = q.where(Ticket.status == status)
    if priority:
        q = q.where(Ticket.priority == priority)
    result = await db.execute(q)
    tickets = result.scalars().all()
    open_stats = await get_open_stats(db, "ticket", [t.id for t in tickets])
    last_msg = dict((await db.execute(select(TicketMessage.ticket_id, func.max(TicketMessage.created_at)).where(
        TicketMessage.ticket_id.in_([t.id for t in tickets])).group_by(TicketMessage.ticket_id))).all()) if tickets else {}
    now = _now()
    return [TicketListItem(
        assigned_to_id=t.assigned_to_id, closed_at=t.closed_at,
        last_activity_at=max(filter(None, [t.created_at, last_msg.get(t.id)])),
        to_bill_seconds=_billable_seconds(t, now) if t.status != "facture" else 0,
        id=t.id, number=_short(t), company_id=t.company_id, company_name=t.company.name, contact_id=t.contact_id,
        contact_name=f"{t.contact.first_name} {t.contact.last_name}" if t.contact else None,
        assigned_name=t.assigned_to.full_name if t.assigned_to else None,
        title=t.title, priority=t.priority, status=t.status,
        is_billable=t.is_billable,
        created_at=t.created_at,
        total_minutes=_worked_seconds(t, now) // 60,
        running=any(p.ended_at is None for p in t.periods),
        last_opened_at=open_stats.get(t.id, (None, 0))[0],
        open_count=open_stats.get(t.id, (None, 0))[1],
    ) for t in tickets]


@router.get("/dashboard")
async def tickets_dashboard(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """TASK-059 (Philippe 2026-11-14) : tableau de bord des tickets -- ouverts (par statut), non assignes, urgents,
    sans nouvelles depuis 7 jours, charge par technicien ; ce mois-ci : ouverts, fermes, temps travaille, temps a facturer."""
    now = _now()
    tz = clock.business_tz()
    m0 = datetime.combine(clock.today().replace(day=1), datetime.min.time(), tzinfo=tz)
    p0 = datetime.combine((m0.date() - timedelta(days=1)).replace(day=1), datetime.min.time(), tzinfo=tz)
    OPEN = ("ouvert", "en_cours", "en_attente", "en_attente_client")
    tickets = (await db.execute(select(Ticket).options(selectinload(Ticket.assigned_to), selectinload(Ticket.periods),
                                                       selectinload(Ticket.adjustments)))).scalars().all()
    last_msg = dict((await db.execute(select(TicketMessage.ticket_id, func.max(TicketMessage.created_at)).group_by(TicketMessage.ticket_id))).all())
    out = {"open": 0, "by_status": {s: 0 for s in OPEN}, "unassigned": 0, "urgent": 0, "stale": 0, "mine": 0, "running": 0,
           "opened_month": 0, "opened_prev": 0, "closed_month": 0, "closed_prev": 0, "worked_month_s": 0, "to_bill_s": 0, "to_bill_n": 0}
    by_tech: dict = {}
    for t in tickets:
        for p in t.periods:                              # temps travaille ce mois-ci, tous tickets
            a, b = max(p.started_at, m0), (p.ended_at or now)
            if b > a:
                out["worked_month_s"] += int((b - a).total_seconds())
        if t.created_at and t.created_at >= m0: out["opened_month"] += 1
        elif t.created_at and p0 <= t.created_at < m0: out["opened_prev"] += 1
        if t.closed_at and t.closed_at >= m0: out["closed_month"] += 1
        elif t.closed_at and p0 <= t.closed_at < m0: out["closed_prev"] += 1
        bill = _billable_seconds(t, now)
        if bill > 0 and t.status != "facture":
            out["to_bill_s"] += bill; out["to_bill_n"] += 1
        if t.status not in OPEN:
            continue
        out["open"] += 1; out["by_status"][t.status] += 1
        if any(p.ended_at is None for p in t.periods): out["running"] += 1
        if t.assigned_to_id is None: out["unassigned"] += 1
        elif t.assigned_to_id == user.id: out["mine"] += 1
        if t.priority in ("urgent", "critique"): out["urgent"] += 1
        if (now - max(filter(None, [t.created_at, last_msg.get(t.id)]))).days >= 7: out["stale"] += 1
        if t.assigned_to_id:
            k = str(t.assigned_to_id)
            by_tech.setdefault(k, {"user_id": k, "name": t.assigned_to.full_name, "n": 0})["n"] += 1
    out["by_tech"] = sorted(by_tech.values(), key=lambda x: -x["n"])
    out["me"] = str(user.id)
    return out


class ActiveTimer(BaseModel):
    ticket_id: uuid.UUID
    number: str
    title: str
    company_name: str
    started_at: datetime
    running_seconds: int        # depuis le demarrage de ce chrono (rappels « actif depuis X h Y »)
    worked_seconds: int         # temps total du ticket


async def _active_timers(db: AsyncSession, user: User) -> list[ActiveTimer]:
    rows = (await db.execute(
        select(TicketTimePeriod.ticket_id, TicketTimePeriod.started_at)
        .where(TicketTimePeriod.user_id == user.id, TicketTimePeriod.ended_at.is_(None))
        .order_by(TicketTimePeriod.started_at)
    )).all()
    out, now = [], _now()
    for ticket_id, started_at in rows:
        t = await _get_ticket(ticket_id, db)
        out.append(ActiveTimer(ticket_id=t.id, number=_short(t), title=t.title, company_name=t.company.name,
                               started_at=started_at, running_seconds=int((now - started_at).total_seconds()),
                               worked_seconds=_worked_seconds(t, now)))
    return out


@router.get("/timers/active", response_model=list[ActiveTimer])
async def my_active_timers(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Les chronos qui tournent pour le technicien connecte (fenetre « un autre ticket est actif »)."""
    return await _active_timers(db, current_user)


@router.post("/timers/heartbeat", response_model=list[ActiveTimer])
async def presence_heartbeat(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Battement d'un ecran ERPCRM ouvert (toutes les 30 s, onglet en arriere-plan compris) : tant qu'il arrive, les
    chronos du technicien continuent ; voir services/ticket_presence.py. Repond ses chronos actifs (bandeau, rappels)."""
    user = await db.get(User, current_user.id)
    user.presence_at = _now()
    from app.core.activity import touch
    await touch(db, current_user.id, "erp")      # TASK-007.6 : jours d'utilisation d'ERPCRM (tableau de bord de l'employé)
    await db.commit()
    return await _active_timers(db, current_user)


@router.post("", response_model=TicketOut, status_code=status.HTTP_201_CREATED)
async def create_ticket(payload: TicketCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    comp = await db.get(Company, payload.company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if payload.priority not in PRIORITIES:
        raise HTTPException(status_code=400, detail=f"Priorité invalide: {payload.priority}")
    t = Ticket(**payload.model_dump(), status="en_cours")
    if t.assigned_to_id is None:
        t.assigned_to_id = current_user.id      # Philippe 2026-11-20 : un nouveau ticket est à celui qui le crée
    db.add(t)
    await assign_ticket_number(db, t)
    await db.commit()
    t = await _get_ticket(t.id, db)
    out = await _build_out(t, db, current_user)
    contact_email = _contact_email(t)
    if contact_email:
        portal_url = f"http://{settings.ERPCRM_HOST}:3010/portal"
        from app.core.signature import for_user
        signature = await for_user(db, current_user.id)      # TASK-007.1
        asyncio.create_task(send_ticket_open_email(
            signature=signature,
            to_email=contact_email,
            cc=_cc_emails(t),
            ticket_id=str(t.id),
            ticket_number=t.number,
            ticket_title=t.title,
            company_name=t.company.name,
            contact_name=f"{t.contact.first_name} {t.contact.last_name}" if t.contact else None,
            priority=t.priority,
            description=t.description,
            portal_url=portal_url,
        ))
    return out


@router.get("/attachments/{attachment_id}/file")
async def attachment_file(attachment_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    att = await db.get(TicketAttachment, attachment_id)
    if not att or not ticket_attachments.path_of(att).exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    return FileResponse(ticket_attachments.path_of(att), media_type=att.media_type, filename=att.original_name or att.filename)


@router.delete("/attachments/{attachment_id}", response_model=TicketOut)
async def delete_attachment(attachment_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    att = await db.get(TicketAttachment, attachment_id)
    if not att:
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    msg = await db.get(TicketMessage, att.message_id)
    if msg and msg.body:          # TASK-006.31 : son repère dans le texte part avec lui
        msg.body = ticket_attachments.remove_marker(msg.body, att.original_name)
    await db.delete(att)
    await db.commit()
    ticket_attachments.remove(att)
    return await _reply(msg.ticket_id, db, current_user)


@router.get("/{ticket_id}", response_model=TicketOut)
async def get_ticket(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    # TASK-006.30 : le technicien qui attendait voit le ticket -> la réponse du client est vue, elle sort de sa cloche
    t = await db.get(Ticket, ticket_id)
    if t and t.client_reply_at and t.waiting_user_id == current_user.id:
        t.client_reply_at = None
        t.waiting_user_id = None
        await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.put("/{ticket_id}", response_model=TicketOut)
async def update_ticket(ticket_id: uuid.UUID, payload: TicketUpdate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    ⚠️ Fermer un ticket facturable facture automatiquement : passer status="ferme" arrete les chronos et
    declenche _generate_invoice() ; s'il y a du nouveau temps facturable, le statut final devient "facture",
    sinon le ticket reste "ferme" -- jamais bloquant.
    """
    t = await _get_ticket(ticket_id, db)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("assigned_to_id"):
        u = await db.get(User, updates["assigned_to_id"])
        if not u or u.is_active is False:
            raise HTTPException(status_code=400, detail="Utilisateur introuvable ou désactivé")
    closing = updates.get("status") == "ferme"
    if updates.get("contact_id"):          # TASK-015.21 : qui suivait le ticket et en devient le principal n'est pas en double
        for f in [f for f in t.followers if f.contact_id == updates["contact_id"]]:
            await db.delete(f)
    if updates.get("draft_message"):
        # 2026-11-23 (TASK-006.36) : brouillon identique au dernier message envoyé par cette personne = sauvegarde
        # arrivée après l'envoi (ou vieil onglet) -> ignorée, sinon le message envoyé revient dans la boîte
        last = (await db.execute(select(TicketMessage.body).where(TicketMessage.ticket_id == t.id, TicketMessage.user_id == current_user.id,
                                                                  TicketMessage.author_kind == "tech")
                                 .order_by(TicketMessage.created_at.desc()).limit(1))).scalar_one_or_none()
        norm = lambda s: (s or "").replace("\r\n", "\n").strip()
        if last is not None and norm(last) == norm(updates["draft_message"]):
            updates["draft_message"] = None
    for field, value in updates.items():
        setattr(t, field, value)
    if set(updates) - {"draft_message"}:
        t.updated_at = _now()

    if closing:
        _close_open_periods(t, "fermeture")
        await db.flush()
        await _generate_invoice(t, db)
        if not t.closed_at:
            t.closed_at = _now()
    elif updates.get("status") not in ("ferme", "facture", None):
        t.closed_at = None

    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.delete("/{ticket_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_ticket(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    t = await _get_ticket(ticket_id, db)
    atts = [a for m in t.messages for a in m.attachments]
    from app.core import conversations as convs   # TASK-055 : le son des conversations du ticket part avec lui
    from app.models.conversation import Conversation
    recs = (await db.execute(select(Conversation).where(Conversation.ticket_id == t.id))).scalars().all()
    await db.delete(t)
    await db.commit()
    for a in atts:
        ticket_attachments.remove(a)
    for c in recs:
        convs.remove_file(c)


# ── Chrono ────────────────────────────────────────────────────────────────────

@router.post("/{ticket_id}/timer/start", response_model=TicketOut)
async def start_timer(ticket_id: uuid.UUID, payload: TimerStart, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Demarre le chrono du technicien sur ce ticket (bouton Demarrer, ou debut de l'ecriture). Les autres chronos
    du technicien sont mis en pause seulement s'il l'a choisi -- jamais d'office (cahier Zeko 3.1)."""
    t = await _get_ticket(ticket_id, db)
    if t.status in ("ferme", "facture"):
        raise HTTPException(status_code=400, detail="Ticket fermé — rouvrez-le pour démarrer le chrono")
    if payload.pause_others:
        others = (await db.execute(
            select(TicketTimePeriod).where(TicketTimePeriod.user_id == current_user.id, TicketTimePeriod.ended_at.is_(None),
                                           TicketTimePeriod.ticket_id != ticket_id)
        )).scalars().all()
        for p in others:
            p.ended_at = _now()
            p.stop_source = "autre_ticket"
    if not any(p.ended_at is None and p.user_id == current_user.id for p in t.periods):
        db.add(TicketTimePeriod(ticket_id=t.id, user_id=current_user.id, started_at=_now(), kind="pr" if t.pr_mode else "travail"))
    (await db.get(User, current_user.id)).presence_at = _now()
    if t.status in ("ouvert", "en_attente", "en_attente_client"):
        t.status = "en_cours"
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.post("/{ticket_id}/timer/pause", response_model=TicketOut)
async def pause_timer(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    t = await _get_ticket(ticket_id, db)
    _close_open_periods(t, "pause", current_user.id)
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.put("/{ticket_id}/time", response_model=TicketOut)
async def correct_time(ticket_id: uuid.UUID, payload: TimeCorrection, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Clic sur le chrono : le temps du ticket devient `seconds`. L'ecart est garde (avant/apres, qui, quand, raison) ;
    un chrono qui tourne continue a partir de la nouvelle valeur."""
    if payload.seconds < 0:
        raise HTTPException(status_code=400, detail="Le temps ne peut pas être négatif")
    t = await _get_ticket(ticket_id, db)
    before = _worked_seconds(t)
    if payload.seconds == before:
        return await _build_out(t, db, current_user)
    db.add(TicketTimeAdjustment(ticket_id=t.id, user_id=current_user.id, kind="correction", before_seconds=before,
                                after_seconds=payload.seconds, delta_seconds=payload.seconds - before,
                                reason=(payload.reason or "").strip() or None))
    t.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.post("/{ticket_id}/time/offer", response_model=TicketOut)
async def offer_time(ticket_id: uuid.UUID, payload: TimeOffer, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Temps offert : retire de la facture, le temps travaille du ticket ne change pas."""
    if payload.seconds <= 0:
        raise HTTPException(status_code=400, detail="Temps offert invalide")
    t = await _get_ticket(ticket_id, db)
    before = _offered_seconds(t)
    db.add(TicketTimeAdjustment(ticket_id=t.id, user_id=current_user.id, kind="offert", before_seconds=before,
                                after_seconds=before + payload.seconds, delta_seconds=payload.seconds,
                                reason=(payload.reason or "").strip() or None))
    t.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.delete("/{ticket_id}/time/offer/{adjustment_id}", response_model=TicketOut)
async def cancel_offer(ticket_id: uuid.UUID, adjustment_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    t = await _get_ticket(ticket_id, db)
    a = next((a for a in t.adjustments if a.id == adjustment_id and a.kind == "offert"), None)
    if not a:
        raise HTTPException(status_code=404, detail="Temps offert introuvable")
    await db.delete(a)
    await db.commit()
    return await _reply(ticket_id, db, current_user)


# ── Conversation ─────────────────────────────────────────────────────────────

@router.post("/{ticket_id}/messages", response_model=TicketOut, status_code=status.HTTP_201_CREATED)
async def add_message(
    ticket_id: uuid.UUID,
    body: str = Form(""),
    files: list[UploadFile] = File(default=[]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Un message du technicien : texte libre et/ou images collees. Aucun temps attache."""
    t = await _get_ticket(ticket_id, db)
    if not body.strip() and not files:
        raise HTTPException(status_code=400, detail="Message vide")
    msg = TicketMessage(ticket_id=t.id, user_id=current_user.id, author_kind="tech", body=body.strip(),
                        client_text_state="a_faire")      # TASK-006.25 : Zéko le réécrit pour le client, en tâche de fond
    db.add(msg)
    await db.flush()
    for f in files:
        data = await f.read()
        if len(data) > ticket_attachments.MAX_BYTES:
            raise HTTPException(status_code=400, detail=f"{f.filename or 'Fichier'} : plus de 15 Mo")
        ticket_attachments.save(db, msg.id, data, f.filename, f.content_type, ticket=t, user=current_user)
    t.draft_message = None
    t.updated_at = _now()
    await db.commit()
    # 2026-11-23 (TASK-006.36) : le message est enregistré ; si l'affichage du ticket plante ensuite, l'écran doit le
    # savoir (avant : « Erreur à l'envoi » alors que le message était parti -> envoyé 4 fois)
    try:
        return await _reply(ticket_id, db, current_user)
    except Exception:
        logging.getLogger(__name__).exception("Ticket %s : message enregistré, affichage en erreur", ticket_id)
        raise HTTPException(status_code=500, detail={"saved": True, "message": "✓ Ton message est bien envoyé, ne le renvoie pas. L'affichage du ticket a eu un problème : rafraîchis la page."})


@router.put("/{ticket_id}/messages/{message_id}", response_model=TicketOut)
async def update_message(ticket_id: uuid.UUID, message_id: uuid.UUID, payload: MessageUpdate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    t = await _get_ticket(ticket_id, db)
    m = next((m for m in t.messages if m.id == message_id), None)
    if not m:
        raise HTTPException(status_code=404, detail="Message introuvable")
    m.body = payload.body.strip()
    if m.author_kind == "tech":         # TASK-006.25 : le texte pour le client est à refaire
        m.client_text, m.client_text_ai, m.client_text_state = None, None, "a_faire"
    m.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.delete("/{ticket_id}/messages/{message_id}", response_model=TicketOut)
async def delete_message(ticket_id: uuid.UUID, message_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    t = await _get_ticket(ticket_id, db)
    m = next((m for m in t.messages if m.id == message_id), None)
    if not m:
        raise HTTPException(status_code=404, detail="Message introuvable")
    atts = list(m.attachments)
    await db.delete(m)
    await db.commit()
    for a in atts:
        ticket_attachments.remove(a)
    return await _reply(ticket_id, db, current_user)


@router.post("/{ticket_id}/messages/{message_id}/split-to-new-ticket", response_model=TicketOut)
async def split_message_to_new_ticket(ticket_id: uuid.UUID, message_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Deplace une reponse client (reouverture automatique par courriel) vers un NOUVEAU ticket quand ce n'est pas
    le meme dossier. Referme le ticket original apres le deplacement.
    """
    t = await _get_ticket(ticket_id, db)
    m = next((m for m in t.messages if m.id == message_id), None)
    if not m:
        raise HTTPException(status_code=404, detail="Message introuvable")
    new_ticket = Ticket(
        company_id=t.company_id,
        contact_id=t.contact_id,
        title=(m.body[:255] or f"Suite de {t.title}"),
        description=m.body,
        priority="normal",
        status="ouvert",
    )
    db.add(new_ticket)
    await assign_ticket_number(db, new_ticket)
    await db.flush()
    m.ticket_id = new_ticket.id
    _close_open_periods(t, "fermeture")
    t.status = "ferme"
    t.closed_at = _now()
    t.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)


# ── Facturation ───────────────────────────────────────────────────────────────

def _round_billable_minutes(total_minutes: int, block_minutes: int) -> int:
    """
    Arrondi "a l'avantage" par bloc de temps (TASK facturation par categorie) :
    seuil = la moitie du bloc arrondie vers le bas (7 pour un bloc de 15 min,
    confirme explicitement par l'utilisateur ; 2 pour un bloc de 5 min, meme
    logique appliquee par symetrie -- signale a l'utilisateur, pas confirme
    chiffre par chiffre). Au-dessus du seuil -> arrondit vers le haut, au seuil ou
    en-dessous -> vers le bas.
    """
    if total_minutes <= 0:
        return 0
    threshold = block_minutes // 2
    base = (total_minutes // block_minutes) * block_minutes
    remainder = total_minutes % block_minutes
    return base + block_minutes if remainder > threshold else base


async def _rate_info(db: AsyncSession, t: Ticket) -> tuple:
    """(taux horaire, libellé, article, fonction d'arrondi en minutes) du temps de ce ticket : service du ticket avec bloc
    d'arrondi, sinon « Main d'œuvre » au taux horaire global arrondi au bloc labour_round_minutes."""
    item = await db.get(CatalogueItem, t.catalogue_item_id) if t.catalogue_item_id else None
    if item and item.time_rounding_minutes:
        return float(item.price or 0), item.name, item.id, (lambda m: _round_billable_minutes(m, item.time_rounding_minutes))
    block = int(await get_setting(db, "labour_round_minutes"))
    return (float(await get_setting(db, "hourly_rate")), (item.name if item else "Main d'œuvre"), (item.id if item else None),
            (lambda m: math.ceil(m / block) * block))


def _new_offers(t: Ticket) -> tuple[int, list[str]]:
    """Temps offert pas encore montré sur une facture du ticket (secondes) et ses raisons."""
    shown, out, reasons = t.invoiced_offered_seconds or 0, 0, []
    for adj in sorted((x for x in t.adjustments if x.kind == "offert"), key=lambda x: x.created_at):
        if shown >= adj.delta_seconds:
            shown -= adj.delta_seconds
            continue
        out += adj.delta_seconds - shown
        shown = 0
        if adj.reason:
            reasons.append(adj.reason)
    return out, reasons


async def _invoice_lines(db: AsyncSession, t: Ticket, net_secs: int, took: int, gift_secs: int, gift_reasons: list[str],
                         allow=None) -> list[dict]:
    """TASK-006.48 (Philippe 2026-12-01 : « toujours faire une facture avec les cadeaux pour que le client soit au courant
    … ce que ça m'a coûté / aurait dû lui coûter et ce que je lui donne ») : lignes de temps de la facture d'un ticket.
      1. le temps du ticket (pas encore facturé, cadeaux compris) au taux du service ;
      2. − les minutes incluses avec ses services ;
      3. − le temps offert en cadeau ;
      4. ± l'arrondi au bloc, seulement s'il change le montant.
    Le total = le temps qui reste (net − incluses), arrondi au bloc, au taux : exactement le montant d'avant ; 0 $ si
    tout est offert ou inclus. net_secs = temps à facturer avant les minutes incluses (cadeaux déjà retirés)."""
    from decimal import Decimal, ROUND_HALF_UP
    gross = net_secs + gift_secs
    if gross <= 0:
        return []
    rate, label, cat_id, rounder = await _rate_info(db, t)
    r = Decimal(str(rate))
    cents = lambda x: x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    val = lambda mins: cents(r * Decimal(mins) / 60)
    hm = lambda m: f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"
    g_min = math.ceil(gross / 60)
    rest = net_secs - took
    charged_min = rounder(math.ceil(rest / 60)) if rest > 0 else 0
    took_min = round(took / 60)
    gift_min = g_min - took_min - (math.ceil(rest / 60) if rest > 0 else 0) if gift_secs > 0 else 0
    adj_min = charged_min - (g_min - took_min - gift_min)
    lines = [{"description": f"{label} — temps du ticket : {hm(g_min)} à {rate:.0f} $/h", "qty": g_min / 60, "unit_price": rate,
              "line_total": val(g_min), "catalogue_item_id": cat_id, "kind": "temps", "minutes": g_min}]
    if took_min:
        extra = f" (reste {allow.remaining_seconds // 60} min sur {allow.minutes} jusqu'au {allow.last_day.isoformat()})" if allow else ""
        lines.append({"description": f"Temps inclus avec vos services : − {hm(took_min)}{extra}", "qty": took_min / 60, "unit_price": -rate,
                      "line_total": -val(took_min), "catalogue_item_id": None, "kind": "inclus", "minutes": took_min})
    if gift_min:
        why = f" — {'; '.join(gift_reasons)}" if gift_reasons else ""
        lines.append({"description": f"Temps offert en cadeau : − {hm(gift_min)}{why}", "qty": gift_min / 60, "unit_price": -rate,
                      "line_total": -val(gift_min), "catalogue_item_id": None, "kind": "cadeau", "minutes": gift_min})
    if adj_min:
        lines.append({"description": f"Arrondi au bloc de facturation : {'+' if adj_min > 0 else '−'} {abs(adj_min)} min", "qty": abs(adj_min) / 60,
                      "unit_price": rate if adj_min > 0 else -rate, "line_total": val(adj_min) if adj_min > 0 else -val(-adj_min),
                      "catalogue_item_id": None, "kind": "arrondi", "minutes": adj_min})
    # les cents arrondis ligne par ligne ne doivent jamais changer le total : l'écart va sur la dernière déduction
    target = val(charged_min)
    diff = target - sum(l["line_total"] for l in lines)
    if diff:
        lines[-1]["line_total"] += diff
    for l in lines:
        l["line_total"] = float(l["line_total"])
    return lines


async def _generate_invoice(t: Ticket, db: AsyncSession, catalogue_item_id: uuid.UUID | None = None) -> Invoice | None:
    """
    Cree une facture pour le temps du ticket PAS ENCORE FACTURE (TASK-006.5 : un seul temps par ticket, un seul
    service). Retourne None si rien a facturer (pas d'erreur -- ex. fermeture d'un ticket sans temps facturable).

    Service du ticket avec un bloc d'arrondi (time_rounding_minutes) -> une ligne a son prix ; sinon « Main
    d'œuvre » au taux horaire global, arrondi au bloc de labour_round_minutes. Un ticket rouvert qui accumule du
    nouveau temps fait une 2e facture distincte (invoiced_seconds retient ce qui est deja facture) ; le ticket
    pointe vers la facture la PLUS RECENTE.
    """
    comp = await db.get(Company, t.company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")

    secs = _billable_seconds(t)
    # TASK-006.44 : les minutes de support incluses du mois de la compagnie passent en premier, avant l'arrondi
    from app.core import support_minutes
    took, allow, took_row = await support_minutes.take(db, t.id, t.company_id, secs, clock.today())
    t._support_took = took
    # TASK-006.48 : toujours une facture pour un ticket facturable avec du temps, même à 0 $ (cadeau, minutes incluses)
    gift, reasons = _new_offers(t) if t.is_billable else (0, [])
    lines = await _invoice_lines(db, t, secs, took, gift, reasons, allow) if t.is_billable else []

    if not lines and not catalogue_item_id:
        return None

    # Next invoice number -- meme compteur que les factures (ne recule jamais)
    from app.core.numbering import next_document_number
    inv_number = await next_document_number(db, "invoice")

    today = clock.today()
    inv = Invoice(
        number=inv_number,
        company_id=t.company_id,
        issue_date=today,
        due_date=today + timedelta(days=await payment_terms_days(db)),
        notes=f"Ticket {_short(t)} — {t.title}",
        apply_tps=getattr(comp, 'is_taxable', True),
        apply_tvq=getattr(comp, 'tvq_applicable', True),
    )
    db.add(inv)
    await db.flush()
    from app.core.client_status import ensure_client_status
    await ensure_client_status(db, inv.company_id)      # TASK-002.21

    sort = 0
    # Ligne optionnelle : article ajoute au moment de facturer (prix fixe, qty=1)
    if catalogue_item_id:
        cat = await db.get(CatalogueItem, catalogue_item_id)
        if cat:
            db.add(InvoiceLine(
                invoice_id=inv.id, catalogue_item_id=cat.id, description=cat.name,
                qty=1.0, unit_price=float(cat.price or 0), line_total=float(cat.price or 0),
                sort_order=sort,
            ))
            sort += 1
    if took_row:
        took_row.invoice_id = inv.id
    for l in lines:
        db.add(InvoiceLine(invoice_id=inv.id, catalogue_item_id=l["catalogue_item_id"], description=l["description"],
                           qty=l["qty"], unit_price=l["unit_price"], line_total=l["line_total"], sort_order=sort))
        sort += 1
    if lines:
        t.invoiced_seconds = (t.invoiced_seconds or 0) + secs
        t.invoiced_offered_seconds = (t.invoiced_offered_seconds or 0) + gift

    await db.flush()
    await db.refresh(inv, ['lines'])
    # Meme calcul que les factures (taxe par ligne, arrondi demie vers le haut -- TASK-005.9)
    from app.api.v1.endpoints.invoices import _recalc
    _recalc(inv)

    t.invoice_id = inv.id
    t.status = "facture"
    t.closed_at = _now()
    t.updated_at = _now()
    return inv


# ── Send summary / close ──────────────────────────────────────────────────────

_MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def _quand(dt) -> str:
    """« 17 novembre 2026, 07 h 31 » (heure de l'entreprise)."""
    d = dt.astimezone(clock.business_tz())
    return f"{d.day} {_MOIS[d.month - 1]} {d.year}, {d:%H} h {d:%M}"


def summary_entries(t: Ticket, preview: bool = False) -> list[dict]:
    """TASK-006.32 : toute l'histoire montrée au client, dans l'ordre -- la demande, les messages du technicien et les
    réponses du client ; jamais les messages de Zéko (internes). Les repères des fichiers (TASK-006.31) sont retirés."""
    client = f"{t.contact.first_name} {t.contact.last_name}".strip() if t.contact else "Client"
    out = []
    if t.description and t.description.strip():
        # TASK-006.38 (2026-11-23) : la signature du client (coordonnées, mention légale) retirée de sa demande aussi
        from app.core.ticket_client_text import strip_signature
        desc = strip_signature(t.description.strip(), [client, t.contact.first_name if t.contact else ""])
        out.append({"kind": "client", "who": f"Demande de {client}", "when": _quand(t.created_at), "text": desc})
    for m in t.messages:
        if m.author_kind not in ("tech", "client"):
            continue
        text = ticket_attachments.strip_markers(m.body)
        if m.author_kind == "tech" and text:      # TASK-006.25 : le texte réécrit par Zéko et relu par le technicien
            if m.client_text_state == "vide":
                continue
            text = (m.client_text or "").strip() if m.client_text_state == "pret" else text
            if preview and m.client_text_state == "a_faire":      # TASK-006.37 : l'aperçu ne montre pas la note brute
                text = "⏳ Zéko n'a pas encore réécrit ce message pour le client."
            elif preview and m.client_text_state == "erreur":
                text = "⚠ Zéko n'a pas pu réécrire ce message : écris le texte du client dans le ticket (ou Réessayer avec Zéko)."
        if not text:
            continue
        writer = m.contact if m.contact_id and m.contact else t.contact      # TASK-015.21 : celui qui a répondu
        wname = _full(writer) or client
        who = (f"{m.user.full_name}, technicien" if m.user else "Technicien") if m.author_kind == "tech" else wname
        if m.author_kind == "client":           # sa signature n'est pas répétée dans le courriel
            from app.core.ticket_client_text import strip_signature
            text = strip_signature(text, [wname, writer.first_name if writer else ""])
        when, day = _quand(m.created_at), _quand(m.created_at).split(",")[0]
        prev = out[-1] if out else None
        # Philippe 2026-11-24 : les messages qui se suivent, de la même personne et du même jour, sous une seule date
        # TASK-006.41 (Philippe 2026-11-25) : dans l'aperçu, chaque message du technicien est repéré (data-msg) pour
        # qu'un clic dans le courriel montre ce message à droite ; le courriel envoyé n'a pas ces repères
        part = {"id": str(m.id), "text": text} if preview and m.author_kind == "tech" else None
        if prev and prev["kind"] == m.author_kind and prev["who"] == who and prev["when"].split(",")[0] == day:
            prev["text"] += "\n\n" + text
            prev["when"] = day
            if part and "parts" in prev:
                prev["parts"].append(part)
        else:
            out.append({"kind": m.author_kind, "who": who, "when": when, "text": text, **({"parts": [part]} if part else {})})
    return out


def _gifts_out(t: Ticket) -> list[dict]:
    """TASK-006.53 (Philippe 2026-12-01 : « la facture avec le cadeau part souvent aux personnes qui font la comptabilité
    au lieu de ceux qui font le ticket ; j'aimerais que le courriel de fermeture indique que du temps a été offert par le
    tech en question ») : chaque temps offert du ticket, par qui, avec sa raison."""
    out = []
    for a in sorted((x for x in t.adjustments if x.kind == "offert"), key=lambda x: x.created_at):
        m = max(1, round(a.delta_seconds / 60))
        out.append({"who": a.user.full_name if a.user else "Simple IP", "reason": a.reason,
                    "label": f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"})
    return out


def _summary_time(t: Ticket, kind: str) -> tuple[int, list[dict]]:
    """(minutes montrées, cadeaux) du courriel : « Ticket fermé » avec du temps offert = temps complet + ligne du cadeau
    (comme la facture, TASK-006.48) ; sinon temps du ticket moins le temps offert, comme avant."""
    gifts = _gifts_out(t) if kind == "ferme" else []
    work = max(0, _worked_seconds(t) - _pr_seconds(t))   # TASK-006.58 : le temps PR n'est pas montré comme du travail
    secs = work if gifts else max(0, work - _offered_seconds(t))
    return secs // 60, gifts


async def send_summary_email(t: Ticket, kind: str, db: AsyncSession, user_id, to_email: str) -> bool:
    """Le courriel du ticket au client (attente / suivi / ferme) ; aussi utilisé par Zéko (TASK-006.33).
    Temps montré au client = temps du ticket moins le temps offert ; « Ticket fermé » avec un cadeau : temps complet et
    « Temps offert par … » (TASK-006.53)."""
    from app.core.signature import for_user
    minutes, gifts = _summary_time(t, kind)
    return await send_ticket_summary_email(
        kind,
        signature=await for_user(db, user_id),      # TASK-007.1
        to_email=to_email,
        cc=_cc_emails(t),
        ticket_id=str(t.id),
        ticket_number=t.number,
        ticket_title=t.title,
        company_name=t.company.name,
        contact_name=f"{t.contact.first_name} {t.contact.last_name}" if t.contact else None,
        total_minutes=minutes, gifts=gifts,
        entries=summary_entries(t),
    )


@router.get("/{ticket_id}/client-preview")
async def client_preview(ticket_id: uuid.UUID, kind: str = Query("suivi"), db: AsyncSession = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """TASK-006.37 : aperçu du courriel au client (attente / suivi / ferme), fait avec le même gabarit que l'envoi,
    signature comprise (images en data: pour l'écran). Rien n'est envoyé."""
    import base64
    from app.core.email import render_ticket_summary, TICKET_SUMMARY_KINDS
    from app.core.signature import for_user, add_to_email
    if kind not in TICKET_SUMMARY_KINDS:
        raise HTTPException(status_code=400, detail="Type de courriel inconnu")
    t = await _get_ticket(ticket_id, db)
    subject, html = render_ticket_summary(
        kind, ticket_id=str(t.id), ticket_number=t.number, ticket_title=t.title, company_name=t.company.name,
        contact_name=f"{t.contact.first_name} {t.contact.last_name}" if t.contact else None,
        total_minutes=_summary_time(t, kind)[0], gifts=_summary_time(t, kind)[1], entries=summary_entries(t, preview=True))
    sig = await for_user(db, current_user.id)
    if sig:
        html, images = add_to_email(html, sig)
        for cid, data, sub in images:
            html = html.replace(f"cid:{cid}", f"data:image/{sub};base64,{base64.b64encode(data).decode()}")
    return {"subject": subject, "html": html, "to": _contact_email(t), "cc": _cc_emails(t)}


class ClientText(BaseModel):
    text: str


@router.put("/{ticket_id}/messages/{message_id}/client-text", response_model=TicketOut)
async def set_client_text(ticket_id: uuid.UUID, message_id: uuid.UUID, payload: ClientText, db: AsyncSession = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    """TASK-006.25 : le technicien relit / corrige le texte du client (vide = ce message n'est pas montré au client).
    Sa correction est gardée à côté de la version de Zéko : elle sert d'exemple aux prochaines réécritures."""
    from app.core import ticket_client_text
    m = await db.get(TicketMessage, message_id)
    if not m or m.ticket_id != ticket_id or m.author_kind != "tech":
        raise HTTPException(status_code=404, detail="Message introuvable")
    text = payload.text.strip()
    if text and ticket_client_text.FORBIDDEN.search(text):
        raise HTTPException(status_code=400, detail="Le texte au client ne doit parler d'aucune IA")
    m.client_text, m.client_text_state = text, ("pret" if text else "vide")
    t = await db.get(Ticket, ticket_id)
    t.pending_summary_error = None             # le courriel en attente repart (tâche de fond)
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.post("/{ticket_id}/messages/{message_id}/client-text/retry", response_model=TicketOut)
async def retry_client_text(ticket_id: uuid.UUID, message_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                            current_user: User = Depends(get_current_user)):
    """Zéko réessaie d'écrire le texte du client de ce message (après une erreur)."""
    m = await db.get(TicketMessage, message_id)
    if not m or m.ticket_id != ticket_id or m.author_kind != "tech":
        raise HTTPException(status_code=404, detail="Message introuvable")
    m.client_text, m.client_text_ai, m.client_text_state = None, None, "a_faire"
    t = await db.get(Ticket, ticket_id)
    t.pending_summary_error = None
    await db.commit()
    return await _reply(ticket_id, db, current_user)


async def apply_summary(t: Ticket, kind: str, db: AsyncSession, user_id) -> None:
    """Envoie le courriel du bouton (attente / suivi / ferme) puis change l'état ; vide la demande en attente.
    Le courriel pas parti -> RuntimeError et l'état ne change pas. Utilisé par le bouton et par la tâche de fond de Zéko
    (core/ticket_client_text.py) quand il a fini d'écrire le texte du client."""
    to = _contact_email(t)
    if not to:
        raise RuntimeError("Ce ticket n'a pas de contact avec courriel")
    if not await send_summary_email(t, kind, db, user_id, to):
        raise RuntimeError("Le courriel n'a pas pu partir — le ticket n'a pas changé d'état")
    t.pending_summary_kind = t.pending_summary_user_id = t.pending_summary_error = None
    if kind == "ferme" and t.status != "ferme":
        t.status = "ferme"
        _close_open_periods(t, "fermeture")
        await db.flush()
        inv = await _generate_invoice(t, db)  # bascule a "facture" si du temps etait a facturer
        if not t.closed_at:
            t.closed_at = _now()
        if inv:
            # TASK-006.48 (Philippe 2026-12-01 : « je vais fermer le ticket, ça va envoyer le courriel que le ticket est
            # fait et ça va envoyer la facture avec les informations et le cadeau ») : la facture part au même contact.
            # Pas partie -> le ticket est quand même fermé (le courriel « fermé » est parti), la facture reste « brouillon » et un
            # message du système le dit dans le ticket.
            from app.api.v1.endpoints.invoices import email_invoice, _get_inv
            try:
                await db.flush()
                await email_invoice(db, await _get_inv(inv.id, db), to)
            except Exception as e:
                logging.getLogger(__name__).warning("Facture %s du ticket %s pas envoyée : %s", inv.number, t.id, e)
                db.add(TicketMessage(ticket_id=t.id, user_id=None, author_kind="systeme",
                                     body=f"Ticket fermé, mais la facture {inv.number} n'est pas partie par courriel : {e}. "
                                          "Elle est restée en brouillon : l'envoyer depuis la facture."))
    elif kind == "attente":
        t.status = "en_attente_client"
        t.waiting_user_id = user_id               # TASK-006.30 : sa cloche quand le client répondra
        t.client_reply_at = None
    t.updated_at = _now()
    await db.commit()


@router.post("/{ticket_id}/send-summary", response_model=TicketOut)
async def send_summary(
    ticket_id: uuid.UUID,
    payload: SendSummaryPayload,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    t = await _get_ticket(ticket_id, db)
    if not _contact_email(t):
        raise HTTPException(status_code=400, detail="Ce ticket n'a pas de contact avec courriel")
    # TASK-006.30 : un courriel par bouton -- « En attente d'une réponse », « Envoyer le résumé », « Fermer »
    kind = "ferme" if payload.close else "attente" if payload.wait_for_client else "suivi"

    # Le chrono s'arrête au clic (pas quand le courriel part) : le temps facturé ne grossit pas pendant que Zéko écrit
    if kind == "ferme":
        _close_open_periods(t, "fermeture")
    elif kind == "attente":
        _close_open_periods(t, "attente_client", current_user.id)

    # TASK-006.25 : jamais les notes brutes du technicien. Si Zéko n'a pas fini d'écrire le texte du client, la demande
    # est gardée : sa tâche de fond enverra le courriel et changera l'état dès qu'il aura fini (un seul clic).
    from app.core import ticket_client_text
    if ticket_client_text.blocking(t.messages):
        await ticket_client_text.queue_ticket(db, t)
        t.pending_summary_kind, t.pending_summary_user_id, t.pending_summary_error = kind, current_user.id, None
        t.updated_at = _now()
        await db.commit()
        return await _reply(ticket_id, db, current_user)

    try:
        await apply_summary(t, kind, db, current_user.id)
    except RuntimeError as e:
        await db.commit()                   # le chrono arrêté reste arrêté
        raise HTTPException(status_code=502, detail=str(e))
    return await _reply(ticket_id, db, current_user)


@router.delete("/{ticket_id}/send-summary", response_model=TicketOut)
async def cancel_pending_summary(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Annule le courriel qui attend Zéko (rien n'est envoyé, l'état ne change pas)."""
    t = await _get_ticket(ticket_id, db)
    t.pending_summary_kind = t.pending_summary_user_id = t.pending_summary_error = None
    await db.commit()
    return await _reply(ticket_id, db, current_user)


# ── TASK-006.33 : Zéko règle la demande du client ───────────────────────────────

def _zeko_request_out(req: dict | None) -> dict | None:
    """Ce que l'écran montre (jamais l'identifiant de la personne)."""
    if not req:
        return None
    keep = ("etat", "source", "question", "raison", "resultat", "erreur")
    out = {k: req[k] for k in keep if req.get(k)}
    if (req.get("plan") or {}).get("changement"):
        out["changement"] = req["plan"]["changement"]
    return out


async def can_zeko_change(db, user_id) -> bool:
    from app.core import privileges as P
    return P.allows(await P.for_user_id(db, user_id), "clients", "modifier")


async def queue_zeko_request(db, t: Ticket, user_id, demande: str, source: str, objet: str | None = None, mail_id=None) -> None:
    from app.core import zeko
    if not await zeko.enabled():
        raise HTTPException(status_code=503, detail="Zéko n'est pas en marche (Administration → Intégrations)")
    if not await can_zeko_change(db, user_id):
        raise HTTPException(status_code=403, detail="Tes privilèges ne permettent pas de changer une fiche client")
    if (t.zeko_request or {}).get("etat") in ("analyse", "oui", "en_cours"):
        raise HTTPException(status_code=409, detail="Zéko règle déjà une demande sur ce ticket")
    if not demande.strip():
        raise HTTPException(status_code=422, detail="Aucune demande du client à lire")
    t.zeko_request = {"etat": "analyse", "source": source, "par": str(user_id), "demande": demande[:8000],
                      "objet": objet, "mail_id": str(mail_id) if mail_id else None,
                      "demande_le": _now().isoformat()}


@router.post("/{ticket_id}/zeko-request", response_model=TicketOut)
async def zeko_request_start(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Bouton « Zéko, règle cette demande » d'un ticket : la dernière réponse du client, sinon la demande du ticket."""
    from app.core.zeko_request import own_text
    t = await _get_ticket(ticket_id, db)
    if t.status in ("ferme", "facture"):
        raise HTTPException(status_code=409, detail="Ce ticket est fermé")
    last = next((m for m in sorted(t.messages, key=lambda m: m.created_at, reverse=True) if m.author_kind == "client"), None)
    demande = own_text(last.body) if last else own_text(t.description)
    await queue_zeko_request(db, t, current_user.id, demande, "ticket", t.title)
    await db.commit()
    return await _reply(ticket_id, db, current_user)


class ZekoRequestAnswer(BaseModel):
    action: str        # oui | non | fermer


@router.put("/{ticket_id}/zeko-request", response_model=TicketOut)
async def zeko_request_answer(ticket_id: uuid.UUID, payload: ZekoRequestAnswer, db: AsyncSession = Depends(get_db),
                              current_user: User = Depends(get_current_user)):
    """Oui à la question de Zéko (il fait le changement et ferme le ticket), Non (rien n'est changé, le ticket reste
    ouvert), ou Fermer le bandeau d'une demande terminée."""
    t = await _get_ticket(ticket_id, db)
    req = dict(t.zeko_request or {})
    etat = req.get("etat")
    if payload.action == "oui":
        if etat != "question":
            raise HTTPException(status_code=409, detail="Zéko n'attend pas de réponse sur ce ticket")
        if not await can_zeko_change(db, current_user.id):
            raise HTTPException(status_code=403, detail="Tes privilèges ne permettent pas de changer une fiche client")
        req.update(etat="oui", oui_par=str(current_user.id))
    elif payload.action == "non":
        if etat != "question":
            raise HTTPException(status_code=409, detail="Zéko n'attend pas de réponse sur ce ticket")
        req.update(etat="refuse", raison="Rien n'a été changé : le ticket reste ouvert.")
    elif payload.action == "fermer":
        if etat in ("analyse", "oui", "en_cours"):
            raise HTTPException(status_code=409, detail="Zéko est en train de régler la demande")
        req = None
    else:
        raise HTTPException(status_code=422, detail="Action inconnue")
    t.zeko_request = req
    await db.commit()
    return await _reply(ticket_id, db, current_user)


# ── Ticket → Invoice ──────────────────────────────────────────────────────────

class InvoiceRef(BaseModel):
    invoice_id: uuid.UUID
    invoice_number: str
    ticket: TicketOut


@router.get("/{ticket_id}/invoice-preview")
async def invoice_preview(ticket_id: uuid.UUID, offer_seconds: int = Query(0, ge=0), db: AsyncSession = Depends(get_db),
                          _: User = Depends(get_current_user)):
    """TASK-006.47 (Philippe 2026-12-01 : « aperçu de la facture … ajouter du temps en cadeau de façon plus éclairée ») :
    la facture que la fermeture creerait maintenant, rien n'est enregistre. offer_seconds = cadeau envisage (pas encore
    donne) : le calcul le retire comme un temps offert."""
    from decimal import Decimal, ROUND_HALF_UP
    from app.core import support_minutes
    t = await _get_ticket(ticket_id, db)
    comp = await db.get(Company, t.company_id)
    worked, offered, invoiced = _worked_seconds(t), _offered_seconds(t), t.invoiced_seconds or 0
    pr = _pr_seconds(t)
    worked = max(0, worked - pr)   # TASK-006.58 : le temps PR n'entre jamais dans la facture
    secs = max(0, worked - offered - offer_seconds - invoiced) if t.is_billable else 0
    a = await support_minutes.allowance(db, t.company_id, clock.today())
    took = min(secs, a.remaining_seconds) if a else 0
    inc_out = {**a.out(), "took_seconds": took} if a else None     # avant ce ticket (détail de la fenêtre)
    if a:
        a.used_seconds += took                                     # en mémoire seulement : la ligne dit le reste APRÈS
    gift, reasons = _new_offers(t)
    gift += min(offer_seconds, max(0, worked - offered - invoiced))
    lines = await _invoice_lines(db, t, secs, took, gift, reasons + (["cadeau envisagé"] if offer_seconds else []), a) if t.is_billable else []
    money = lambda x: Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sub = sum((money(l["line_total"]) for l in lines), Decimal("0.00"))
    tps = money(sub * Decimal("5") / 100) if getattr(comp, "is_taxable", True) else Decimal("0.00")
    tvq = money(sub * Decimal("9.975") / 100) if getattr(comp, "is_taxable", True) and getattr(comp, "tvq_applicable", True) else Decimal("0.00")
    return {
        "is_billable": t.is_billable, "closed": t.status in ("ferme", "facture"),
        "worked_seconds": worked, "offered_seconds": offered, "offer_seconds": offer_seconds, "invoiced_seconds": invoiced,
        "pr_seconds": pr,
        "to_bill_seconds": secs, "gift_seconds": gift,
        "included": inc_out,
        "lines": lines, "subtotal": float(sub), "tps": float(tps), "tvq": float(tvq), "total": float(sub + tps + tvq),
        "creates_invoice": bool(lines),
        "hourly_rate": float(await get_setting(db, "hourly_rate")),
    }


@router.post("/{ticket_id}/create-invoice", response_model=InvoiceRef, status_code=status.HTTP_201_CREATED)
async def create_invoice_from_ticket(
    ticket_id: uuid.UUID,
    payload: CreateInvoicePayload,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    t = await _get_ticket(ticket_id, db)
    _close_open_periods(t, "fermeture")
    await db.flush()
    inv = await _generate_invoice(t, db, catalogue_item_id=payload.catalogue_item_id)
    if not inv:
        took = getattr(t, "_support_took", 0)
        if took:                                    # TASK-006.44 : temps couvert par les minutes incluses -> enregistré
            await db.commit()
            raise HTTPException(status_code=400, detail=f"Tout le temps est couvert par les minutes incluses ({round(took / 60)} min) — aucune facture")
        raise HTTPException(status_code=400, detail="Aucun nouveau temps facturable ni article à inclure")
    await db.commit()
    return InvoiceRef(invoice_id=inv.id, invoice_number=inv.number, ticket=await _reply(ticket_id, db, current_user))


# ── TASK-015.21 : plusieurs contacts par ticket (Philippe 2026-11-20 : « on rajoute des contacts et chacun va pouvoir
# répondre et interagir ») -- le principal reste tickets.contact_id, les autres dans ticket_contacts ──────────────

class TicketContactIn(BaseModel):
    contact_id: uuid.UUID


@router.post("/{ticket_id}/contacts", response_model=TicketOut)
async def add_ticket_contact(ticket_id: uuid.UUID, payload: TicketContactIn, db: AsyncSession = Depends(get_db),
                             current_user: User = Depends(get_current_user)):
    from app.core.ticket_appointments import add_follower
    t = await db.get(Ticket, ticket_id)
    if not t:
        raise HTTPException(status_code=404, detail="Ticket introuvable")
    if not await db.get(Contact, payload.contact_id):
        raise HTTPException(status_code=404, detail="Contact introuvable")
    if not await add_follower(db, t, payload.contact_id):
        raise HTTPException(status_code=409, detail="Cette personne est déjà dans le ticket")
    t.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.delete("/{ticket_id}/contacts/{contact_id}", response_model=TicketOut)
async def remove_ticket_contact(ticket_id: uuid.UUID, contact_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    """Retire la personne du ticket (ses messages et ses RDV restent). Le principal retiré : le suivant le devient."""
    t = await _get_ticket(ticket_id, db)
    if t.contact_id == contact_id:
        nxt = t.followers[0] if t.followers else None
        t.contact_id = nxt.contact_id if nxt else None
        if nxt:
            await db.delete(nxt)
    else:
        f = next((f for f in t.followers if f.contact_id == contact_id), None)
        if not f:
            raise HTTPException(status_code=404, detail="Cette personne n'est pas dans le ticket")
        await db.delete(f)
    t.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)


@router.post("/{ticket_id}/contacts/{contact_id}/primary", response_model=TicketOut)
async def make_primary_contact(ticket_id: uuid.UUID, contact_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                               current_user: User = Depends(get_current_user)):
    """Cette personne devient le contact principal ; l'ancien principal continue de suivre le ticket."""
    t = await _get_ticket(ticket_id, db)
    if t.contact_id == contact_id:
        return await _reply(ticket_id, db, current_user)
    f = next((f for f in t.followers if f.contact_id == contact_id), None)
    if not f:
        raise HTTPException(status_code=404, detail="Cette personne n'est pas dans le ticket")
    old = t.contact_id
    await db.delete(f)
    await db.flush()
    t.contact_id = contact_id
    if old:
        db.add(TicketContact(ticket_id=t.id, contact_id=old))
    t.updated_at = _now()
    await db.commit()
    return await _reply(ticket_id, db, current_user)
