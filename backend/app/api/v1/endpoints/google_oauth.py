"""
Connexion Google Calendar native (TASK-026) : bouton "Connecter" dans Admin,
flux OAuth complet gere par ERPCRM lui-meme (pas de copie manuelle de refresh
token via OAuth Playground). Le refresh token est stocke chiffre en base.
"""
import secrets
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.config import settings
from app.core.crypto import encrypt
from app.core.google_calendar import is_configured, list_events, create_event, update_event, delete_event, REFRESH_TOKEN_KEY
from app.models.app_settings import AppSetting
from app.models.ticket import Ticket
from app.models.contact import Contact
from app.models.company import Company
from app.core.email import send_rdv_confirmation_email
from app.api.v1.endpoints.auth import get_current_user
from app.models.user import User

router = APIRouter()

_SCOPES = "https://www.googleapis.com/auth/calendar.events https://www.googleapis.com/auth/calendar.freebusy https://www.googleapis.com/auth/calendar.readonly"
_STATE_KEY = "google_oauth_state"
_LOCAL_TZ = ZoneInfo("America/Montreal")


def _redirect_uri() -> str:
    return f"{settings.PUBLIC_BASE_URL}/api/v1/google-calendar/callback"


async def _get_setting(db: AsyncSession, key: str) -> str | None:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    row = result.scalar_one_or_none()
    return row.value if row else None


async def _set_setting(db: AsyncSession, key: str, value: str):
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    row = result.scalar_one_or_none()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    await db.commit()


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return {
        "connected": await is_configured(db),
        "client_configured": bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
    }


@router.get("/connect")
async def connect(db: AsyncSession = Depends(get_db)):
    if not (settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET):
        raise HTTPException(status_code=400, detail="GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET non configures dans .env")
    state = secrets.token_urlsafe(24)
    await _set_setting(db, _STATE_KEY, state)
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": _redirect_uri(),
        "response_type": "code",
        "scope": _SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))


@router.get("/callback")
async def callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    if error:
        return RedirectResponse(f"{settings.PUBLIC_BASE_URL}/admin?google_calendar=error")

    saved_state = await _get_setting(db, _STATE_KEY)
    if not state or not saved_state or state != saved_state:
        return RedirectResponse(f"{settings.PUBLIC_BASE_URL}/admin?google_calendar=csrf")

    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post("https://oauth2.googleapis.com/token", data={
            "code": code,
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri": _redirect_uri(),
            "grant_type": "authorization_code",
        })
    data = r.json()
    refresh_token = data.get("refresh_token")
    if not refresh_token:
        return RedirectResponse(f"{settings.PUBLIC_BASE_URL}/admin?google_calendar=no_refresh_token")

    await _set_setting(db, REFRESH_TOKEN_KEY, encrypt(refresh_token))
    return RedirectResponse(f"{settings.PUBLIC_BASE_URL}/admin?google_calendar=connected")


@router.post("/disconnect")
async def disconnect(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _set_setting(db, REFRESH_TOKEN_KEY, "")
    return {"ok": True}


@router.get("/events")
async def events(
    start: datetime = Query(...),
    end: datetime = Query(...),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Evenements de tous les calendriers Google accessibles (perso + agenda@simpleip.tel)
    dans la plage donnee -- pour la vue Agenda fusionnee d'ERPCRM (TASK-026.3)."""
    return await list_events(db, start, end)


class EventCreate(BaseModel):
    title: str
    description: str | None = None
    location: str | None = None
    start: datetime
    end: datetime
    company_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    send_confirmation: bool = False
    personal: bool = False      # « Perso (sans client) » : seul evenement sans ticket (TASK-015.19)
    # TASK-015.21 : RDV pris DANS un ticket -> il s'ajoute a ce ticket (pas de nouveau ticket) ; contact_id = la personne
    # du RDV (ajoutee aux contacts du ticket si elle n'y est pas)
    ticket_id: uuid.UUID | None = None
    kind: str | None = None     # rdv | appel | distance (sinon devine du titre)


class EventUpdate(BaseModel):
    calendar_id: str
    event_id: str
    title: str
    description: str | None = None
    location: str | None = None
    start: datetime
    end: datetime
    send_update: bool = False           # « Rendez-vous déplacé » au client (Philippe 2026-11-18)
    old_start: datetime | None = None   # date avant le changement, pour l'ecrire dans le courriel


class EventDelete(BaseModel):
    calendar_id: str
    event_id: str


async def _resolve_company_id(db: AsyncSession, company_id: uuid.UUID | None, contact_id: uuid.UUID | None) -> uuid.UUID | None:
    """Meme resolution que contacts.py : si aucune compagnie n'est fournie mais
    qu'un contact l'est, prend sa compagnie principale (is_primary), sinon la
    premiere compagnie active liee."""
    if company_id:
        return company_id
    if not contact_id:
        return None
    contact = await db.get(Contact, contact_id, options=[selectinload(Contact.contact_companies)])
    if not contact:
        return None
    active = [cc for cc in contact.contact_companies if cc.is_active]
    chosen = next((cc for cc in active if cc.is_primary), None) or (active[0] if active else None)
    return chosen.company_id if chosen else None


@router.post("/events")
async def create_google_event(payload: EventCreate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import ticket_appointments as ta
    from app.models.appointment import Appointment
    # TASK-015.21 : pris dans un ticket -> ce ticket continue (plusieurs RDV), sa compagnie
    ticket = None
    if payload.ticket_id:
        ticket = await db.get(Ticket, payload.ticket_id)
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket introuvable")
    # Toute interaction avec un client passe par un ticket (TASK-015.19, Philippe 2026-10-23) : un RDV ou un appel
    # a donc toujours un client ; seul un evenement « Perso » n'en a pas -- verifie AVANT de creer l'evenement Google
    if ticket:
        resolved_company_id = ticket.company_id
    else:
        resolved_company_id = None if payload.personal else await _resolve_company_id(db, payload.company_id, payload.contact_id)
    if not ticket and not payload.personal and not resolved_company_id:
        raise HTTPException(status_code=400, detail="Choisis la compagnie ou le contact : un RDV ou un appel crée toujours un ticket.")
    if payload.contact_id and not await db.get(Contact, payload.contact_id):
        raise HTTPException(status_code=404, detail="Contact introuvable")
    event_id = await create_event(db, payload.title, payload.description or "", payload.location, payload.start, payload.end)
    if not event_id:
        raise HTTPException(status_code=400, detail="Échec de la création — Google Calendar est-il bien connecté ?")

    ticket_id = None
    appt = None
    sent = None

    if resolved_company_id:
        local_start = payload.start.astimezone(_LOCAL_TZ)
        if ticket is None:
            # RDV -> Ticket automatique (TASK-015.15) : un ticket est le seul
            # enregistrement du travail fait avec un client, plus une Task
            # separee comme avant (TASK-026.5, superseded). Cree directement
            # (pas via POST /v1/tickets) pour ne pas declencher le courriel
            # "ticket ouvert" -- un RDV n'est pas encore du travail effectue.
            ticket = Ticket(
                title=payload.title,
                description=payload.description,
                company_id=resolved_company_id,
                contact_id=payload.contact_id,
                priority="normal",
                status="en_cours",
            )
            db.add(ticket)
            from app.core.numbering import assign_ticket_number
            await assign_ticket_number(db, ticket)
            await db.flush()
        elif payload.contact_id:
            await ta.add_follower(db, ticket, payload.contact_id)     # Victor suit maintenant le ticket
        contact_id = payload.contact_id or ticket.contact_id
        appt = Appointment(type=ta.kind_of(payload.title, payload.kind), status="confirme", start_at=payload.start,
                           duration_minutes=int((payload.end - payload.start).total_seconds() // 60),
                           address=payload.location, description=payload.description, contact_id=contact_id,
                           company_id=resolved_company_id, google_event_id=event_id, google_calendar_id="primary",
                           ticket_id=ticket.id, title=payload.title)
        db.add(appt)
        await db.flush()
        await ta.refresh_rdv_start(db, ticket.id)       # TASK-047.12 : la cloche l'ignore jusqu'à l'heure du RDV
        ticket_id = ticket.id

        if payload.send_confirmation and contact_id:
            contact = await db.get(Contact, contact_id)
            sent = False
            if contact and contact.email:
                duration_label = _duration_label(payload.start, payload.end)
                sent = await send_rdv_confirmation_email(
                    to_email=contact.email,
                    appointment_id=str(appt.id),
                    label=payload.title,
                    date_label=local_start.strftime("%Y-%m-%d"),
                    time=local_start.strftime("%H:%M"),
                    duration_label=duration_label,
                    address=payload.location,
                    description=payload.description or "",
                    attendee_name=f"{contact.first_name} {contact.last_name}".strip(),
                    start_utc=payload.start,
                    end_utc=payload.end,
                )

        await db.commit()

    return {"id": event_id, "calendar_id": "primary", "ticket_id": str(ticket_id) if ticket_id else None,
            "appointment_id": str(appt.id) if appt else None, "sent": sent}


def _duration_label(start: datetime, end: datetime) -> str:
    total = int((end - start).total_seconds() // 60)
    # RDV de plusieurs jours (2026-12-10) : N jours = 8 h par jour à partir de l'heure choisie -> (N-1) x 24 h + 8 h
    if total >= 24 * 60 and (total - 480) % 1440 == 0:
        n = (total - 480) // 1440 + 1
        return f"{n} jours"
    h, m = divmod(total, 60)
    return f"{h}h" if m == 0 else f"{h}h{m:02d}" if h else f"{m} min"


class EventLink(BaseModel):
    calendar_id: str
    event_id: str
    title: str
    description: str | None = None
    company_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    ticket_id: uuid.UUID | None = None      # TASK-015.21 : relier a un ticket existant plutot qu'en creer un


@router.post("/events/link")
async def link_google_event(payload: EventLink, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-026.8 : RDV deja dans l'agenda (ecrit directement dans Google) relie a un client -- cree son ticket, comme
    un RDV cree ici. Sert aussi a Zeko pour savoir quel RDV appartient a quel client."""
    from app.core import ticket_appointments as ta
    from app.models.appointment import Appointment
    existing = await ta.by_event(db, payload.event_id, payload.calendar_id)
    if existing and existing.ticket_id:
        raise HTTPException(status_code=409, detail="Ce RDV est déjà lié à un client")
    if payload.ticket_id:
        ticket = await db.get(Ticket, payload.ticket_id)
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket introuvable")
        if payload.contact_id:
            await ta.add_follower(db, ticket, payload.contact_id)
        company_id = ticket.company_id
    else:
        company_id = await _resolve_company_id(db, payload.company_id, payload.contact_id)
        if not company_id:
            raise HTTPException(status_code=400, detail="Choisis la compagnie ou le contact")
        ticket = Ticket(title=payload.title, description=payload.description, company_id=company_id, contact_id=payload.contact_id,
                        priority="normal", status="en_cours")
        db.add(ticket)
        from app.core.numbering import assign_ticket_number
        await assign_ticket_number(db, ticket)
        await db.flush()
    # l'heure : relue de Google (le RDV y est deja)
    from app.core.google_calendar import list_events
    from datetime import timedelta, timezone as _tz
    now = datetime.now(_tz.utc)
    ev = next((e for e in await list_events(db, now - timedelta(days=60), now + timedelta(days=400)) if e.get("id") == payload.event_id), None)
    start = datetime.fromisoformat(ev["start"]) if ev and "T" in ev["start"] else now
    end = datetime.fromisoformat(ev["end"]) if ev and "T" in ev["end"] else start + timedelta(hours=1)
    appt = existing or Appointment(type=ta.kind_of(payload.title), status="confirme", google_event_id=payload.event_id)
    appt.start_at, appt.duration_minutes = start, max(1, int((end - start).total_seconds() // 60))
    appt.google_calendar_id, appt.ticket_id, appt.title = payload.calendar_id, ticket.id, payload.title
    appt.contact_id = payload.contact_id or ticket.contact_id
    appt.company_id = company_id
    if ev:
        appt.address = ev.get("location") or appt.address
    if not existing:
        db.add(appt)
    await db.flush()
    await ta.refresh_rdv_start(db, ticket.id)
    await db.commit()
    company = await db.get(Company, company_id)
    return {"id": str(ticket.id), "number": ticket.number, "title": ticket.title, "company_name": company.name if company else "",
            "status": ticket.status}


@router.get("/events/{event_id}/ticket")
async def get_event_ticket(event_id: str, calendar_id: str = Query("primary"), db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Retrouve le ticket auto-cree pour un RDV donne (TASK-015.15) -- pour
    afficher le lien 'Ticket lie' en consultant un RDV existant."""
    from app.core import ticket_appointments as ta
    appt = await ta.by_event(db, event_id, calendar_id)
    if not appt or not appt.ticket_id:
        return None
    ticket = (await db.execute(select(Ticket).options(selectinload(Ticket.company)).where(Ticket.id == appt.ticket_id))).scalars().first()
    if not ticket:
        return None
    # le contact DU RDV (Victor), pas forcement celui du ticket
    contact = await db.get(Contact, appt.contact_id or ticket.contact_id) if (appt.contact_id or ticket.contact_id) else None
    return {"id": str(ticket.id), "number": ticket.number, "title": ticket.title, "company_name": ticket.company.name,
            "status": ticket.status, "appointment_id": str(appt.id),
            # pour offrir « envoyer le changement au client » quand on deplace le RDV
            "contact_name": f"{contact.first_name} {contact.last_name}".strip() if contact else None,
            "contact_has_email": bool(contact and contact.email)}


@router.put("/events")
async def update_google_event(payload: EventUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await update_event(db, payload.calendar_id, payload.event_id, payload.title, payload.description or "", payload.location, payload.start, payload.end)
    if not result:
        raise HTTPException(status_code=400, detail="Échec de la modification")

    from app.core import ticket_appointments as ta
    appt = await ta.by_event(db, payload.event_id, payload.calendar_id)
    ticket = await db.get(Ticket, appt.ticket_id) if appt and appt.ticket_id else None
    sent = None
    if appt:
        old_start = payload.old_start or appt.start_at
        # Le ticket cree par ce RDV (TASK-015.15) garde le titre du RDV corrige apres coup ; un ticket qui a plusieurs RDV
        # (TASK-015.21) garde le sien
        if ticket and ticket.title == appt.title:
            ticket.title = payload.title
            ticket.description = payload.description
        appt.title, appt.description, appt.address = payload.title, payload.description, payload.location
        appt.start_at = payload.start
        appt.duration_minutes = int((payload.end - payload.start).total_seconds() // 60)
        appt.status = "confirme"
        await db.flush()
        if ticket:
            await ta.refresh_rdv_start(db, ticket.id)       # TASK-047.12
        await db.commit()
        if payload.send_update:
            cid = appt.contact_id or (ticket.contact_id if ticket else None)
            contact = await db.get(Contact, cid) if cid else None
            sent = False
            if contact and contact.email:
                local_start = payload.start.astimezone(_LOCAL_TZ)
                old_label = old_start.astimezone(_LOCAL_TZ).strftime("%Y-%m-%d à %H:%M") if old_start else None
                sent = await send_rdv_confirmation_email(
                    to_email=contact.email,
                    # meme UID que l'invitation envoyee (la migration a garde l'id du ticket pour les anciens RDV)
                    appointment_id=str(appt.id),
                    label=payload.title,
                    date_label=local_start.strftime("%Y-%m-%d"),
                    time=local_start.strftime("%H:%M"),
                    duration_label=_duration_label(payload.start, payload.end),
                    address=payload.location,
                    description=payload.description or "",
                    attendee_name=f"{contact.first_name} {contact.last_name}".strip(),
                    start_utc=payload.start,
                    end_utc=payload.end,
                    moved=True,
                    old_label=old_label,
                )

    return {"ok": True, "sent": sent}


@router.delete("/events")
async def delete_google_event(payload: EventDelete, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    ok = await delete_event(db, payload.calendar_id, payload.event_id)
    if not ok:
        raise HTTPException(status_code=400, detail="Échec de la suppression")
    # TASK-015.21 : le RDV reste dans le ticket comme « Annulé » (trace), la cloche suit le RDV suivant
    from app.core import ticket_appointments as ta
    appt = await ta.by_event(db, payload.event_id, payload.calendar_id)
    if appt:
        appt.status = "annule"
        await db.flush()
        if appt.ticket_id:
            await ta.refresh_rdv_start(db, appt.ticket_id)
        await db.commit()
    return {"ok": True}
