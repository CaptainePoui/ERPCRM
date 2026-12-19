"""API de l'app mobile (TASK-064) : connexion du téléphone, clients (consultation), tickets, adresses et itinéraires.
Déplacements, reçus, dépenses et administration : mobile_expenses.py. Voir DECISIONS_APP_MOBILE.md."""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.endpoints.auth import get_current_user
from app.core import mobile_perms as perms
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.models.address import Address
from app.models.communication import ChannelType, CommunicationChannel
from app.models.company import Company
from app.models.company_site import CompanySite
from app.models.contact import Contact
from app.models.contact_company import ContactCompany, ContactCompanyFunction
from app.models.mobile import (EmployeeExpense, KmRateCra, MobilePrivacyConsent, MobileSession, MobileTrip,
                               TicketAssignee)
from app.models.ticket import Ticket, TicketMessage
from app.models.user import User

router = APIRouter()

ACCESS_MINUTES = 60
REFRESH_DAYS = 90
PRIVACY_VERSION = 2          # 2 : véhicule de compagnie (registre, odomètre), D34, 2026-12-10
STALE_TRIP_HOURS = 12
OPEN_STATUSES = ("ouvert", "en_cours", "en_attente", "en_attente_client")
STATUS_LABELS = {"ouvert": "Ouvert", "en_cours": "En cours", "en_attente": "En attente",
                 "en_attente_client": "En attente du client", "facture": "Facturé", "ferme": "Fermé"}
PRIORITY_ORDER = {"critique": 0, "urgent": 1, "normal": 2, "faible": 3}


def _now():
    return datetime.now(timezone.utc)


def _hash(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def _digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


# ---------------------------------------------------------------- connexion

class LoginIn(BaseModel):
    email: str
    password: str
    device: str | None = None


class RefreshIn(BaseModel):
    refresh_token: str


def _user_out(u: User) -> dict:
    return {"id": str(u.id), "full_name": u.full_name, "email": u.email, "role": u.role.value, "is_admin": perms.is_admin(u)}


async def _issue(db: AsyncSession, user: User, device: str | None) -> dict:
    raw = secrets.token_urlsafe(48)
    db.add(MobileSession(user_id=user.id, token_hash=_hash(raw), device=(device or "")[:255] or None,
                         expires_at=_now() + timedelta(days=REFRESH_DAYS), last_used_at=_now()))
    await db.commit()
    return {"access_token": create_access_token({"sub": str(user.id), "role": user.role.value, "mob": 1}, ACCESS_MINUTES),
            "refresh_token": raw, "expires_in": ACCESS_MINUTES * 60, "user": _user_out(user)}


@router.post("/auth/login")
async def mobile_login(payload: LoginIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Même vérification que la connexion web (mot de passe, blocage après de mauvais essais), puis une session du téléphone."""
    from app.api.v1.endpoints.auth import login as web_login
    from app.schemas.auth import LoginRequest
    from pydantic import ValidationError
    try:
        req = LoginRequest(email=payload.email.strip(), password=payload.password, remember_me=False)
    except ValidationError:
        raise HTTPException(status_code=401, detail="Identifiants invalides")
    res = await web_login(req, db)
    user = await db.get(User, uuid.UUID(res.user_id))
    return await _issue(db, user, payload.device or request.headers.get("user-agent"))


@router.post("/auth/refresh")
async def mobile_refresh(payload: RefreshIn, db: AsyncSession = Depends(get_db)):
    """Renouvelle la session (le jeton de renouvellement change à chaque usage ; l'ancien ne sert plus)."""
    s = (await db.execute(select(MobileSession).where(MobileSession.token_hash == _hash(payload.refresh_token)))).scalar_one_or_none()
    if not s or s.revoked_at or s.expires_at < _now():
        raise HTTPException(status_code=401, detail="Session expirée : reconnecte-toi")
    user = await db.get(User, s.user_id)
    if not user or not user.is_active or user.banned_at:
        raise HTTPException(status_code=401, detail="Compte désactivé")
    s.revoked_at = _now()
    return await _issue(db, user, s.device)


@router.post("/auth/logout")
async def mobile_logout(payload: RefreshIn, db: AsyncSession = Depends(get_db)):
    s = (await db.execute(select(MobileSession).where(MobileSession.token_hash == _hash(payload.refresh_token)))).scalar_one_or_none()
    if s and not s.revoked_at:
        s.revoked_at = _now()
        await db.commit()
    return {"ok": True}


@router.get("/me")
async def mobile_me(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    consent = (await db.execute(select(MobilePrivacyConsent).where(MobilePrivacyConsent.user_id == user.id,
                                                                    MobilePrivacyConsent.version == PRIVACY_VERSION))).scalar_one_or_none()
    trips = (await db.execute(select(MobileTrip).where(MobileTrip.user_id == user.id, MobileTrip.status == "en_cours")
                              .order_by(MobileTrip.started_at))).scalars().all()
    stale = [t for t in trips if t.started_at < _now() - timedelta(hours=STALE_TRIP_HOURS)]
    alerts = []
    if perms.is_admin(user):
        from app.core import clock
        year = clock.today().year
        from app.core.mobile_cra_sync import get_state
        sync = await get_state(db) or {}
        if sync and not sync.get("ok"):          # lecture automatique en échec (D32) : l'admin entre le taux à la main
            alerts.append({"kind": "taux_arc_auto", "year": year,
                           "message": f"Lecture automatique du taux ARC en échec le {sync.get('date')} ({sync.get('error')}) : "
                                      "entre le taux à la main"})
        elif not await db.get(KmRateCra, year) and not sync:
            alerts.append({"kind": "taux_arc", "year": year, "message": f"Entrez le taux ARC de {year}"})
    from app.core.mobile_vehicles import odometer_due, vehicle_of        # D34 : véhicule de compagnie
    v = await vehicle_of(db, user.id)
    if v and await odometer_due(db, v):
        alerts.append({"kind": "odometre", "message": f"Entre l'odomètre de {v.name} pour ce mois-ci", "path": "/m/vehicule"})
    from app.core import privileges                       # TASK-064.2 : textos de l'app = même privilège que l'ERP (Courriels)
    can_sms = privileges.allows(await privileges.for_user_id(db, user.id), "courriels")
    return {"user": _user_out(user), "privacy_accepted": bool(consent), "privacy_version": PRIVACY_VERSION, "sms": can_sms,
            "vehicle": {"id": str(v.id), "name": v.name, "plate": v.plate} if v else None,
            "open_trip": _trip_brief(trips[-1]) if trips else None,
            "stale_trips": [_trip_brief(t) for t in stale], "alerts": alerts,
            "map_style_url": settings.MAP_STYLE_URL, "map_style_dark_url": settings.MAP_STYLE_DARK_URL}


@router.post("/consent")
async def mobile_consent(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    exists_ = (await db.execute(select(MobilePrivacyConsent).where(MobilePrivacyConsent.user_id == user.id,
                                                                    MobilePrivacyConsent.version == PRIVACY_VERSION))).scalar_one_or_none()
    if not exists_:
        db.add(MobilePrivacyConsent(user_id=user.id, version=PRIVACY_VERSION))
        await db.commit()
    return {"ok": True}


def _trip_brief(t: MobileTrip) -> dict:
    return {"id": str(t.id), "client_ref": t.client_ref, "kind": t.kind, "started_at": t.started_at.isoformat(),
            "company_id": str(t.company_id) if t.company_id else None, "ticket_id": str(t.ticket_id) if t.ticket_id else None,
            "dest_label": t.dest_label, "dest_unit": t.dest_unit, "dest_lat": t.dest_lat, "dest_lon": t.dest_lon,
            "start_lat": t.start_lat, "start_lon": t.start_lon}


# ---------------------------------------------------------------- clients (consultation)

def _addr_line(a) -> str:
    """Adresse envoyée à la carte : SANS suite/bureau/local (la carte ne trouve plus rien avec, TASK-064.6)."""
    if isinstance(a, CompanySite):
        return ", ".join(x for x in (f"{a.civic_number} {a.street_name}", a.city, a.province, a.postal_code) if x)
    return ", ".join(x for x in (a.street_1, a.city, a.province, a.postal_code) if x)


def _addr_unit(a) -> str | None:
    """Suite / bureau / local : à part, montrée au technicien (fiche, ticket, écran de navigation)."""
    u = (a.unit if isinstance(a, CompanySite) else a.street_2) or ""
    return u.strip() or None


async def _company_addresses(db, company_id) -> list[dict]:
    out = []
    for s in (await db.execute(select(CompanySite).where(CompanySite.company_id == company_id, CompanySite.is_active.is_(True))
                               .order_by(CompanySite.is_primary.desc()))).scalars().all():
        out.append({"label": s.label, "address": _addr_line(s), "unit": _addr_unit(s), "primary": bool(s.is_primary)})
    for a in (await db.execute(select(Address).where(Address.entity_id == company_id, Address.is_active.is_(True))
                               .order_by(Address.is_primary.desc()))).scalars().all():
        line = _addr_line(a)
        if not any(o["address"] == line and o["unit"] == _addr_unit(a) for o in out):
            label = {"billing": "Facturation", "service": "Service", "mailing": "Postale", "911": "911"}.get(a.address_type.value, "")
            out.append({"label": label, "address": line, "unit": _addr_unit(a), "primary": bool(a.is_primary)})
    # L'adresse de service passe avant celle de facturation pour « Y aller »
    out.sort(key=lambda o: (not o["primary"], o["label"] == "Facturation"))
    return out


async def _channels(db, entity_id) -> tuple[list[dict], list[dict]]:
    phones, emails = [], []
    for c in (await db.execute(select(CommunicationChannel).where(CommunicationChannel.entity_id == entity_id,
                                                                  CommunicationChannel.is_active.is_(True))
                               .order_by(CommunicationChannel.is_primary.desc()))).scalars().all():
        label = c.label or {"phone": "Bureau", "mobile": "Cellulaire", "fax": "Télécopieur", "email": "Courriel"}[c.channel_type.value]
        if c.channel_type == ChannelType.email:
            emails.append({"label": label, "value": c.value.strip()})
        elif c.channel_type != ChannelType.fax:
            _add_unique(phones, label, c.value)
    return phones, emails


def _same_phone(a: str, b: str) -> bool:
    da, db = _digits(a)[-10:], _digits(b)[-10:]      # +1-450-… et 450-… : le même numéro
    return bool(da) and da == db


def _clean_phone(v: str) -> str:
    return (v or "").strip().lstrip("'").strip()     # apostrophe laissée par d'anciens imports (affichage seulement)


def _add_unique(lst: list, label: str, value: str | None):
    if value and not any(_same_phone(x["value"], value) or x["value"] == value for x in lst):
        lst.append({"label": label, "value": _clean_phone(value)})


@router.get("/search")
async def mobile_search(q: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Entreprises et contacts : nom, nom du contact, téléphone (chiffres) ou adresse. Résultats pendant la frappe."""
    q = (q or "").strip()
    if len(q) < 2:
        return {"companies": [], "contacts": []}
    like = f"%{q}%"
    dig = _digits(q)
    phone_conds = []
    if len(dig) >= 3:
        dl = f"%{dig}%"
        phone_conds = [func.regexp_replace(func.coalesce(Company.office_phone, ""), r"\D", "", "g").like(dl)]
    co_addr = select(Address.entity_id).where(or_(Address.street_1.ilike(like), Address.city.ilike(like), Address.postal_code.ilike(like)))
    co_site = select(CompanySite.company_id).where(or_(
        func.concat(CompanySite.civic_number, " ", CompanySite.street_name).ilike(like), CompanySite.city.ilike(like),
        CompanySite.postal_code.ilike(like)))
    co_chan = select(CommunicationChannel.entity_id).where(
        func.regexp_replace(CommunicationChannel.value, r"\D", "", "g").like(f"%{dig}%")) if len(dig) >= 3 else None
    conds = [Company.name.ilike(like), Company.id.in_(co_addr), Company.id.in_(co_site), *phone_conds]
    if co_chan is not None:
        conds.append(Company.id.in_(co_chan))
    companies = (await db.execute(select(Company).where(Company.is_active.is_(True), or_(*conds))
                                  .order_by(case((Company.name.ilike(f"{q}%"), 0), else_=1), Company.name).limit(15))).scalars().all()
    full = func.concat(Contact.first_name, " ", Contact.last_name)
    cconds = [full.ilike(like), func.concat(Contact.last_name, " ", Contact.first_name).ilike(like), Contact.email.ilike(like),
              Contact.id.in_(co_addr)]
    if len(dig) >= 3:
        for col in (Contact.phone, Contact.mobile, Contact.phone_other):
            cconds.append(func.regexp_replace(func.coalesce(col, ""), r"\D", "", "g").like(f"%{dig}%"))
        cconds.append(Contact.id.in_(co_chan))
    contacts = (await db.execute(select(Contact).where(Contact.is_active.is_(True), or_(*cconds))
                                 .options(selectinload(Contact.contact_companies).selectinload(ContactCompany.company))
                                 .order_by(Contact.first_name, Contact.last_name).limit(15))).scalars().all()
    return {
        "companies": [{"id": str(c.id), "name": c.name, "phone": c.office_phone} for c in companies],
        "contacts": [{"id": str(c.id), "name": f"{c.first_name} {c.last_name}".strip(),
                      "company": next((cc.company.name for cc in c.contact_companies if cc.is_active and cc.company), None),
                      "phone": c.mobile or c.phone} for c in contacts],
    }


async def _assignees(db, ticket_ids: list) -> dict:
    out: dict = {}
    if not ticket_ids:
        return out
    for tid, uid in (await db.execute(select(TicketAssignee.ticket_id, TicketAssignee.user_id).where(TicketAssignee.ticket_id.in_(ticket_ids)))).all():
        out.setdefault(tid, set()).add(uid)
    return out


def _visible_ticket_filter(user: User):
    """Employé : tickets non assignés ou assignés à lui (table ∪ ancien champ)."""
    if perms.is_admin(user):
        return True
    mine = or_(Ticket.assigned_to_id == user.id,
               exists().where(TicketAssignee.ticket_id == Ticket.id, TicketAssignee.user_id == user.id))
    return or_(mine, _unassigned_filter())


def _unassigned_filter():
    return and_(Ticket.assigned_to_id.is_(None), ~exists().where(TicketAssignee.ticket_id == Ticket.id))


def _ticket_brief(t: Ticket, names: dict, assignees: set) -> dict:
    return {"id": str(t.id), "number": t.number, "title": t.title, "status": t.status, "status_label": STATUS_LABELS.get(t.status, t.status),
            "priority": t.priority, "company": t.company.name if t.company else None,
            "company_id": str(t.company_id), "updated_at": t.updated_at.isoformat() if t.updated_at else None,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "assignees": [names.get(u, "?") for u in assignees]}


async def _user_names(db) -> dict:
    return {u.id: u.full_name for u in (await db.execute(select(User))).scalars().all()}


@router.get("/companies/{cid}")
async def mobile_company(cid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    c = await db.get(Company, cid)
    if not c:
        raise HTTPException(status_code=404, detail="Entreprise introuvable")
    phones, emails = await _channels(db, c.id)
    _add_unique(phones, "Bureau", c.office_phone)
    if c.billing_email and not any(e["value"] == c.billing_email for e in emails):
        emails.append({"label": "Facturation", "value": c.billing_email})
    links = (await db.execute(select(ContactCompany).where(ContactCompany.company_id == c.id, ContactCompany.is_active.is_(True))
                              .options(selectinload(ContactCompany.contact), selectinload(ContactCompany.functions).selectinload(ContactCompanyFunction.function)))).scalars().all()
    contacts = []
    for l in links:
        ct = l.contact
        if not ct or not ct.is_active:
            continue
        fn = ", ".join(f.function.name for f in l.functions if getattr(f, "function", None)) if hasattr(l, "functions") else ""
        contacts.append({"id": str(ct.id), "name": f"{ct.first_name} {ct.last_name}".strip(), "title": fn or None,
                         "phone": ct.mobile or ct.phone, "email": l.email or ct.email})
    contacts.sort(key=lambda x: x["name"].lower())
    tickets = (await db.execute(select(Ticket).where(Ticket.company_id == c.id, _visible_ticket_filter(user))
                                .options(selectinload(Ticket.company)).order_by(Ticket.updated_at.desc()).limit(30))).scalars().all()
    asg = await _assignees(db, [t.id for t in tickets])
    names = await _user_names(db)
    return {"id": str(c.id), "name": c.name, "addresses": await _company_addresses(db, c.id), "phones": phones, "emails": emails,
            "contacts": contacts,
            "tickets": [_ticket_brief(t, names, perms.assignees_of(t.assigned_to_id, asg.get(t.id, set()))) for t in tickets]}


@router.get("/contacts/{cid}")
async def mobile_contact(cid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    ct = (await db.execute(select(Contact).where(Contact.id == cid).options(
        selectinload(Contact.contact_companies).selectinload(ContactCompany.company),
        selectinload(Contact.contact_companies).selectinload(ContactCompany.functions).selectinload(ContactCompanyFunction.function)))).scalar_one_or_none()
    if not ct:
        raise HTTPException(status_code=404, detail="Contact introuvable")
    phones, emails = await _channels(db, ct.id)
    _add_unique(phones, "Cellulaire", ct.mobile)
    _add_unique(phones, "Bureau" + (f" (poste {ct.extension})" if ct.extension else ""), ct.phone)
    _add_unique(phones, "Autre", ct.phone_other)
    for e, label in ((ct.email, "Courriel"), (ct.email_other, "Autre courriel")):
        if e and not any(x["value"] == e for x in emails):
            emails.append({"label": label, "value": e})
    links = [l for l in ct.contact_companies if l.is_active and l.company]
    links.sort(key=lambda l: not l.is_primary)
    company = links[0].company if links else None
    title = None
    if links:
        title = ", ".join(f.function.name for f in links[0].functions if getattr(f, "function", None)) or None
    addresses = [{"label": a["label"], "address": a["address"], "unit": a["unit"]} for a in
                 [{"label": {"billing": "Facturation", "service": "Service", "mailing": "Postale", "911": "911"}.get(a.address_type.value, ""),
                   "address": _addr_line(a), "unit": _addr_unit(a)} for a in (await db.execute(select(Address).where(Address.entity_id == ct.id, Address.is_active.is_(True)))).scalars().all()]]
    if not addresses and company:
        addresses = await _company_addresses(db, company.id)
    return {"id": str(ct.id), "name": f"{ct.first_name} {ct.last_name}".strip(), "title": title,
            "company": {"id": str(company.id), "name": company.name} if company else None,
            "other_companies": [{"id": str(l.company.id), "name": l.company.name} for l in links[1:]],
            "phones": phones, "emails": emails, "addresses": addresses}


# ---------------------------------------------------------------- tickets

@router.get("/tickets")
async def mobile_tickets(tab: str = "mine", status: str | None = None, sort: str = "date", limit: int = 100, q: str | None = None,
                         db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """tab : mine (Mes tickets) | unassigned (Non assignés) | all (administrateur) | list (TASK-064.1 : une seule liste,
    Philippe « j'ai accès à tous mes tickets » : les siens de tout statut + les non assignés ouverts, les ouverts d'abord).
    status : un statut, « ouverts » ou vide. q : compagnie, numéro, titre ou mots dans les messages du ticket."""
    stmt = select(Ticket).options(selectinload(Ticket.company))
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Ticket.title.ilike(like), Ticket.number.ilike(like),
                              Ticket.company.has(Company.name.ilike(like)),
                              exists().where(TicketMessage.ticket_id == Ticket.id, TicketMessage.body.ilike(like))))
    if tab == "list":
        mine = or_(Ticket.assigned_to_id == user.id, exists().where(TicketAssignee.ticket_id == Ticket.id, TicketAssignee.user_id == user.id))
        stmt = stmt.where(or_(mine, and_(_unassigned_filter(), Ticket.status.in_(OPEN_STATUSES))))
        stmt = stmt.order_by(case((Ticket.status.in_(OPEN_STATUSES), 0), else_=1), Ticket.updated_at.desc())
        rows = (await db.execute(stmt.limit(min(limit, 300)))).scalars().all()
        asg = await _assignees(db, [t.id for t in rows])
        names = await _user_names(db)
        return [_ticket_brief(t, names, perms.assignees_of(t.assigned_to_id, asg.get(t.id, set()))) for t in rows]
    if tab == "unassigned":
        stmt = stmt.where(_unassigned_filter())
    elif tab == "all" and perms.is_admin(user):
        pass
    else:
        stmt = stmt.where(or_(Ticket.assigned_to_id == user.id,
                              exists().where(TicketAssignee.ticket_id == Ticket.id, TicketAssignee.user_id == user.id)))
    if status == "ouverts" or not status:
        stmt = stmt.where(Ticket.status.in_(OPEN_STATUSES))
    elif status != "tous":
        stmt = stmt.where(Ticket.status == status)
    if sort == "priority":
        stmt = stmt.order_by(case(*[(Ticket.priority == k, v) for k, v in PRIORITY_ORDER.items()], else_=9), Ticket.updated_at.desc())
    else:
        stmt = stmt.order_by(Ticket.updated_at.desc())
    rows = (await db.execute(stmt.limit(min(limit, 300)))).scalars().all()
    asg = await _assignees(db, [t.id for t in rows])
    names = await _user_names(db)
    return [_ticket_brief(t, names, perms.assignees_of(t.assigned_to_id, asg.get(t.id, set()))) for t in rows]


async def _ticket_for(db, tid: uuid.UUID, user: User) -> tuple[Ticket, set]:
    t = (await db.execute(select(Ticket).where(Ticket.id == tid).options(selectinload(Ticket.company), selectinload(Ticket.contact)))).scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="Ticket introuvable")
    asg = perms.assignees_of(t.assigned_to_id, (await _assignees(db, [t.id])).get(t.id, set()))
    if not perms.can_see_ticket(user, asg):
        raise HTTPException(status_code=403, detail="Ce ticket est assigné à un autre employé")
    return t, asg


@router.get("/tickets/{tid}")
async def mobile_ticket(tid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    t, asg = await _ticket_for(db, tid, user)
    names = await _user_names(db)
    msgs = (await db.execute(select(TicketMessage).where(TicketMessage.ticket_id == t.id).order_by(TicketMessage.created_at.desc()).limit(50))).scalars().all()
    addresses = await _company_addresses(db, t.company_id)
    ct = t.contact
    trips = (await db.execute(select(MobileTrip).where(MobileTrip.ticket_id == t.id).order_by(MobileTrip.started_at.desc()))).scalars().all()
    exps = (await db.execute(select(EmployeeExpense).where(EmployeeExpense.ticket_id == t.id).order_by(EmployeeExpense.expense_date.desc()))).scalars().all()
    if not perms.is_admin(user):      # tracés et dépenses : les siens seulement (vie privée)
        trips = [x for x in trips if x.user_id == user.id]
        exps = [x for x in exps if x.user_id == user.id]
    brief = _ticket_brief(t, names, asg)
    return {**brief, "description": t.description, "is_mine": user.id in asg, "unassigned": not asg,
            "contact": {"id": str(ct.id), "name": f"{ct.first_name} {ct.last_name}".strip(), "phone": ct.mobile or ct.phone,
                        "email": ct.email} if ct else None,
            "address": addresses[0]["address"] if addresses else None, "unit": addresses[0]["unit"] if addresses else None,
            "addresses": addresses,
            "statuses": [{"value": k, "label": v} for k, v in STATUS_LABELS.items() if k != "facture"],
            "notes": [{"id": str(m.id), "body": m.body, "author": names.get(m.user_id) if m.user_id else ("Client" if m.author_kind == "client" else m.author_kind),
                       "kind": m.author_kind, "at": m.created_at.isoformat()} for m in msgs],
            "trips": [{"id": str(x.id), "user": names.get(x.user_id), "started_at": x.started_at.isoformat(), "status": x.status,
                       "km": round((x.gps_km or 0), 1)} for x in trips],
            "expenses": [{"id": str(x.id), "user": names.get(x.user_id), "kind": x.kind, "date": x.expense_date.isoformat(),
                          "amount": float(x.amount or 0), "status": x.status, "vendor": x.vendor} for x in exps]}


class StatusIn(BaseModel):
    status: str


class NoteIn(BaseModel):
    body: str


@router.post("/tickets/{tid}/status")
async def mobile_ticket_status(tid: uuid.UUID, payload: StatusIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Même fonction que l'écran web (fermer un ticket facturable le facture, comme au bureau)."""
    from app.api.v1.endpoints.tickets import TicketUpdate, update_ticket
    if payload.status not in STATUS_LABELS or payload.status == "facture":
        raise HTTPException(status_code=400, detail="Statut inconnu")
    t, asg = await _ticket_for(db, tid, user)
    if not perms.can_edit_ticket(user, asg):
        raise HTTPException(status_code=403, detail="Ce ticket est assigné à un autre employé")
    await update_ticket(t.id, TicketUpdate(status=payload.status), db, user)
    return await mobile_ticket(tid, db, user)


@router.post("/tickets/{tid}/notes")
async def mobile_ticket_note(tid: uuid.UUID, payload: NoteIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.api.v1.endpoints.tickets import add_message
    t, asg = await _ticket_for(db, tid, user)
    if not perms.can_edit_ticket(user, asg):
        raise HTTPException(status_code=403, detail="Ce ticket est assigné à un autre employé")
    if not payload.body.strip():
        raise HTTPException(status_code=400, detail="Note vide")
    await add_message(t.id, payload.body, [], db, user)
    return await mobile_ticket(tid, db, user)


# Chrono du ticket (TASK-064 point 2 : « la possibilité de partir le chrono de ce ticket-là… même sur la route »). Mêmes
# règles que l'ERP (tickets.start_timer / pause_timer) : jamais de pause des autres chronos d'office. L'ERP arrête les
# chronos d'un technicien sans écran ouvert depuis 5 min (services/ticket_presence.py) : l'app envoie /presence.

async def _timer_state(db, tid, user) -> dict:
    from app.api.v1.endpoints.tickets import _get_ticket, _worked_seconds
    t = await _get_ticket(tid, db)
    mine = next((p for p in t.periods if p.ended_at is None and p.user_id == user.id), None)
    return {"running": bool(mine), "started_at": mine.started_at.isoformat() if mine else None, "worked_seconds": _worked_seconds(t)}


@router.get("/tickets/{tid}/timer")
async def mobile_timer(tid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await _ticket_for(db, tid, user)
    return await _timer_state(db, tid, user)


@router.post("/tickets/{tid}/timer/{action}")
async def mobile_timer_action(tid: uuid.UUID, action: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.api.v1.endpoints.tickets import TimerStart, pause_timer, start_timer
    t, asg = await _ticket_for(db, tid, user)
    if not perms.can_edit_ticket(user, asg):
        raise HTTPException(status_code=403, detail="Ce ticket est assigné à un autre employé")
    if action == "start":
        await start_timer(tid, TimerStart(pause_others=False), db, user)
    elif action == "pause":
        await pause_timer(tid, db, user)
    else:
        raise HTTPException(status_code=404, detail="Action inconnue")
    db.expire_all()
    return await _timer_state(db, tid, user)


@router.post("/opened")
async def mobile_opened(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """L'app du cellulaire vient d'être ouverte (TASK-007.6 : « le nombre de fois qu'il a pris son application »)."""
    from app.core.activity import touch
    await touch(db, user.id, "app")
    await db.commit()
    return {"ok": True}


@router.post("/presence")
async def mobile_presence(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Battement de l'app ouverte (comme l'ERP) : les chronos du technicien continuent tant qu'il arrive."""
    u = await db.get(User, user.id)
    u.presence_at = _now()
    await db.commit()
    return {"ok": True}


@router.post("/tickets/{tid}/assign-me")
async def mobile_assign_me(tid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    t, asg = await _ticket_for(db, tid, user)
    if user.id not in asg:
        db.add(TicketAssignee(ticket_id=t.id, user_id=user.id))
        if not t.assigned_to_id:          # le web (un seul assigné) le voit aussi
            t.assigned_to_id = user.id
        t.updated_at = _now()
        await db.commit()
    return await mobile_ticket(tid, db, user)


# ---------------------------------------------------------------- adresses et itinéraires

# ------------------------------------------------------------------ derniers appels, ajouter un numéro (TASK-012.5)

@router.get("/calls/recent")
async def mobile_recent_calls(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Derniers appels reçus sur MON poste (contact, compagnie, ticket en cours, factures en souffrance)."""
    from app.core.caller_card import recent_calls
    return await recent_calls(db, user.id)


@router.get("/calls/last-unknown")
async def mobile_last_unknown(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.caller_card import last_unknown
    return {"call": await last_unknown(db, user.id)}


@router.get("/contact-search")
async def mobile_contact_search(q: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.caller_card import search_contacts
    return await search_contacts(db, q)


class AddNumberIn(BaseModel):
    contact_id: uuid.UUID
    number: str
    field: str = "mobile"
    replace: bool = False


@router.post("/contacts/add-number")
async def mobile_add_number(body: AddNumberIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core.caller_card import NumberError, add_number
    try:
        r = await add_number(db, body.contact_id, body.number, body.field, user.id, body.replace)
    except NumberError as e:
        raise HTTPException(status_code=409 if "contient déjà" in str(e) else 422, detail=str(e))
    await db.commit()
    return r


class NewContactIn(BaseModel):
    first_name: str
    last_name: str = ""
    number: str
    kind: str = "mobile"                 # « mobile » = son cellulaire ; « company » = le numéro de l'entreprise
    other: str | None = None             # l'autre numéro, s'il est donné
    company_id: uuid.UUID | None = None
    allow_duplicate: bool = False


@router.post("/contacts")
async def mobile_create_contact(body: NewContactIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Nouveau contact avec le numéro de l'appel (core/caller_card.create_from_call ; doublons -> 409)."""
    from app.core.caller_card import NumberError, create_from_call
    try:
        return await create_from_call(db, user, body.first_name, body.last_name, body.number, body.kind, body.other,
                                      body.company_id, body.allow_duplicate)
    except NumberError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/geo/search")
async def mobile_geo_search(q: str, lat: float | None = None, lon: float | None = None,
                            db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Adresses des clients ERPCRM d'abord, puis adresses et commerces (Photon, Québec + Ontario)."""
    from app.core.routing import RoutingUnavailable, photon_search
    q = (q or "").strip()
    if len(q) < 3:
        return {"results": [], "error": None}
    like = f"%{q}%"
    clients = []
    for co in (await db.execute(select(Company).where(Company.is_active.is_(True), Company.name.ilike(like)).order_by(Company.name).limit(5))).scalars().all():
        addrs = await _company_addresses(db, co.id)
        if addrs:
            clients.append({"label": co.name, "detail": addrs[0]["address"], "unit": addrs[0]["unit"], "lat": None, "lon": None, "source": "client",
                            "company_id": str(co.id)})
    err, osm = None, []
    try:
        osm = await photon_search(q, lat, lon)
    except RoutingUnavailable as ex:
        err = str(ex)
    return {"results": clients + osm, "error": err}


@router.get("/geo/reverse")
async def mobile_geo_reverse(lat: float, lon: float, user: User = Depends(get_current_user)):
    """Appui long sur la carte : l'adresse de l'endroit touché. Le point touché reste la destination (l'adresse
    n'est que son nom), pour que l'épingle aille exactement où l'employé a appuyé."""
    from app.core.routing import RoutingUnavailable, photon_reverse
    try:
        f = await photon_reverse(lat, lon)
    except RoutingUnavailable as ex:
        raise HTTPException(status_code=503, detail=str(ex))
    if not f or not (f["label"] or f["detail"]):
        return {"label": "Endroit choisi sur la carte", "detail": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}
    return {**f, "lat": lat, "lon": lon}


class GeocodeIn(BaseModel):
    address: str


@router.post("/geo/geocode")
async def mobile_geocode(payload: GeocodeIn, user: User = Depends(get_current_user)):
    from app.core.routing import geocode
    pt = await geocode(payload.address)
    if not pt:
        raise HTTPException(status_code=404, detail="Adresse introuvable sur la carte")
    return {"lat": pt[0], "lon": pt[1]}


class RouteIn(BaseModel):
    from_lat: float
    from_lon: float
    to_lat: float
    to_lon: float
    heading: float | None = None     # sens de marche, envoyé au recalcul (TASK-064.3)


@router.post("/geo/route")
async def mobile_route(payload: RouteIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.api.v1.endpoints.mobile_expenses import TOLLS_KEY
    from app.api.v1.endpoints.settings import get_setting
    from app.core.routing import RoutingUnavailable, provider
    allow_tolls = (await get_setting(db, TOLLS_KEY)) == "1"      # décoché par défaut : on évite les péages (TASK-064.6)
    try:
        r = await provider().route((payload.from_lat, payload.from_lon), (payload.to_lat, payload.to_lon), payload.heading,
                                   allow_tolls=allow_tolls)
    except RoutingUnavailable as ex:
        raise HTTPException(status_code=503, detail=str(ex))
    return {"distance_m": r.distance_m, "time_s": r.time_s, "provider": r.provider, "has_toll": r.has_toll,
            "shape": [[round(a, 6), round(b, 6)] for a, b in r.shape],
            "maneuvers": [{"instruction": m.instruction, "verbal": m.verbal, "type": m.type, "distance_m": m.distance_m,
                           "time_s": m.time_s, "begin_index": m.begin_index, "street": m.street} for m in r.maneuvers]}
