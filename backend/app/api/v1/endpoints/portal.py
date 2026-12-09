import uuid
import httpx
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status, Form, File, UploadFile, Response, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from decimal import Decimal
from sqlalchemy import select, func
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.models.payment import PaymentMethod
from app.api.v1.endpoints.payments import next_payment_reference, settled_amounts
from jose import JWTError
from pydantic import BaseModel
from app.core.database import get_db
from app.core import audit, login_guard
from app.core.security import verify_password, hash_password, create_access_token, decode_token
from app.core import sipv_client, voicebox_client
from app.core.telephony_lock import acquire_telephony_lock
from app.models.portal import PortalUser
from app.models.invoice import Invoice
from app.models.ticket import Ticket
from app.models.equipment import Equipment
from app.models.contact import Contact
from app.models.company import Company
from app.api.v1.endpoints.auth import get_current_user
from app.models.user import User

router = APIRouter()
portal_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/portal/login")
portal_oauth2_optional = OAuth2PasswordBearer(tokenUrl="/api/v1/portal/login", auto_error=False)


# ── Schemas ───────────────────────────────────────────────────────────────────

class PortalLoginRequest(BaseModel):
    email: str
    password: str

class PortalTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    portal_user_id: str
    company_id: str
    full_name: str
    permissions: dict

TELEPHONY_PERM_FIELDS = [
    "can_view_own_extension", "can_edit_extension_name", "can_edit_call_forward",
    "can_edit_dnd", "can_edit_voicemail", "can_edit_call_plan", "can_view_own_cdr", "can_view_voicemail_messages",
    "can_receive_alerts", "can_manage_telephony", "can_manage_ivr", "can_manage_groups",
    "can_manage_audio_prompts", "can_listen_audio_prompts", "can_generate_voice_prompts", "can_view_company_cdr",
]


class PortalUserOut(BaseModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None
    company_id: uuid.UUID
    email: str | None          # celui de la fiche contact (jamais copie)
    full_name: str
    is_active: bool
    has_password: bool = False  # TASK-017.3 : sinon connexion par code seulement
    can_view_invoices: bool
    can_view_tickets: bool
    can_create_tickets: bool
    can_view_equipment: bool
    can_view_own_extension: bool
    can_edit_extension_name: bool
    can_edit_call_forward: bool
    can_edit_dnd: bool
    can_edit_voicemail: bool
    can_edit_call_plan: bool
    can_view_own_cdr: bool
    can_view_voicemail_messages: bool
    can_receive_alerts: bool
    can_manage_telephony: bool
    can_manage_ivr: bool
    can_manage_groups: bool
    can_manage_audio_prompts: bool
    can_listen_audio_prompts: bool
    can_generate_voice_prompts: bool
    can_view_company_cdr: bool
    can_unlock_access: bool = False      # TASK-001.2
    lock: dict = {}                      # TASK-001.2 : bloqué, banni, essais ratés
    notes: str | None
    created_at: datetime
    last_login: datetime | None

class PortalUserCreate(BaseModel):
    contact_id: uuid.UUID                  # courriel et nom : ceux de la fiche contact
    company_id: uuid.UUID
    password: str | None = None            # TASK-017.2 : connexion par code ; vide = aucun mot de passe utilisable
    can_view_invoices: bool = True
    can_view_tickets: bool = True
    can_create_tickets: bool = False
    can_view_equipment: bool = False
    can_view_own_extension: bool = False
    can_edit_extension_name: bool = False
    can_edit_call_forward: bool = False
    can_edit_dnd: bool = False
    can_edit_voicemail: bool = False
    can_edit_call_plan: bool = False
    can_view_own_cdr: bool = False
    can_view_voicemail_messages: bool = False
    can_receive_alerts: bool = False
    can_manage_telephony: bool = False
    can_manage_ivr: bool = False
    can_manage_groups: bool = False
    can_manage_audio_prompts: bool = False
    can_listen_audio_prompts: bool = False
    can_generate_voice_prompts: bool = False
    can_view_company_cdr: bool = False
    can_unlock_access: bool = False          # TASK-001.2
    notes: str | None = None

class PortalUserUpdate(BaseModel):
    password: str | None = None
    is_active: bool | None = None
    can_view_invoices: bool | None = None
    can_view_tickets: bool | None = None
    can_create_tickets: bool | None = None
    can_view_equipment: bool | None = None
    can_view_own_extension: bool | None = None
    can_edit_extension_name: bool | None = None
    can_edit_call_forward: bool | None = None
    can_edit_dnd: bool | None = None
    can_edit_voicemail: bool | None = None
    can_edit_call_plan: bool | None = None
    can_view_own_cdr: bool | None = None
    can_view_voicemail_messages: bool | None = None
    can_receive_alerts: bool | None = None
    can_manage_telephony: bool | None = None
    can_manage_ivr: bool | None = None
    can_manage_groups: bool | None = None
    can_manage_audio_prompts: bool | None = None
    can_listen_audio_prompts: bool | None = None
    can_generate_voice_prompts: bool | None = None
    can_view_company_cdr: bool | None = None
    can_unlock_access: bool | None = None    # TASK-001.2
    notes: str | None = None


def _perms(u: PortalUser) -> dict:
    return {
        "can_view_invoices": u.can_view_invoices,
        "can_view_tickets": u.can_view_tickets,
        "can_create_tickets": u.can_create_tickets,
        "can_view_equipment": u.can_view_equipment,
        **{f: getattr(u, f) for f in TELEPHONY_PERM_FIELDS},
        "can_unlock_access": u.can_unlock_access,
    }

async def _reload(db, uid) -> PortalUser:
    """Relu avec sa fiche contact (nom et courriel lus a la source)."""
    return (await db.execute(select(PortalUser).where(PortalUser.id == uid)
                             .execution_options(populate_existing=True))).unique().scalar_one()


def _out(u: PortalUser) -> PortalUserOut:
    return PortalUserOut(
        id=u.id, contact_id=u.contact_id, company_id=u.company_id,
        email=u.email, full_name=u.full_name, is_active=u.is_active, has_password=bool(u.has_password),
        can_view_invoices=u.can_view_invoices, can_view_tickets=u.can_view_tickets,
        can_create_tickets=u.can_create_tickets, can_view_equipment=u.can_view_equipment,
        notes=u.notes, created_at=u.created_at, last_login=u.last_login,
        can_unlock_access=u.can_unlock_access, lock=login_guard.state(u),
        **{f: getattr(u, f) for f in TELEPHONY_PERM_FIELDS},
    )


async def get_portal_user(token: str = Depends(portal_oauth2), db: AsyncSession = Depends(get_db)) -> PortalUser:
    try:
        payload = decode_token(token)
        if payload.get("type") != "portal":
            raise JWTError()
        user_id = payload.get("sub")
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token portail invalide")
    result = await db.execute(select(PortalUser).where(PortalUser.id == user_id))
    u = result.scalar_one_or_none()
    if not u or not u.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Accès portail refusé")
    audit.set_portal_user(u.id)      # journal des actions (TASK-049) : ce client du portail
    from app.core import portal_perms
    await portal_perms.apply(db, u)  # TASK-017.4 : privilèges = pastilles contact (reflet à jour à chaque requête)
    return u


async def get_portal_user_media(
    token_header: str | None = Depends(portal_oauth2_optional), token: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> PortalUser:
    """Comme get_portal_user, mais accepte aussi le token en query param
    (?token=...) -- necessaire pour les balises <audio src="..."> natives,
    qui ne peuvent pas envoyer d'en-tete Authorization. Utilise UNIQUEMENT
    pour servir/generer de l'audio en lecture (jamais pour muter des donnees
    -- meme convention que get_current_user_media, auth.py)."""
    real_token = token_header or token
    if not real_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Non authentifié")
    try:
        payload = decode_token(real_token)
        if payload.get("type") != "portal":
            raise JWTError()
        user_id = payload.get("sub")
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token invalide")
    result = await db.execute(select(PortalUser).where(PortalUser.id == user_id))
    u = result.scalar_one_or_none()
    if not u or not u.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Accès portail refusé")
    audit.set_portal_user(u.id)      # journal des actions (TASK-049) : ce client du portail
    from app.core import portal_perms
    await portal_perms.apply(db, u)  # TASK-017.4 : privilèges = pastilles contact (reflet à jour à chaque requête)
    return u


# ── Portal Auth ───────────────────────────────────────────────────────────────

# ── TASK-017.2 : connexion par code (texto ou courriel), « ce n'est pas moi », devis au portail ─────────────────────

async def devis_allowed(db, u: PortalUser) -> bool:
    """TASK-017.4 : une pastille contact du contact (dans la compagnie de son accès) donne « Devis »."""
    from app.core import portal_perms
    return (await portal_perms.compute(db, u.contact_id, u.company_id))["devis"]


async def _token_response(db, u: PortalUser) -> PortalTokenResponse:
    audit.set_portal_user(u.id)
    from app.core import portal_perms
    await portal_perms.apply(db, u)
    await db.commit()
    token = create_access_token({"sub": str(u.id), "type": "portal", "company_id": str(u.company_id)}, expires_minutes=60 * 24 * 7)
    return PortalTokenResponse(access_token=token, portal_user_id=str(u.id), company_id=str(u.company_id), full_name=u.full_name,
                               permissions={**_perms(u), "can_view_devis": await devis_allowed(db, u)})


class CodeRequest(BaseModel):
    email: str
    channel: str = "email"          # email | sms


@router.post("/login/code")
async def portal_login_code(p: CodeRequest, request: Request, db: AsyncSession = Depends(get_db)):
    from app.core import ip_block, portal_code
    ip = await ip_block.refuse_if_blocked(db, request)
    try:
        return {"message": await portal_code.request_code(db, p.email, p.channel, ip)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class CodeVerify(BaseModel):
    email: str
    code: str


@router.post("/login/verify", response_model=PortalTokenResponse)
async def portal_login_verify(p: CodeVerify, request: Request, db: AsyncSession = Depends(get_db)):
    from app.core import ip_block, portal_code
    ip = await ip_block.refuse_if_blocked(db, request)
    try:
        u = await portal_code.verify_code(db, p.email, p.code, ip)
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    return await _token_response(db, u)


@router.post("/login/cancel/{token}")
async def portal_login_cancel(token: str, db: AsyncSession = Depends(get_db)):
    """« Ce n'est pas moi » (lien du courriel / texto du code) : code annulé, alerte au propriétaire."""
    from app.core import portal_code
    if not await portal_code.cancel(db, token):
        raise HTTPException(status_code=404, detail="Lien inconnu")
    return {"ok": True}


class TrackIn(BaseModel):
    what: str                       # onglet (invoices, devis, tickets…) ou document (facture, devis, facture_pdf…)
    object_id: str | None = None
    label: str | None = None


@router.post("/track")
async def portal_track(p: TrackIn, request: Request, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """TASK-017.3 : ce que le client regarde au portail (pour voir ce qui est utile)."""
    from app.core import ip_block, portal_code
    await portal_code.log_event(db, u.id, "view", what=p.what[:40], object_id=(p.object_id or "")[:64] or None,
                                label=(p.label or "")[:255] or None, ip=ip_block.client_ip(request), geo=False)
    await db.commit()
    return {"ok": True}


@router.get("/users/{user_id}/activity")
async def portal_user_activity(user_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-017.3 : connexions et ce qui a été vu (les 500 plus récents) + résumé par onglet / document."""
    from app.models.portal_security import PortalEvent
    rows = (await db.execute(select(PortalEvent).where(PortalEvent.portal_user_id == user_id)
                             .order_by(PortalEvent.created_at.desc()).limit(500))).scalars().all()
    summary = (await db.execute(select(PortalEvent.what, func.count(), func.max(PortalEvent.created_at))
                                .where(PortalEvent.portal_user_id == user_id, PortalEvent.kind == "view")
                                .group_by(PortalEvent.what).order_by(func.count().desc()))).all()
    ev = lambda e: {"at": e.created_at, "method": e.method, "what": e.what, "object_id": e.object_id, "label": e.label,
                    "ip": e.ip, "geo": e.geo}
    return {"logins": [ev(e) for e in rows if e.kind == "login"], "views": [ev(e) for e in rows if e.kind == "view"],
            "summary": [{"what": w, "count": n, "last": last} for w, n, last in summary]}


@router.post("/users/{user_id}/reset-password")
async def portal_reset_password(user_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-017.3 : efface le mot de passe (le client se connecte avec un code) et l'en avise par courriel, sinon par texto."""
    import secrets
    from html import escape
    from app.core import devis_flow, sms
    from app.core.email import _send
    u = await db.get(PortalUser, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Accès portail introuvable")
    contact = await db.get(Contact, u.contact_id)
    u.hashed_password, u.has_password = hash_password(secrets.token_urlsafe(32)), False
    await db.commit()
    url = devis_flow.public_url("/portal")
    told = None
    if contact and (contact.email or "").strip():
        ok = await _send(contact.email, "Votre mot de passe du portail Simple IP a été réinitialisé", tracking_entity_type="portal", tracking_entity_id=u.id, html_body=(
                         f"<div style=\"font-family:Arial,sans-serif;max-width:520px;margin:20px auto;color:#1e293b\">"
                         f"<p>Bonjour {escape(contact.first_name or '')},</p><p>Le mot de passe de votre accès au portail client a été réinitialisé.</p>"
                         f"<p>Pour vous connecter, entrez votre courriel sur <a href=\"{url}\">{url}</a> et cliquez sur « Envoyez-moi un code » : "
                         f"vous recevrez un code de 6 chiffres par courriel ou par texto. Aucun mot de passe à retenir.</p></div>"))
        told = contact.email if ok is not False else None
    elif contact and (contact.mobile or "").strip():
        ok, _why = await sms.send(db, contact.mobile, f"Simple IP : le mot de passe de votre portail client a été réinitialisé. "
                                                      f"Connectez-vous avec un code : {url}")
        told = contact.mobile if ok else None
    return {"ok": True, "told": told}


@router.post("/users/{user_id}/invite")
async def invite_portal_user(user_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Courriel d'invitation : l'adresse du portail et comment se connecter (code par courriel ou texto) -- TASK-017.2."""
    from html import escape
    from app.core import devis_flow
    from app.core.email import _send
    u = await db.get(PortalUser, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Accès portail introuvable")
    contact = await db.get(Contact, u.contact_id)
    co = await db.get(Company, u.company_id)
    url = devis_flow.public_url("/portal")
    if contact and not (contact.email or "").strip() and (contact.mobile or "").strip():     # TASK-017.3 : cellulaire seulement
        from app.core import sms
        ok, why = await sms.send(db, contact.mobile, f"Simple IP : un accès à votre portail client a été créé. Ouvrez {url}, "
                                                     f"entrez votre numéro de cellulaire et recevez un code par texto.")
        if not ok:
            raise HTTPException(status_code=502, detail=f"Le texto d'invitation n'a pas pu partir : {why}")
        return {"ok": True, "to": contact.mobile}
    if not contact or not contact.email:
        raise HTTPException(status_code=400, detail="Ce contact n'a ni courriel ni cellulaire")
    sms_line = (f"<li>ou par <strong>texto</strong> au cellulaire inscrit à votre dossier.</li>" if (contact.mobile or "").strip() else "")
    html = (f"<div style=\"font-family:Arial,sans-serif;max-width:560px;margin:20px auto;color:#1e293b\">"
            f"<h2 style=\"margin:0 0 12px\">Votre accès au portail client Simple IP</h2>"
            f"<p>Bonjour {escape(contact.first_name or '')},</p>"
            f"<p>Un accès au portail client a été créé pour vous ({escape(co.name if co else '')}). Vous y trouverez vos factures, "
            f"vos devis, vos tickets et plus encore.</p>"
            f"<p style=\"margin:22px 0\"><a href=\"{url}\" style=\"background:#1d4ed8;color:#fff;text-decoration:none;font-weight:bold;"
            f"padding:12px 24px;border-radius:6px\">Ouvrir le portail</a></p>"
            f"<p><strong>Pour vous connecter</strong>, il n'y a aucun mot de passe à retenir : entrez votre courriel "
            f"(<strong>{escape(contact.email)}</strong>) et cliquez sur « Envoyez-moi un code ». Vous recevrez un code de 6 chiffres :</p>"
            f"<ul><li>par <strong>courriel</strong>,</li>{sms_line}</ul>"
            f"<p>Le code est valide 10 minutes. Si vous recevez un code que vous n'avez pas demandé, cliquez sur « Annuler la demande » : "
            f"nous serons avertis.</p>"
            f"<p style=\"font-size:13px;color:#64748b\">Adresse du portail : {url}</p></div>")
    if await _send(contact.email, "Votre accès au portail client Simple IP", html,
                   tracking_entity_type="portal", tracking_entity_id=u.id) is False:      # ouverture suivie (2026-12-04)
        raise HTTPException(status_code=502, detail="Le courriel d'invitation n'a pas pu partir")
    return {"ok": True, "to": contact.email}


@router.get("/devis")
async def portal_devis(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.models.devis import Devis
    if not await devis_allowed(db, u):
        raise HTTPException(status_code=403, detail="Accès refusé")
    rows = (await db.execute(select(Devis).where(Devis.company_id == u.company_id, Devis.status != "brouillon")
                             .order_by(Devis.issue_date.desc()))).scalars().all()
    from app.core import devis_flow
    return [{"id": str(d.id), "number": d.number, "status": d.status, "issue_date": d.issue_date, "valid_until": d.valid_until,
             "total": float(d.total), "can_answer": devis_flow.answerable(d) is None} for d in rows]


async def _portal_devis(db, u: PortalUser, devis_id: uuid.UUID):
    from app.core import devis_flow
    if not await devis_allowed(db, u):
        raise HTTPException(status_code=403, detail="Accès refusé")
    d = await devis_flow.load(db, devis_id)
    if not d or d.company_id != u.company_id or d.status == "brouillon":
        raise HTTPException(status_code=404, detail="Devis introuvable")
    return d


@router.get("/devis/{devis_id}")
async def portal_devis_view(devis_id: uuid.UUID, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.core import devis_flow
    from app.core.doc_pdf import devis_html
    d = await _portal_devis(db, u, devis_id)
    return {"id": str(d.id), "number": d.number, "status": d.status, "total": float(d.total), "valid_until": d.valid_until,
            "closed": devis_flow.answerable(d), "html": await devis_html(d.id, db)}


class PortalRefuse(BaseModel):
    reason: str | None = None


@router.post("/devis/{devis_id}/accept")
async def portal_devis_accept(devis_id: uuid.UUID, request: Request, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    from app.core import devis_flow, ip_block
    d = await _portal_devis(db, u, devis_id)
    try:
        return await devis_flow.accept(db, d, u.email, ip_block.client_ip(request))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/devis/{devis_id}/refuse")
async def portal_devis_refuse(devis_id: uuid.UUID, p: PortalRefuse, request: Request, u: PortalUser = Depends(get_portal_user),
                              db: AsyncSession = Depends(get_db)):
    from app.core import devis_flow, ip_block
    d = await _portal_devis(db, u, devis_id)
    try:
        await devis_flow.refuse(db, d, u.email, ip_block.client_ip(request), p.reason)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"ok": True}


@router.post("/login", response_model=PortalTokenResponse)
async def portal_login(payload: PortalLoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    from app.core import ip_block
    await ip_block.refuse_if_blocked(db, request)
    # TASK-017.3 : courriel ou cellulaire
    from app.core.portal_code import find_user as _find
    _u = await _find(db, payload.email)
    if _u and _u.email and "@" not in (payload.email or ""):
        payload.email = _u.email
    # courriel de la fiche contact (lie, jamais copie) ; un meme courriel ne sert qu'a un seul acces portail
    rows = (await db.execute(select(PortalUser).join(Contact, Contact.id == PortalUser.contact_id)
                             .where(func.lower(Contact.email) == (payload.email or "").strip().lower()))).unique().scalars().all()
    u = rows[0] if len(rows) == 1 else None
    if not u:
        raise HTTPException(status_code=401, detail="Identifiants invalides")
    # TASK-001.2 : mêmes paliers que les employés (réglés à part) ; bloqué -> refusé, même avec le bon mot de passe
    blocked = login_guard.refusal(u, banned_msg=login_guard.PORTAL_BANNED)
    if blocked:
        raise HTTPException(status_code=blocked[0], detail=blocked[1])
    if not verify_password(payload.password, u.hashed_password):
        msg = login_guard.failed(u, await login_guard.load(key=login_guard.PORTAL_KEY), banned_msg=login_guard.PORTAL_BANNED)
        await db.commit()
        raise HTTPException(status_code=401, detail=msg)
    login_guard.succeeded(u)
    if not u.is_active:
        raise HTTPException(status_code=403, detail="Compte portail désactivé")
    audit.set_portal_user(u.id)      # la connexion est inscrite au nom du client
    u.last_login = datetime.now(timezone.utc)
    from app.core import portal_code
    await portal_code.log_event(db, u.id, "login", method="password", ip=ip_block.client_ip(request))    # TASK-017.3
    await db.commit()
    from app.core import portal_perms
    await portal_perms.apply(db, u)
    await db.commit()
    token = create_access_token({"sub": str(u.id), "type": "portal", "company_id": str(u.company_id)}, expires_minutes=60 * 24 * 7)
    return PortalTokenResponse(
        access_token=token, portal_user_id=str(u.id),
        company_id=str(u.company_id), full_name=u.full_name,
        permissions={**_perms(u), "can_view_devis": await devis_allowed(db, u)},
    )

# ── TASK-001.2 : le gestionnaire du client débloque les accès de SA compagnie ─────────────────────────────────────

@router.get("/access-locks")
async def portal_access_locks(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """Accès portail bloqués ou bannis de sa compagnie (permission « Débloquer les accès de sa compagnie »)."""
    if not u.can_unlock_access:
        raise HTTPException(status_code=403, detail="Accès non autorisé")
    rows = (await db.execute(select(PortalUser).where(PortalUser.company_id == u.company_id))).unique().scalars().all()
    now = datetime.now(timezone.utc)
    return [{"id": str(x.id), "full_name": x.full_name, "email": x.email, **login_guard.state(x, now)}
            for x in rows if x.banned_at or (x.locked_until and x.locked_until > now)]


@router.put("/access-locks/{access_id}/unlock")
async def portal_unlock_access(access_id: uuid.UUID, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_unlock_access:
        raise HTTPException(status_code=403, detail="Accès non autorisé")
    x = await db.get(PortalUser, access_id)
    if not x or x.company_id != u.company_id:          # jamais l'accès d'une autre compagnie
        raise HTTPException(status_code=404, detail="Accès introuvable")
    login_guard.unlock(x)
    await db.commit()
    return {"ok": True}


@router.get("/me")
async def portal_me(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    return {"id": str(u.id), "company_id": str(u.company_id), "full_name": u.full_name,
            "email": u.email, "permissions": {**_perms(u), "can_view_devis": await devis_allowed(db, u)}}


@router.get("/rdv-prefill")
async def portal_rdv_prefill(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """TASK-026.13 : coordonnees deja remplies sur /rdv quand le client est connecte a son portail."""
    from app.models.company import Company
    c = u.contact
    company = await db.get(Company, u.company_id)
    return {"first_name": c.first_name if c else "", "last_name": c.last_name if c else "", "email": u.email or "",
            "phone": (c.phone if c else None) or "", "mobile": (c.mobile if c else None) or "",
            "company_name": company.name if company else ""}

# ── Portal Data ───────────────────────────────────────────────────────────────

@router.get("/invoices")
async def portal_invoices(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_view_invoices:
        raise HTTPException(status_code=403, detail="Acces factures non autorise")
    result = await db.execute(
        select(Invoice)
        .where(Invoice.company_id == u.company_id, Invoice.status != "brouillon",
               Invoice.offered_at.is_(None))   # TASK-005.22 : un brouillon offert n'a jamais ete envoye
        .order_by(Invoice.created_at.desc())
    )
    invs = result.scalars().all()

    out = []
    for i in invs:
        # Paiements confirmes + avoirs appliques (TASK-005.10)
        confirmed = float((await settled_amounts(db, [i.id])).get(i.id, 0))

        r_pend = await db.execute(
            select(func.sum(PaymentAllocation.amount_allocated))
            .join(ClientPayment, ClientPayment.id == PaymentAllocation.payment_id)
            .where(PaymentAllocation.invoice_id == i.id, ClientPayment.status.in_(["pending", "processing"]))
        )
        pending = float(r_pend.scalar() or 0)

        total = float(i.total or 0)
        out.append({
            "id": str(i.id),
            "invoice_number": i.number,
            "status": i.status,
            "total_ttc": total,
            "issue_date": str(i.issue_date) if i.issue_date else None,
            "due_date": str(i.due_date) if i.due_date else None,
            "created_at": i.created_at.isoformat() if i.created_at else None,
            "confirmed_paid": confirmed,
            "pending_paid": pending,
            "balance": max(0.0, round(total - confirmed, 2)),
        })
    # TASK-005.24 : factures de l'ancien logiciel dont le document est perdu -- le paiement recu, sans PDF
    lost = (await db.execute(select(ClientPayment).where(ClientPayment.company_id == u.company_id, ClientPayment.lost_invoice.is_(True),
                                                         ClientPayment.status == "confirmed"))).scalars().all()
    for p in lost:
        out.append({
            "id": str(p.id), "lost_invoice": True, "invoice_number": p.lost_invoice_number, "status": "payee",
            "total_ttc": float(p.amount), "issue_date": str(p.received_at) if p.received_at else None, "due_date": None, "paid_date": str(p.received_at) if p.received_at else None,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "confirmed_paid": float(p.amount), "pending_paid": 0.0, "balance": 0.0,
        })
    out.sort(key=lambda r: r.get("issue_date") or r.get("paid_date") or "", reverse=True)
    return out


@router.get("/payment-methods")
async def portal_payment_methods(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_view_invoices:
        raise HTTPException(status_code=403, detail="Acces non autorise")
    result = await db.execute(
        select(PaymentMethod)
        .where(PaymentMethod.is_active == True, PaymentMethod.code.in_(["interac", "virement"]))
        .order_by(PaymentMethod.name)
    )
    methods = result.scalars().all()
    return [{"code": m.code, "name": m.name} for m in methods]


@router.post("/payment-request")
async def portal_payment_request(body: dict, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """Le client declare avoir effectue un paiement -- cree un ClientPayment pending.
    Ne marque JAMAIS les factures comme payees.
    Body: { method_code, allocations: [{invoice_id, amount}], notes? }
    """
    if not u.can_view_invoices:
        raise HTTPException(status_code=403, detail="Acces non autorise")

    method_code = body.get("method_code", "interac")
    allocations_in = body.get("allocations", [])
    notes = body.get("notes", "")

    if not allocations_in:
        raise HTTPException(status_code=400, detail="Au moins une facture requise")

    # Valider et charger les factures -- verification company isolation
    total = Decimal("0.00")
    checked = []
    for alloc in allocations_in:
        inv_id = uuid.UUID(alloc["invoice_id"])
        inv = await db.get(Invoice, inv_id)
        if not inv or inv.company_id != u.company_id:
            raise HTTPException(status_code=404, detail=f"Facture {inv_id} introuvable")
        if inv.status == "annulee":
            raise HTTPException(status_code=400, detail=f"Facture {inv.number} est annulee")
        amt = Decimal(str(alloc["amount"]))
        if amt <= 0:
            raise HTTPException(status_code=400, detail="Montant invalide")
        total += amt
        checked.append({"invoice": inv, "amount": amt})

    # Verifier que les methodes portail sont actives
    method_result = await db.execute(
        select(PaymentMethod).where(PaymentMethod.code == method_code, PaymentMethod.is_active == True)
    )
    method = method_result.scalar_one_or_none()
    if not method:
        raise HTTPException(status_code=400, detail="Mode de paiement non disponible")

    reference = await next_payment_reference(db)

    cp = ClientPayment(
        company_id=u.company_id,
        status="pending",
        source="portal",
        method_code=method.code,
        method_name=method.name,
        amount=total,
        reference=reference,
        portal_notes=notes or None,
    )
    db.add(cp)
    await db.flush()

    for item in checked:
        db.add(PaymentAllocation(
            payment_id=cp.id,
            invoice_id=item["invoice"].id,
            amount_allocated=item["amount"],
        ))

    await db.commit()
    await db.refresh(cp)

    return {
        "id": str(cp.id),
        "reference": reference,
        "amount": float(total),
        "method_name": method.name,
        "status": "pending",
        "instructions": _payment_instructions(method.code, float(total), reference),
    }


def _payment_instructions(method_code: str, amount: float, reference: str) -> str:
    if method_code == "interac":
        return (
            f"Envoyez {amount:.2f} $ par Interac a l'adresse configuree. "
            f"Inscrivez la reference <strong>{reference}</strong> dans le champ message."
        )
    elif method_code == "virement":
        return (
            f"Effectuez un virement de {amount:.2f} $ a notre compte. "
            f"Utilisez la reference <strong>{reference}</strong> comme description."
        )
    return f"Reference de paiement : {reference}"


@router.get("/payment-requests")
async def portal_payment_requests(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """Liste les demandes de paiement portail en attente ou recentes pour cette compagnie."""
    if not u.can_view_invoices:
        raise HTTPException(status_code=403, detail="Acces non autorise")
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(ClientPayment)
        .where(ClientPayment.company_id == u.company_id, ClientPayment.source == "portal")
        .options(selectinload(ClientPayment.allocations))
        .order_by(ClientPayment.created_at.desc())
        .limit(50)
    )
    payments = result.scalars().all()
    out = []
    for cp in payments:
        out.append({
            "id": str(cp.id),
            "reference": cp.reference,
            "amount": float(cp.amount),
            "method_name": cp.method_name,
            "status": cp.status,
            "created_at": cp.created_at.isoformat() if cp.created_at else None,
            "invoice_numbers": [],  # populated below without extra query
            "allocations": [{"invoice_id": str(a.invoice_id), "amount": float(a.amount_allocated)} for a in cp.allocations],
        })
    return out


@router.get("/invoices/{invoice_id}/pdf")
async def portal_invoice_pdf(invoice_id: uuid.UUID, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """Telecharger le PDF d'une facture -- isolation stricte par compagnie."""
    if not u.can_view_invoices:
        raise HTTPException(status_code=403, detail="Acces non autorise")
    inv = await db.get(Invoice, invoice_id)
    if not inv or inv.company_id != u.company_id:
        raise HTTPException(status_code=404, detail="Facture introuvable")
    from app.core.invoice_pdf import generate_invoice_pdf
    from app.core.invoice_originals import original_bytes
    if inv.offered_at:
        raise HTTPException(status_code=404, detail="Facture introuvable")
    # TASK-005.23 : le document d'origine (celui que le client a recu), sinon le PDF genere
    pdf_bytes = original_bytes(inv) or await generate_invoice_pdf(invoice_id, db)
    filename = f"facture-{inv.number}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

@router.get("/tickets")
async def portal_tickets(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_view_tickets and not u.can_create_tickets:
        raise HTTPException(status_code=403, detail="Accès tickets non autorisé")
    q = select(Ticket).where(Ticket.company_id == u.company_id)
    if not u.can_view_tickets:                 # TASK-017.4 : créer pour tout le monde -> il voit au moins SES tickets
        q = q.where(Ticket.contact_id == u.contact_id)
    result = await db.execute(q.order_by(Ticket.created_at.desc()))
    tickets = result.scalars().all()
    return [{"id": str(t.id), "title": t.title, "status": t.status, "priority": t.priority, "created_at": t.created_at}
            for t in tickets]

@router.post("/tickets")
async def portal_create_ticket(body: dict, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_create_tickets:
        raise HTTPException(status_code=403, detail="Création ticket non autorisée")
    title = body.get("title", "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Titre requis")
    t = Ticket(company_id=u.company_id, contact_id=u.contact_id, title=title, description=body.get("description"), priority="normal")   # TASK-017.4 : qui l'a créé
    db.add(t)
    from app.core.numbering import assign_ticket_number
    await assign_ticket_number(db, t)
    await db.commit()
    await db.refresh(t)
    return {"id": str(t.id), "title": t.title, "status": t.status}

@router.get("/equipment")
async def portal_equipment(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_view_equipment:
        raise HTTPException(status_code=403, detail="Accès équipements non autorisé")
    result = await db.execute(
        select(Equipment).where(Equipment.company_id == u.company_id).order_by(Equipment.name)
    )
    eqs = result.scalars().all()
    return [{"id": str(e.id), "name": e.name, "category": e.category, "brand": e.brand,
             "model": e.model, "status": e.status, "ip_address": e.ip_address}
            for e in eqs]


# ── Portal "Mon poste" (TASK-019/S028) ──────────────────────────────────────
# Champs exposés en édition = uniquement ceux réellement câblés dans le dialplan
# SIPV (voir TASKSIPV.md TASK-S018.3/023.6/023.30/S023.31/S052) -- ne jamais
# exposer un champ décoratif comme éditable ici, ce serait la même "fausse
# sécurité"/faux fonctionnel que le projet évite explicitement partout ailleurs.

FORWARD_FIELDS = {
    "forward_immediate_enabled", "forward_immediate_destination_type", "forward_immediate_destination",
    "forward_busy_enabled", "forward_busy_destination_type", "forward_busy_destination",
    "forward_no_answer_enabled", "forward_no_answer_destination_type", "forward_no_answer_destination",
    "forward_no_answer_delay_seconds",
    "forward_offline_enabled", "forward_offline_destination_type", "forward_offline_destination",
}
NAME_FIELDS = {"name"}
DND_FIELDS = {"dnd_enabled"}
VOICEMAIL_FIELDS = {"voicemail_enabled", "voicemail_email"}
# TASK-S056 : plan d'appel -- tri-état (True/False/None=hérite du défaut compagnie),
# RÉELLEMENT appliqué via _call_permission_gate_entries() côté SIPV (contrairement
# au menu Local/National/International retiré ce matin même, TASK-S052). Ne pas
# réintroduire ce menu simple ici -- seuls ces 4 champs granulaires sont branchés.
CALL_PLAN_FIELDS = {"allow_canada", "allow_us", "allow_international", "allow_premium"}


class PortalExtensionUpdate(BaseModel):
    name: str | None = None
    forward_immediate_enabled: bool | None = None
    forward_immediate_destination_type: str | None = None
    forward_immediate_destination: str | None = None
    forward_busy_enabled: bool | None = None
    forward_busy_destination_type: str | None = None
    forward_busy_destination: str | None = None
    forward_no_answer_enabled: bool | None = None
    forward_no_answer_destination_type: str | None = None
    forward_no_answer_destination: str | None = None
    forward_no_answer_delay_seconds: int | None = None
    forward_offline_enabled: bool | None = None
    forward_offline_destination_type: str | None = None
    forward_offline_destination: str | None = None
    dnd_enabled: bool | None = None
    voicemail_enabled: bool | None = None
    voicemail_email: str | None = None
    allow_canada: bool | None = None
    allow_us: bool | None = None
    allow_international: bool | None = None
    allow_premium: bool | None = None


async def _portal_own_extension(u: PortalUser, db: AsyncSession) -> dict:
    if not u.can_view_own_extension:
        raise HTTPException(status_code=403, detail="Accès à votre poste non autorisé")
    if not u.contact_id:
        raise HTTPException(status_code=404, detail="Aucun contact lié à ce compte portail")
    try:
        exts = await sipv_client.get_extensions_by_contact(str(u.contact_id))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")
    if not exts:
        raise HTTPException(status_code=404, detail="Aucun poste SIP lié à votre compte")
    # TASK-S055 : courriel de messagerie vocale -- si le poste en a déjà un,
    # inchangé. Sinon, `contact_email` sert au frontend à pré-remplir le champ
    # avec le courriel du contact (lié) plutôt que de forcer une saisie
    # manuelle -- reste éditable si l'utilisateur veut un courriel différent.
    contact = await db.get(Contact, u.contact_id)
    exts[0]["contact_email"] = contact.email if contact else None
    return exts[0]


@router.get("/extension")
async def portal_extension(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    return await _portal_own_extension(u, db)


@router.patch("/extension")
async def update_portal_extension(payload: PortalExtensionUpdate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    ext = await _portal_own_extension(u, db)
    data = payload.model_dump(exclude_unset=True)
    if not data:
        return ext

    allowed: set[str] = set()
    if u.can_edit_extension_name:
        allowed |= NAME_FIELDS
    if u.can_edit_call_forward:
        allowed |= FORWARD_FIELDS
    if u.can_edit_dnd:
        allowed |= DND_FIELDS
    if u.can_edit_voicemail:
        allowed |= VOICEMAIL_FIELDS
    if u.can_edit_call_plan:
        allowed |= CALL_PLAN_FIELDS

    forbidden = set(data.keys()) - allowed
    if forbidden:
        raise HTTPException(status_code=403, detail=f"Non autorisé à modifier : {', '.join(sorted(forbidden))}")

    try:
        return await sipv_client.update_extension(ext["id"], **data)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.get("/cdr")
async def portal_cdr(page: int = 1, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_view_own_cdr:
        raise HTTPException(status_code=403, detail="Accès à votre historique d'appels non autorisé")
    ext = await _portal_own_extension(u, db)
    try:
        return await sipv_client.list_cdr_for_extension(ext["tenant_id"], ext["extension"], page=page)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


class VoicemailGreetingGenerate(BaseModel):
    text: str
    voice_id: str
    language: str = "fr"
    greeting_type: str = "unavailable"  # unavailable | busy | name


@router.post("/extension/voicemail-greeting/generate")
async def generate_voicemail_greeting(payload: VoicemailGreetingGenerate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    """Message d'accueil de boite vocale par texte + IA (Voicebox) -- reutilise
    can_edit_voicemail (deja la permission Mon poste pour gerer sa messagerie),
    pas une nouvelle case separee : demande explicite de Philippe, actif de
    base des que la gestion de messagerie l'est. Distinct de can_generate_voice_prompts
    (bibliotheque de phrases partagee, cote Gestion telephonique)."""
    if not u.can_edit_voicemail:
        raise HTTPException(status_code=403, detail="Gestion de la messagerie vocale non autorisée")
    if payload.greeting_type not in {"unavailable", "busy", "name"}:
        raise HTTPException(status_code=400, detail="Type de message invalide")
    ext = await _portal_own_extension(u, db)
    try:
        voicemails = await sipv_client.list_voicemails(ext["tenant_id"])
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")
    vm = next((v for v in voicemails if str(v.get("extension_id")) == str(ext["id"])), None)
    if not vm:
        raise HTTPException(status_code=404, detail="Aucune boîte vocale associée à votre poste")
    try:
        content, filename = await voicebox_client.generate(payload.text, payload.voice_id, payload.language)
    except (TimeoutError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Voicebox injoignable : {e}")
    try:
        return await sipv_client.upload_voicemail_greeting(vm["id"], payload.greeting_type, filename, content, "audio/wav")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# ── Portal "Gestion téléphonique" (TASK-020) ────────────────────────────────
# Gated par permission granulaire (can_manage_telephony/ivr/groups,
# can_view_company_cdr). JAMAIS exposé dans le portail : trunks, routes
# sortantes, E911, sécurité, config fournisseur. Verrou télephonie
# (core/telephony_lock.py) appliqué avant chaque écriture -- premier
# arrivé/premier servi entre pairs (client vs client), un tech préempte
# toujours un verrou détenu par un client (voir PLATFORM_TASKS.md TASK-020).

async def _company_tenant_id_portal(u: PortalUser, db: AsyncSession) -> str:
    company = await db.get(Company, u.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        raise HTTPException(status_code=400, detail="Aucun tenant SIPV actif pour cette compagnie")
    return str(company.sipv_tenant_id)


TELEPHONY_EXT_FIELDS = NAME_FIELDS | FORWARD_FIELDS | VOICEMAIL_FIELDS


class TelephonyExtensionUpdate(BaseModel):
    name: str | None = None
    forward_immediate_enabled: bool | None = None
    forward_immediate_destination_type: str | None = None
    forward_immediate_destination: str | None = None
    forward_busy_enabled: bool | None = None
    forward_busy_destination_type: str | None = None
    forward_busy_destination: str | None = None
    forward_no_answer_enabled: bool | None = None
    forward_no_answer_destination_type: str | None = None
    forward_no_answer_destination: str | None = None
    forward_no_answer_delay_seconds: int | None = None
    forward_offline_enabled: bool | None = None
    forward_offline_destination_type: str | None = None
    forward_offline_destination: str | None = None
    voicemail_enabled: bool | None = None
    voicemail_email: str | None = None


@router.get("/telephony/extensions")
async def telephony_extensions(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_telephony:
        raise HTTPException(status_code=403, detail="Gestion téléphonique non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_extensions(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.patch("/telephony/extensions/{extension_id}")
async def update_telephony_extension(extension_id: str, payload: TelephonyExtensionUpdate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_telephony:
        raise HTTPException(status_code=403, detail="Gestion téléphonique non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    data = payload.model_dump(exclude_unset=True)
    try:
        return await sipv_client.update_extension(extension_id, **data)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# IVR -- memes champs que IVRCreate/IVRUpdate cote SIPV (ivr.py), voir aussi
# companies.py qui n'a que le GET aujourd'hui (create/update jamais exposes
# cote admin non plus avant TASK-020).
class TelephonyIvrOption(BaseModel):
    digit: str
    label: str | None = None
    destination_type: str
    destination: str

class TelephonyIvrCreate(BaseModel):
    name: str
    description: str | None = None
    greeting_text: str | None = None
    greeting_prompt_id: uuid.UUID | None = None
    timeout_seconds: int = 10
    max_retries: int = 3
    invalid_destination: str | None = None
    timeout_destination: str | None = None
    options: list[TelephonyIvrOption] = []

class TelephonyIvrUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    greeting_text: str | None = None
    greeting_prompt_id: uuid.UUID | None = None
    timeout_seconds: int | None = None
    max_retries: int | None = None
    invalid_destination: str | None = None
    timeout_destination: str | None = None
    is_active: bool | None = None


@router.get("/telephony/ivr")
async def telephony_list_ivr(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_ivr:
        raise HTTPException(status_code=403, detail="Gestion IVR non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_ivrs(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")

@router.post("/telephony/ivr", status_code=status.HTTP_201_CREATED)
async def telephony_create_ivr(payload: TelephonyIvrCreate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_ivr:
        raise HTTPException(status_code=403, detail="Gestion IVR non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.create_ivr(tenant_id, **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")

@router.patch("/telephony/ivr/{ivr_id}")
async def telephony_update_ivr(ivr_id: str, payload: TelephonyIvrUpdate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_ivr:
        raise HTTPException(status_code=403, detail="Gestion IVR non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    try:
        return await sipv_client.update_ivr(ivr_id, **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# Groupes -- ring-groups (sonnerie) + paging-groups (interphonie), memes champs
# que companies.py (RingGroupPayload/PagingGroupPayload) -- non reutilises tels
# quels (modeles locaux a chaque fichier, convention deja en place dans ce
# projet, voir Mon poste plus haut qui duplique aussi ses propres champs).
class TelephonyRingGroupCreate(BaseModel):
    name: str
    extension: str
    ring_strategy: str = "simultaneous"
    ring_time: int = 20
    no_answer_destination: str | None = None
    confirm_before_answer: bool = False

class TelephonyRingGroupUpdate(BaseModel):
    name: str | None = None
    ring_strategy: str | None = None
    ring_time: int | None = None
    no_answer_destination: str | None = None
    is_active: bool | None = None
    confirm_before_answer: bool | None = None


@router.get("/telephony/ring-groups")
async def telephony_list_ring_groups(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_ring_groups(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")

@router.post("/telephony/ring-groups", status_code=status.HTTP_201_CREATED)
async def telephony_create_ring_group(payload: TelephonyRingGroupCreate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.create_ring_group(tenant_id, members=[], **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")

@router.patch("/telephony/ring-groups/{rg_id}")
async def telephony_update_ring_group(rg_id: str, payload: TelephonyRingGroupUpdate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    try:
        return await sipv_client.update_ring_group(rg_id, **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


class TelephonyPagingGroupCreate(BaseModel):
    name: str
    extension: str
    mode: str = "unidirectional"

class TelephonyPagingGroupUpdate(BaseModel):
    name: str | None = None
    extension: str | None = None
    mode: str | None = None
    is_active: bool | None = None


@router.get("/telephony/paging-groups")
async def telephony_list_paging_groups(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_paging_groups(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")

@router.post("/telephony/paging-groups", status_code=status.HTTP_201_CREATED)
async def telephony_create_paging_group(payload: TelephonyPagingGroupCreate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.create_paging_group(tenant_id, **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")

@router.patch("/telephony/paging-groups/{pg_id}")
async def telephony_update_paging_group(pg_id: str, payload: TelephonyPagingGroupUpdate, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    try:
        return await sipv_client.update_paging_group(pg_id, **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# Files d'attente -- lecture seule dans le portail (creation/edition reste un
# geste technique interne pour l'instant, TASK-020 ne demande que la visibilite).
@router.get("/telephony/queues")
async def telephony_list_queues(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_groups:
        raise HTTPException(status_code=403, detail="Gestion des groupes non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_queues(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# Prompts (phrases/annonces) + MOH (musique d'attente) -- meme permission
# can_manage_audio_prompts pour les deux, regroupees sous le meme sous-onglet
# "Audio" cote portail (meme libelle admin : "Gérer les messages audio /
# musique d'attente", ContactDetail.jsx).

@router.get("/telephony/prompts")
async def telephony_list_prompts(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_prompts(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.post("/telephony/prompts", status_code=status.HTTP_201_CREATED)
async def telephony_upload_prompt(
    name: str = Form(...), file: UploadFile = File(...),
    u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db),
):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        content = await file.read()
        return await sipv_client.upload_prompt(tenant_id, name, file.filename or "phrase.wav", content, file.content_type)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


class TelephonyPromptRename(BaseModel):
    name: str


@router.patch("/telephony/prompts/{prompt_id}")
async def telephony_rename_prompt(prompt_id: str, payload: TelephonyPromptRename, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    try:
        return await sipv_client.rename_prompt(prompt_id, payload.name.strip())
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.delete("/telephony/prompts/{prompt_id}", status_code=status.HTTP_204_NO_CONTENT)
async def telephony_delete_prompt(prompt_id: str, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    try:
        await sipv_client.delete_prompt(prompt_id)
    except httpx.HTTPStatusError as e:
        raise sipv_client.refused(e) or HTTPException(status_code=502, detail="SIPV injoignable")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.get("/telephony/prompts/{prompt_id}/file")
async def telephony_prompt_file(prompt_id: str, u: PortalUser = Depends(get_portal_user_media)):
    if not u.can_listen_audio_prompts:
        raise HTTPException(status_code=403, detail="Écoute audio non autorisée")
    try:
        content, filename = await sipv_client.download_prompt(prompt_id)
        return Response(content=content, media_type="audio/wav", headers={"Content-Disposition": f'inline; filename="{filename}"'})
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Fichier introuvable")
        raise HTTPException(status_code=502, detail="SIPV injoignable")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.get("/telephony/moh/{moh_id}/file")
async def telephony_moh_file(moh_id: str, u: PortalUser = Depends(get_portal_user_media)):
    if not u.can_listen_audio_prompts:
        raise HTTPException(status_code=403, detail="Écoute audio non autorisée")
    try:
        content, filename = await sipv_client.download_moh(moh_id)
        return Response(content=content, media_type="audio/wav", headers={"Content-Disposition": f'inline; filename="{filename}"'})
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Fichier introuvable")
        raise HTTPException(status_code=502, detail="SIPV injoignable")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# Voicebox (synthese vocale) -- permission distincte can_generate_voice_prompts,
# separee de can_manage_audio_prompts (upload/suppression de fichiers) et de
# can_listen_audio_prompts (ecoute) -- 3 capacites independantes, demande
# explicite de Philippe ("leur checkbox bien sur").
@router.get("/telephony/voicebox/voices")
async def telephony_voicebox_voices(u: PortalUser = Depends(get_portal_user)):
    # Liste informative seule (pas de generation) -- accessible aux deux
    # contextes qui en ont besoin : Gestion telephonique (IVR/phrases) ET
    # Mon poste (message d'accueil de boite vocale).
    if not (u.can_generate_voice_prompts or u.can_edit_voicemail):
        raise HTTPException(status_code=403, detail="Génération vocale non autorisée")
    try:
        return await voicebox_client.list_voices()
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Voicebox injoignable : {e}")


@router.get("/telephony/voicebox/preview")
async def telephony_voicebox_preview(text: str, voice_id: str, language: str = "fr", u: PortalUser = Depends(get_portal_user_media)):
    if not (u.can_generate_voice_prompts or u.can_edit_voicemail):
        raise HTTPException(status_code=403, detail="Génération vocale non autorisée")
    try:
        content, _filename = await voicebox_client.generate(text, voice_id, language)
    except (TimeoutError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Voicebox injoignable : {e}")
    return Response(content=content, media_type="audio/wav")


class TelephonyGeneratePrompt(BaseModel):
    name: str
    text: str
    voice_id: str
    language: str = "fr"


@router.post("/telephony/prompts/generate", status_code=status.HTTP_201_CREATED)
async def telephony_generate_prompt(payload: TelephonyGeneratePrompt, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_generate_voice_prompts:
        raise HTTPException(status_code=403, detail="Génération vocale non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        content, filename = await voicebox_client.generate(payload.text, payload.voice_id, payload.language)
    except (TimeoutError, RuntimeError) as e:
        raise HTTPException(status_code=502, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Voicebox injoignable : {e}")
    try:
        return await sipv_client.upload_prompt(tenant_id, payload.name, filename, content, "audio/wav")
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.get("/telephony/moh")
async def telephony_list_moh(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_available_moh(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.post("/telephony/moh", status_code=status.HTTP_201_CREATED)
async def telephony_upload_moh(
    name: str = Form(...), file: UploadFile = File(...),
    u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db),
):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        content = await file.read()
        return await sipv_client.upload_moh(name, file.filename or "moh.wav", content, file.content_type, tenant_id=tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.delete("/telephony/moh/{moh_id}", status_code=status.HTTP_204_NO_CONTENT)
async def telephony_delete_moh(moh_id: str, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    # Securite : un client ne peut supprimer QUE ses propres fichiers MOH dedies
    # (tenant_id == sa compagnie) -- jamais un fichier global partage entre tenants.
    try:
        items = await sipv_client.list_available_moh(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")
    target = next((it for it in items if str(it.get("id")) == moh_id), None)
    if not target or str(target.get("tenant_id")) != tenant_id:
        raise HTTPException(status_code=403, detail="Ce fichier n'appartient pas à votre compagnie")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    try:
        await sipv_client.delete_moh(moh_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.get("/telephony/moh-selection")
async def telephony_get_moh_selection(u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.get_moh_selection(tenant_id)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/telephony/moh-selection")
async def telephony_set_moh_selection(items: list[dict], u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_manage_audio_prompts:
        raise HTTPException(status_code=403, detail="Gestion audio non autorisée")
    await acquire_telephony_lock(db, u.company_id, "client", u.id, u.full_name)
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.set_moh_selection(tenant_id, items)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.get("/telephony/cdr")
async def telephony_company_cdr(page: int = 1, extension: str | None = None, u: PortalUser = Depends(get_portal_user), db: AsyncSession = Depends(get_db)):
    if not u.can_view_company_cdr:
        raise HTTPException(status_code=403, detail="Accès à l'historique d'appels de la compagnie non autorisé")
    tenant_id = await _company_tenant_id_portal(u, db)
    try:
        return await sipv_client.list_cdr(tenant_id, page=page, extension=extension)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# ── Admin: Portal Users Management ───────────────────────────────────────────

@router.get("/users", response_model=list[PortalUserOut])
async def list_portal_users(company_id: uuid.UUID | None = None, contact_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    q = select(PortalUser).join(Contact, Contact.id == PortalUser.contact_id).order_by(Contact.first_name, Contact.last_name)
    if company_id:
        q = q.where(PortalUser.company_id == company_id)
    if contact_id:
        q = q.where(PortalUser.contact_id == contact_id)
    from app.core import portal_perms
    rows = (await db.execute(q)).unique().scalars().all()
    for u in rows:
        await portal_perms.apply(db, u)       # TASK-017.4 : reflet des pastilles contact
    await db.commit()
    return [_out(await _reload(db, u.id)) for u in rows]


@router.get("/users/{user_id}/perms")
async def portal_user_perms(user_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-017.4 : ce que les pastilles contact donnent à cet accès, et quelle pastille donne quoi."""
    from app.core import portal_perms
    u = await db.get(PortalUser, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Accès portail introuvable")
    r = await portal_perms.compute(db, u.contact_id, u.company_id)
    return {"items": [{"key": k, "label": portal_perms.LABELS[k], "by": r["keys"][k]} for k in portal_perms.KEYS],
            "create_tickets": True, "poste": r["poste"]}

@router.post("/users", response_model=PortalUserOut, status_code=status.HTTP_201_CREATED)
async def create_portal_user(payload: PortalUserCreate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core.portal_access import check_identity_free
    contact = await db.get(Contact, payload.contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact introuvable")
    if (await db.execute(select(PortalUser.id).where(PortalUser.contact_id == contact.id))).first():
        raise HTTPException(status_code=400, detail="Ce contact a déjà un accès portail")
    await check_identity_free(db, contact)          # TASK-017.3 : courriel ou cellulaire
    data = payload.model_dump()
    import secrets
    given = data.pop("password")
    pw = given or secrets.token_urlsafe(32)     # TASK-017.2 : sans mot de passe, on se connecte par code
    u = PortalUser(**data, hashed_password=hash_password(pw), has_password=bool(given))
    db.add(u)
    await db.flush()
    from app.core import portal_perms
    await portal_perms.apply(db, u)        # TASK-017.4 : les privilèges viennent des pastilles contact, pas du formulaire
    await db.commit()
    return _out(await _reload(db, u.id))

@router.put("/users/{user_id}", response_model=PortalUserOut)
async def update_portal_user(user_id: uuid.UUID, payload: PortalUserUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(PortalUser).where(PortalUser.id == user_id))
    u = result.scalar_one_or_none()
    if not u:
        raise HTTPException(status_code=404, detail="Utilisateur portail introuvable")
    data = payload.model_dump(exclude_unset=True)
    if "password" in data:
        pw = data.pop("password")
        if pw:
            u.hashed_password, u.has_password = hash_password(pw), True
    for k, v in data.items():
        if k.startswith("can_"):
            continue                          # TASK-017.4 : privilèges = pastilles contact (une seule source)
        setattr(u, k, v)
    from app.core import portal_perms
    await portal_perms.apply(db, u)
    await db.commit()
    return _out(await _reload(db, u.id))

@router.put("/users/{user_id}/unlock", response_model=PortalUserOut)
async def unlock_portal_user(user_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Débloque un accès portail bloqué ou banni après des mauvais mots de passe (TASK-001.2), depuis ERPCRM."""
    u = await db.get(PortalUser, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Utilisateur portail introuvable")
    login_guard.unlock(u)
    await db.commit()
    return _out(await _reload(db, u.id))


from app.api.v1.endpoints.admin import require_admin      # réglages : privilège Administration (comme TASK-001.1)


@router.get("/login-security")
async def get_portal_login_security(_: User = Depends(require_admin)):
    return await login_guard.load(fresh=True, key=login_guard.PORTAL_KEY)


@router.put("/login-security")
async def put_portal_login_security(body: dict, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    try:
        return await login_guard.save(db, body, key=login_guard.PORTAL_KEY)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_portal_user(user_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(PortalUser).where(PortalUser.id == user_id))
    u = result.scalar_one_or_none()
    if not u:
        raise HTTPException(status_code=404, detail="Utilisateur portail introuvable")
    await db.delete(u)
    await db.commit()
