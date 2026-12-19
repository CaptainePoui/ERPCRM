"""Fiche d'un appelant et « Ajouter ce numéro à un contact » (TASK-012.5), partagées par l'ERP (fenêtre d'appel,
derniers appels) et l'app mobile.

Philippe 2026-12-10 : « relier le numéro de téléphone avec un ticket déjà en cours et le contact… voir s'il a des
factures en souffrance… ajouter le dernier numéro qui m'a appelé en contact… partir juste par trouver un contact avec le
champ de recherche… une johanne qui n'a pas de h dans son nom tu vas nous sortir les autres Johannes ».

- Factures en souffrance = même règle que le tableau de bord des factures (TASK-059) : facture émise (envoyée, en
  retard, partiellement payée), solde > 0, échéance dépassée, sauf le troc (TASK-059.1).
- Recherche tolérante : même normalisation et même distance que la détection des doublons (core/duplicates.py,
  TASK-003.3) : sans accents ni majuscules, 1 lettre d'écart (2 pour un mot de 8 lettres et plus).
- Le numéro s'ajoute dans un des trois champs du contact (cellulaire, téléphone, autre) : ce sont eux que la
  reconnaissance des appels lit (voip_calls.match_caller). Un champ déjà rempli n'est remplacé que sur demande, et
  l'ancien numéro reste au journal du contact.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.core.duplicates import _distance, digits, norm

FIELDS = {"mobile": "Cellulaire", "phone": "Téléphone", "phone_other": "Autre"}
OPEN_TICKET = ("ferme", "facture")
CALL_DEDUP = timedelta(minutes=2)       # même appelant, même poste : un seul appel (plusieurs appareils, re-sonnerie)


def fmt_phone(n: str) -> str:
    d = re.sub(r"\D", "", n or "")
    if len(d) == 11 and d[0] == "1":
        d = d[1:]
    return f"{d[:3]} {d[3:6]}-{d[6:]}" if len(d) == 10 else (n or "").strip()


async def overdue(db, company_id) -> dict | None:
    """{n, total, oldest_days} des factures en souffrance de la compagnie, ou None s'il n'y en a pas."""
    if not company_id:
        return None
    from app.api.v1.endpoints.payments import settled_amounts
    from app.core import clock
    from app.models.invoice import Invoice
    today = clock.today()
    invs = (await db.execute(select(Invoice).where(
        Invoice.company_id == company_id, Invoice.credit_of_id.is_(None),
        Invoice.status.in_(["envoyee", "en_retard", "partiellement_payee"]),
        Invoice.due_date.is_not(None), Invoice.due_date < today))).scalars().all()
    from app.core import barter as bt
    troc_cos = await bt.troc_company_ids(db)
    invs = [i for i in invs if not bt.is_troc(i, troc_cos)]      # TASK-005.41 : facture ou pastille « troc »
    if not invs:
        return None
    paid = await settled_amounts(db, [i.id for i in invs])
    n, total, oldest = 0, Decimal("0"), 0
    for i in invs:
        bal = Decimal(i.total) - (paid.get(i.id) or Decimal("0"))
        if bal <= Decimal("0.004"):
            continue
        n += 1
        total += bal
        oldest = max(oldest, (today - i.due_date).days)
    return {"n": n, "total": float(round(total, 2)), "oldest_days": oldest} if n else None


async def card(db, contact_id, company_id) -> dict:
    """Contact, compagnie, ticket en cours (du contact, sinon nombre de tickets ouverts de la compagnie), souffrance."""
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.ticket import Ticket
    c = await db.get(Contact, contact_id) if contact_id else None
    co = await db.get(Company, company_id) if company_id else None
    t, co_open = None, 0
    if contact_id:
        t = (await db.execute(select(Ticket).where(Ticket.contact_id == contact_id, Ticket.status.not_in(OPEN_TICKET))
                              .order_by(Ticket.updated_at.desc()).limit(1))).scalar()
    if not t and company_id:
        co_open = (await db.execute(select(func.count()).select_from(Ticket).where(
            Ticket.company_id == company_id, Ticket.status.not_in(OPEN_TICKET)))).scalar() or 0
    return {"contact": {"id": str(c.id), "name": f"{c.first_name or ''} {c.last_name or ''}".strip()} if c else None,
            "company": {"id": str(co.id), "name": co.name} if co else None,
            "ticket": {"id": str(t.id), "number": t.number, "title": t.title} if t else None,
            "company_open_tickets": co_open,
            "overdue": await overdue(db, co.id if co else None)}


# ------------------------------------------------------------------ derniers appels

async def log_call(db, user_id, extension: str, caller_num: str | None, caller_name: str | None):
    """Un appel par sonnerie, pas par appareil : rien si le même appelant a sonné au même poste il y a < 2 min."""
    from app.models.voip import VoipCallLog
    since = datetime.now(timezone.utc) - CALL_DEDUP
    q = select(VoipCallLog.id).where(VoipCallLog.user_id == user_id, VoipCallLog.started_at >= since, VoipCallLog.direction == "in")
    q = q.where(VoipCallLog.caller_num == caller_num) if caller_num else q.where(VoipCallLog.caller_num.is_(None))
    if (await db.execute(q.limit(1))).scalar():
        return
    db.add(VoipCallLog(user_id=user_id, extension=extension, caller_num=caller_num, caller_name=caller_name))


async def log_outgoing(user_id, extension: str, number: str):
    """Appel fait par l'app (noté par le relais SIP au 1er INVITE ; 2026-12-12, historique sous le clavier)."""
    from app.core.database import AsyncSessionLocal
    from app.models.voip import VoipCallLog
    async with AsyncSessionLocal() as db:
        db.add(VoipCallLog(user_id=user_id, extension=extension, caller_num=number, direction="out"))
        await db.commit()


async def recent_calls(db, user_id, limit: int = 30) -> list[dict]:
    from app.core.voip_calls import match_caller
    from app.models.voip import VoipCallLog
    rows = (await db.execute(select(VoipCallLog).where(VoipCallLog.user_id == user_id)
                             .order_by(VoipCallLog.started_at.desc()).limit(limit))).scalars().all()
    out, cache = [], {}
    for r in rows:
        if r.caller_num not in cache:
            ids = await match_caller(db, r.caller_num) if r.caller_num else (None, None)
            cache[r.caller_num] = await card(db, *ids)
        out.append({"id": str(r.id), "at": r.started_at.isoformat(), "number": r.caller_num, "number_fmt": fmt_phone(r.caller_num),
                    "caller_name": r.caller_name, "direction": r.direction, **cache[r.caller_num]})
    return out


# ------------------------------------------------------------------ recherche tolérante

def _words(s: str | None) -> list[str]:
    return [w for w in (norm(x) for x in re.split(r"[\s\-'’.,/]+", s or "")) if w]


def _word_score(q: str, w: str) -> int:
    """3 = début exact ; 2 = mot exact à une faute près ; 1 = début à une faute près ; 0 = rien."""
    if w.startswith(q):
        return 3
    lim = 1 if len(q) <= 7 else 2
    if len(q) >= 3 and _distance(q, w, lim) <= lim:
        return 2
    if len(q) >= 4 and len(w) > len(q) and _distance(q, w[:len(q)], lim) <= lim:
        return 1
    return 0


async def search_contacts(db, q: str, limit: int = 15) -> list[dict]:
    """Contacts actifs dont chaque mot cherché ressemble à un mot du nom (ou de la compagnie) ; ou dont un numéro
    contient les chiffres tapés."""
    from sqlalchemy.orm import selectinload
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany
    qwords = _words(q)
    qd = re.sub(r"\D", "", q or "")
    if not qwords and len(qd) < 4:
        return []
    rows = (await db.execute(select(Contact).where(Contact.is_active.is_(True)).options(
        selectinload(Contact.contact_companies).selectinload(ContactCompany.company)))).scalars().all()
    found = []
    for c in rows:
        comps = [l.company.name for l in (c.contact_companies or []) if l.is_active and l.company]
        phones = [p for p in (c.mobile, c.phone, c.phone_other) if p]
        score = 0
        if len(qd) >= 4 and any(qd in re.sub(r"\D", "", p) for p in phones):
            score = 10
        elif qwords:
            name_w = _words(c.first_name) + _words(c.last_name)
            comp_w = [w for n in comps for w in _words(n)]
            total = 0
            for qw in qwords:
                best = max([_word_score(qw, w) for w in name_w] + [_word_score(qw, w) - 1 for w in comp_w] + [0])
                if best <= 0:
                    total = 0
                    break
                total += best
            score = total
        if score:
            found.append((score, f"{c.first_name or ''} {c.last_name or ''}".strip(), c, comps))
    found.sort(key=lambda x: (-x[0], norm(x[1])))
    return [{"id": str(c.id), "name": name, "companies": comps,
             "numbers": {k: getattr(c, k) for k in FIELDS if getattr(c, k)}} for _s, name, c, comps in found[:limit]]


# ------------------------------------------------------------------ ajouter le numéro

class NumberError(ValueError):
    pass


async def add_number(db, contact_id, number: str, field: str, actor_id, replace: bool = False) -> dict:
    """Met le numéro dans le champ choisi du contact ; journal du contact (ancienne et nouvelle valeur). Ne commit pas."""
    from app.models.contact import Contact
    from app.models.entity_log import EntityLog
    if field not in FIELDS:
        raise NumberError("Champ inconnu")
    d = digits(number)
    if len(d) < 10:
        raise NumberError("Numéro invalide")
    c = await db.get(Contact, contact_id)
    if not c:
        raise NumberError("Contact introuvable")
    for k in FIELDS:
        if digits(getattr(c, k)) == d:
            return {"ok": True, "already": True, "field": k, "label": FIELDS[k]}
    old = getattr(c, field)
    if old and not replace:
        raise NumberError(f"{FIELDS[field]} contient déjà {old}")
    new = fmt_phone(number)
    db.add(EntityLog(entity_id=c.id, user_id=actor_id, action="field_change", field_name=field,
                     old_value=old, new_value=new))
    setattr(c, field, new)
    return {"ok": True, "already": False, "field": field, "label": FIELDS[field], "replaced": old}


LAST_CALL_WINDOW = timedelta(minutes=10)     # Philippe : « je veux qu'il disparaisse quand ça fait plus de 10 min »


async def last_unknown(db, user_id) -> dict | None:
    """Dernier appel reçu il y a moins de 10 min, si son numéro n'est encore dans aucun contact (bouton « ajouter en
    contact »). None sinon (appel plus vieux, numéro masqué, ou déjà ajouté)."""
    from app.core.voip_calls import match_caller
    from app.models.voip import VoipCallLog
    r = (await db.execute(select(VoipCallLog).where(VoipCallLog.user_id == user_id, VoipCallLog.direction == "in")
                          .order_by(VoipCallLog.started_at.desc()).limit(1))).scalar()
    if not r or not r.caller_num or r.started_at < datetime.now(timezone.utc) - LAST_CALL_WINDOW:
        return None
    contact_id, company_id = await match_caller(db, r.caller_num)
    if contact_id:
        return None
    from app.models.company import Company
    co = await db.get(Company, company_id) if company_id else None
    return {"number": r.caller_num, "number_fmt": fmt_phone(r.caller_num), "at": r.started_at.isoformat(),
            "expires_at": (r.started_at + LAST_CALL_WINDOW).isoformat(), "company": co.name if co else None}


async def create_from_call(db, user, first: str, last: str, number: str, kind: str, other: str | None = None,
                           company_id=None, allow_duplicate: bool = False) -> dict:
    """Nouveau contact depuis un appel (Philippe 2026-12-10 : « on ne saura pas si c'est le numéro de l'entreprise ou si
    c'est le numéro de cellulaire je pourrais demander au client et cliquer sur celui qui est destiné… si c'est
    cellulaire je peux demander le numéro de l'entreprise »).
    kind = « mobile » (le numéro appelant est son cellulaire) ou « company » (c'est le numéro de l'entreprise) ; `other`
    = l'autre numéro, s'il est donné. Le numéro de l'entreprise va au téléphone de la compagnie choisie s'il est vide
    (journal de la compagnie), sinon au champ « Téléphone » du contact. Création par la même route que l'ERP
    (doublons TASK-003.3 -> 409), puis lien à la compagnie. Fait le commit."""
    from app.api.v1.endpoints.contacts import create_contact
    from app.models.company import Company
    from app.models.contact_company import ContactCompany
    from app.models.entity_log import EntityLog
    from app.schemas.contact import ContactCreate
    if kind not in ("mobile", "company") or not (first or "").strip():
        raise NumberError("Prénom et genre de numéro requis")
    mobile_num = number if kind == "mobile" else other
    office_num = number if kind == "company" else other
    if mobile_num and len(digits(mobile_num)) < 10 or office_num and len(digits(office_num)) < 10:
        raise NumberError("Numéro invalide")
    co = await db.get(Company, company_id) if company_id else None
    if company_id and not co:
        raise NumberError("Compagnie introuvable")
    set_company_phone = bool(co and office_num and not co.office_phone)
    contact_phone = office_num if office_num and not set_company_phone and not (co and digits(co.office_phone) == digits(office_num)) else None
    out = await create_contact(ContactCreate(first_name=first.strip(), last_name=(last or "").strip(), allow_duplicate=allow_duplicate,
                                             mobile=fmt_phone(mobile_num) if mobile_num else None,
                                             phone=fmt_phone(contact_phone) if contact_phone else None), db, user)
    if co:
        db.add(ContactCompany(contact_id=out.id, company_id=co.id, is_primary=True))
        if set_company_phone:
            db.add(EntityLog(entity_id=co.id, user_id=user.id, action="field_change", field_name="office_phone",
                             old_value=None, new_value=fmt_phone(office_num)))
            co.office_phone = fmt_phone(office_num)
        await db.commit()
    return {"id": str(out.id), "name": f"{out.first_name} {out.last_name}".strip(), "company_phone_set": set_company_phone}
