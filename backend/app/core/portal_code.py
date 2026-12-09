"""Connexion au portail client par code -- TASK-017.2 (Philippe, 2026-12-04).

« un bouton envoyez-moi un code de confirmation, par texto ou par courriel… une série de chiffres » ; « on peut laisser le
lien actif tout le temps parce que c'est le courriel ou les textos qui vont avoir le code » ; « un lien dans le courriel ou
le texto : si ce n'est pas vous, annuler la demande, ça pourrait me mettre une alerte… l'IPv4 publique, d'où ça vient, et
la possibilité de la bannir ».

Code de 6 chiffres, valide 10 minutes, une seule fois, 5 essais ; 5 codes par heure au plus par accès. Le code est gardé
haché. Une demande pour un courriel inconnu reçoit la même réponse (on ne dit jamais quels courriels ont un accès).
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from html import escape

import httpx
from sqlalchemy import func, select

from app.core.security import hash_password, verify_password

log = logging.getLogger(__name__)

CODE_MINUTES = 10
MAX_ATTEMPTS = 5
MAX_PER_HOUR = 5
GENERIC = "Si ce courriel ou ce cellulaire a un accès au portail, un code vient d'être envoyé."


def _now():
    return datetime.now(timezone.utc)


def mask_phone(n: str) -> str:
    d = "".join(c for c in n or "" if c.isdigit())
    return f"•••-•••-{d[-4:]}" if len(d) >= 4 else "•••"


async def find_user(db, ident: str):
    """L'accès portail d'un courriel, ou d'un cellulaire (TASK-017.3 : un contact sans courriel se connecte par texto)."""
    from app.core.portal_access import digits10
    from app.models.contact import Contact
    from app.models.portal import PortalUser
    ident = (ident or "").strip()
    if "@" in ident:
        rows = (await db.execute(select(PortalUser).join(Contact, Contact.id == PortalUser.contact_id)
                                 .where(func.lower(Contact.email) == ident.lower()))).unique().scalars().all()
        return rows[0] if len(rows) == 1 else None
    d = digits10(ident)
    if not d:
        return None
    rows = (await db.execute(select(PortalUser, Contact.mobile).join(Contact, Contact.id == PortalUser.contact_id)
                             .where(Contact.mobile.is_not(None)))).unique().all()
    found = [u for u, mob in rows if digits10(mob) == d]
    return found[0] if len(found) == 1 else None


async def log_event(db, portal_user_id, kind: str, method: str | None = None, what: str | None = None, object_id=None,
                    label: str | None = None, ip: str | None = None, geo: bool = True) -> None:
    """Journal du portail (TASK-017.3). Ne fait pas le commit ; une connexion garde aussi le lieu de l'IP."""
    from app.models.portal_security import PortalEvent
    place = (await geolocate(ip))[:255] if (geo and ip) else None
    db.add(PortalEvent(portal_user_id=portal_user_id, kind=kind, method=method, what=what, object_id=object_id,
                       label=label, ip=ip or None, geo=place or None))


async def request_code(db, email: str, channel: str, ip: str) -> str:
    """Envoie un code ; retourne le message à montrer. ValueError = message d'erreur à montrer."""
    from app.core import devis_flow, login_guard, sms
    from app.core.email import _send
    from app.models.contact import Contact
    from app.models.portal_security import PortalLoginCode
    channel = "sms" if channel == "sms" or "@" not in (email or "") else "email"     # un cellulaire -> texto
    u = await find_user(db, email)
    if channel == "sms" and "@" in (email or ""):
        contact = await db.get(Contact, u.contact_id) if u else None
        if not contact or not (contact.mobile or "").strip():
            raise ValueError("Aucun cellulaire au dossier pour ce courriel : recevez le code par courriel.")
    if not u or not u.is_active or login_guard.refusal(u, banned_msg=login_guard.PORTAL_BANNED):
        return GENERIC
    recent = (await db.execute(select(func.count()).select_from(PortalLoginCode).where(
        PortalLoginCode.portal_user_id == u.id, PortalLoginCode.created_at > _now() - timedelta(hours=1)))).scalar() or 0
    if recent >= MAX_PER_HOUR:
        raise ValueError("Trop de codes demandés : réessayez dans une heure.")
    contact = await db.get(Contact, u.contact_id)
    code = f"{secrets.randbelow(1_000_000):06d}"
    cancel = secrets.token_urlsafe(24)
    to = contact.mobile.strip() if channel == "sms" else contact.email.strip()
    row = PortalLoginCode(portal_user_id=u.id, code_hash=hash_password(code), channel=channel, sent_to=to[:255],
                          cancel_token=cancel, ip=ip or None, expires_at=_now() + timedelta(minutes=CODE_MINUTES))
    db.add(row)
    await db.flush()
    cancel_url = devis_flow.public_url(f"/portal/annuler/{cancel}")
    if channel == "sms":
        ok, why = await sms.send(db, to, f"Simple IP : votre code de connexion au portail est {code} (valide {CODE_MINUTES} min). "
                                         f"Ce n'est pas vous ? {cancel_url}")
        if not ok:
            await db.rollback()
            raise ValueError(f"Le texto n'a pas pu partir ({why}) : recevez le code par courriel.")
        await db.commit()
        return f"Un code a été envoyé par texto au {mask_phone(to)}."
    html = (f"<div style=\"font-family:Arial,sans-serif;max-width:520px;margin:20px auto;color:#1e293b\">"
            f"<h2 style=\"margin:0 0 12px\">Votre code de connexion</h2>"
            f"<p>Voici votre code pour vous connecter au portail client Simple IP :</p>"
            f"<p style=\"font-size:30px;font-weight:bold;letter-spacing:6px;margin:18px 0\">{code}</p>"
            f"<p>Il est valide {CODE_MINUTES} minutes et ne sert qu'une fois.</p>"
            f"<p style=\"margin-top:22px;font-size:13px;color:#64748b\">Ce n'est pas vous qui avez demandé ce code ? "
            f"<a href=\"{cancel_url}\">Annuler la demande</a> — nous serons avertis.</p></div>")
    ok = await _send(to, f"Votre code de connexion : {code}", html)
    if ok is False:
        await db.rollback()
        raise ValueError("Le courriel n'a pas pu partir. Réessayez dans un moment.")
    await db.commit()
    return GENERIC


async def verify_code(db, email: str, code: str, ip: str):
    """Le PortalUser si le code est bon, sinon ValueError (message à montrer)."""
    from app.core import login_guard
    from app.models.portal_security import PortalLoginCode
    u = await find_user(db, email)
    bad = "Code invalide ou expiré : demandez-en un nouveau."
    if not u or not u.is_active:
        raise ValueError(bad)
    blocked = login_guard.refusal(u, banned_msg=login_guard.PORTAL_BANNED)
    if blocked:
        raise ValueError(blocked[1])
    row = (await db.execute(select(PortalLoginCode).where(
        PortalLoginCode.portal_user_id == u.id, PortalLoginCode.used_at.is_(None), PortalLoginCode.cancelled_at.is_(None),
        PortalLoginCode.expires_at > _now()).order_by(PortalLoginCode.created_at.desc()).limit(1))).scalar_one_or_none()
    if not row or row.attempts >= MAX_ATTEMPTS:
        raise ValueError(bad)
    row.attempts += 1
    if not verify_password("".join(c for c in code or "" if c.isdigit()), row.code_hash):
        await db.commit()
        raise ValueError("Code incorrect." if row.attempts < MAX_ATTEMPTS else bad)
    row.used_at = _now()
    login_guard.succeeded(u)
    u.last_login = _now()
    await log_event(db, u.id, "login", method=f"code_{row.channel}", ip=ip)     # TASK-017.3
    await db.commit()
    return u


async def geolocate(ip: str) -> str:
    """« Montréal, Québec, Canada — Vidéotron » (service gratuit ip-api.com ; vide si inconnu ou injoignable)."""
    if not ip:
        return ""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            j = (await c.get(f"http://ip-api.com/json/{ip}", params={"fields": "status,country,regionName,city,isp"})).json()
    except Exception:                                    # noqa: BLE001
        return ""
    if j.get("status") != "success":
        return ""
    place = ", ".join(x for x in (j.get("city"), j.get("regionName"), j.get("country")) if x)
    return f"{place} — {j['isp']}" if j.get("isp") else place


async def cancel(db, token: str) -> bool:
    """« Ce n'est pas moi » : code annulé, alerte (courriel au propriétaire + cloche). False si le lien est inconnu."""
    from app.core import devis_flow
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.portal import PortalUser
    from app.models.portal_security import PortalLoginCode
    row = (await db.execute(select(PortalLoginCode).where(PortalLoginCode.cancel_token == token))).scalar_one_or_none()
    if not row:
        return False
    if row.cancelled_at:
        return True
    row.cancelled_at = _now()
    row.geo = (await geolocate(row.ip or ""))[:255] or None
    await db.commit()
    u = await db.get(PortalUser, row.portal_user_id)
    contact = await db.get(Contact, u.contact_id) if u else None
    co = await db.get(Company, u.company_id) if u else None
    who = f"{contact.first_name or ''} {contact.last_name or ''}".strip() if contact else "?"
    used = " Le code avait DÉJÀ servi à se connecter." if row.used_at else " Le code n'avait pas servi."
    await devis_flow._notify_owner(
        db, f"Tentative de connexion au portail — {who} ({co.name if co else ''})",
        f"<p>{escape(who)} ({escape(co.name if co else '')}) dit ne pas avoir demandé le code de connexion envoyé "
        f"le {row.created_at:%Y-%m-%d %H:%M} UTC par {'texto' if row.channel == 'sms' else 'courriel'}.{used}</p>"
        f"<p>Demande faite depuis l'adresse IP <strong>{escape(row.ip or 'inconnue')}</strong>"
        f"{' (' + escape(row.geo) + ')' if row.geo else ''}.</p>"
        f"<p><a href=\"{devis_flow.public_url('/securite')}\">Voir et bannir cette IP dans ERPCRM</a></p>")
    return True
