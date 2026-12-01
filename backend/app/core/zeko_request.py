"""Zéko règle une demande reçue (TASK-006.33, GO de Philippe 2026-11-17).

Philippe : « quand je demande à Zéko de régler ce courriel, il règle la question avec une confirmation s'il n'est pas
sûr, et s'il est sûr il crée un ticket déjà fermé avec la réponse » ; « le client reçoit le courriel automatiquement,
mais après que la demande ait été réglée / modifiée ».

Tout passe par un ticket : le bouton (dans un courriel ou dans un ticket) met la demande « analyse » sur le ticket
(`tickets.zeko_request`) ; la tâche de fond la lit avec le modèle local, puis LE PROGRAMME décide s'il est sûr :
  - demande connue (ACTIONS), client et personne connus, chaque valeur écrite telle quelle dans le courriel
    (numéro civique, code postal, ville, rue, téléphone, courriel), et différente de ce que la fiche a déjà ;
  - sûr -> changement fait, message au client dans le ticket, ticket fermé -> courriel « Ticket fermé » (TASK-006.30) ;
  - pas sûr -> une question « Je … ? » sur le ticket ; Oui -> même suite ; Non -> le ticket reste ouvert ;
  - autre chose (ou rien de sûr à proposer) -> « impossible » expliqué, le ticket reste ouvert pour le technicien.
Ancienne valeur jamais perdue : adresse désactivée (pas effacée), ancien téléphone / courriel dans les anciennes
coordonnées (TASK-002.8), et Journal.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import date, datetime, timezone

from sqlalchemy import select

log = logging.getLogger("zeko_request")

ACTIONS = {
    "adresse_facturation": "l'adresse de facturation",
    "telephone_compagnie": "le téléphone du bureau",
    "telephone_contact": "le téléphone",
    "cellulaire_contact": "le cellulaire",
    "courriel_contact": "le courriel",
}

PROMPT = """Un client de Simple IP (soutien informatique et téléphonie) a écrit cette demande. Dis ce qu'il demande, en JSON seulement, sans autre texte :
{{"action": "...", "valeurs": {{...}}, "resume": "une phrase courte"}}

Actions possibles (une seule) :
- "adresse_facturation" : changer l'adresse de facturation de l'entreprise. valeurs : {{"numero": "901", "rue": "route Marie-Victorin", "bureau": "", "ville": "Sorel-Tracy", "province": "QC", "code_postal": "J3R 1L2"}}
- "telephone_compagnie" : changer le numéro de téléphone principal de l'entreprise. valeurs : {{"numero": "450 555-1234"}}
- "telephone_contact" : changer le téléphone de la personne qui écrit. valeurs : {{"numero": "..."}}
- "cellulaire_contact" : changer le cellulaire de la personne qui écrit. valeurs : {{"numero": "..."}}
- "courriel_contact" : changer l'adresse courriel de la personne qui écrit. valeurs : {{"courriel": "..."}}
- "autre" : toute autre demande (panne, question, achat, plusieurs changements à la fois...). valeurs : {{}}

Copie chaque valeur EXACTEMENT comme elle est écrite dans la demande. Une valeur absente reste vide : n'invente rien.
Entreprise : {company}
Personne qui écrit : {contact}
Objet : {subject}
Demande :
{text}"""

_QUOTE = re.compile(r"^\s*(le .{0,120} a écrit\s*:?|on .{0,120} wrote\s*:?|-{2,}\s*(original message|message d'origine|message original)\s*-{2,}|"
                    r"_{8,}|de\s*:\s.+|from\s*:\s.+)\s*$", re.IGNORECASE)
_POSTAL = re.compile(r"^[A-Z]\d[A-Z]\s?\d[A-Z]\d$")


def own_text(body: str | None) -> str:
    """Le texte écrit par le client, sans les courriels cités en dessous (« Le … a écrit », « > … »)."""
    out = []
    for line in (body or "").replace("\r", "").split("\n"):
        if _QUOTE.match(line):
            break
        if line.lstrip().startswith(">"):
            continue
        out.append(line)
    return "\n".join(out).strip()


def _fold(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _digits(s: str | None) -> str:
    d = re.sub(r"\D", "", s or "")
    return d[1:] if len(d) == 11 and d.startswith("1") else d


def _in_text(value: str, text: str) -> bool:
    """La valeur est écrite dans la demande (sans tenir compte des accents, majuscules, ponctuation)."""
    v, t = _fold(value), f" {_fold(text)} "
    return bool(v) and f" {v} " in t


def _phone_fmt(d: str) -> str:
    return f"{d[0:3]}-{d[3:6]}-{d[6:]}" if len(d) == 10 else d


def addr_line(a) -> str:
    if not a:
        return "aucune"
    return f"{a.street_1}{', ' + a.street_2 if a.street_2 else ''}, {a.city} ({a.province}) {a.postal_code}"


def _new_addr_line(v: dict) -> str:
    return (f"{v['numero']} {v['rue']}{', bureau ' + v['bureau'] if v.get('bureau') else ''}, "
            f"{v['ville']} ({v['province']}) {v['code_postal']}")


async def _current(db, t, action):
    from app.core.owner import billing_address
    from app.models.company import Company
    from app.models.contact import Contact
    co = await db.get(Company, t.company_id)
    ct = await db.get(Contact, t.contact_id) if t.contact_id else None
    cur = {"adresse_facturation": lambda: addr_line(None),
           "telephone_compagnie": lambda: co.office_phone or "aucun",
           "telephone_contact": lambda: (ct.phone if ct else None) or "aucun",
           "cellulaire_contact": lambda: (ct.mobile if ct else None) or "aucun",
           "courriel_contact": lambda: (ct.email if ct else None) or "aucun"}[action]()
    if action == "adresse_facturation":
        cur = addr_line(await billing_address(db, co.id))
    return co, ct, cur


async def plan(db, t, req: dict, found: dict) -> dict:
    """Ce que le programme fera, vérifié contre la demande : {etat: pret|question|impossible, ...}."""
    text = req.get("demande") or ""
    action = (found.get("action") or "").strip()
    v = {k: str(x).strip() for k, x in (found.get("valeurs") or {}).items() if x is not None}
    resume = (found.get("resume") or "").strip()[:300]
    if action not in ACTIONS:
        return {"etat": "impossible", "resume": resume,
                "raison": "Je ne sais pas encore régler ce genre de demande moi-même : le ticket reste ouvert pour toi."}
    co, ct, cur = await _current(db, t, action)
    if action.endswith("_contact") and not ct:
        return {"etat": "impossible", "resume": resume, "raison": "Je ne sais pas quelle personne a écrit : relie le ticket à son contact."}
    doutes = []
    if action == "adresse_facturation":
        need = ("numero", "rue", "ville", "code_postal")
        miss = [k for k in need if not v.get(k)]
        if miss:
            return {"etat": "impossible", "resume": resume,
                    "raison": "L'adresse n'est pas complète dans la demande (" + ", ".join(m.replace("_", " ") for m in miss) + ")."}
        v["province"] = (v.get("province") or "QC").upper()[:2]
        cp = v["code_postal"].upper().replace(" ", "")
        if not _POSTAL.match(cp):
            return {"etat": "impossible", "resume": resume, "raison": f"Le code postal « {v['code_postal']} » n'est pas valide."}
        v["code_postal"] = f"{cp[:3]} {cp[3:]}"
        for k, label in (("numero", "numéro civique"), ("rue", "rue"), ("ville", "ville"), ("bureau", "bureau")):
            if v.get(k) and not _in_text(v[k], text):
                doutes.append(f"{label} « {v[k]} » pas écrit tel quel")
        if _fold(cp) not in _fold(text).replace(" ", ""):
            doutes.append(f"code postal « {v['code_postal']} » pas écrit tel quel")
        nouveau = _new_addr_line(v)
        if _fold(nouveau) == _fold(cur):
            return {"etat": "impossible", "resume": resume, "raison": "C'est déjà son adresse de facturation."}
    elif action == "courriel_contact":
        mail = v.get("courriel", "").lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", mail):
            return {"etat": "impossible", "resume": resume, "raison": "Le nouveau courriel n'est pas valide ou manque."}
        if mail not in text.lower():
            doutes.append(f"courriel « {mail} » pas écrit tel quel")
        v["courriel"] = nouveau = mail
        if mail == (cur or "").lower():
            return {"etat": "impossible", "resume": resume, "raison": "C'est déjà son courriel."}
    else:
        d = _digits(v.get("numero"))
        if len(d) != 10:
            return {"etat": "impossible", "resume": resume, "raison": "Le nouveau numéro n'est pas complet dans la demande."}
        if d not in _digits(text) and d not in re.sub(r"\D", "", text):
            doutes.append(f"numéro « {v.get('numero')} » pas écrit tel quel")
        v["numero"] = nouveau = _phone_fmt(d)
        if d == _digits(cur):
            return {"etat": "impossible", "resume": resume, "raison": "C'est déjà ce numéro."}
    qui = co.name if not action.endswith("_contact") else f"{ct.first_name} {ct.last_name}".strip()
    avant = _phone_fmt(_digits(cur)) if action.startswith(("telephone", "cellulaire")) and len(_digits(cur)) == 10 else cur
    texte = f"{ACTIONS[action]} de {qui} pour : {nouveau} (avant : {avant})"
    out = {"action": action, "valeurs": v, "resume": resume, "changement": texte, "avant": avant, "nouveau": nouveau, "doutes": doutes}
    if doutes:
        out.update(etat="question", question=f"Je change {texte} ? Pas sûr : {'; '.join(doutes)} dans la demande.")
    else:
        out["etat"] = "pret"
    return out


async def apply(db, t, p: dict, user_id) -> str:
    """Fait le changement prévu ; retourne la phrase pour le client. Rien n'est commité ici."""
    from app.core import branches, former_infos as fi
    from app.models.address import Address, AddressType
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.entity_log import EntityLog
    action, v = p["action"], p["valeurs"]
    co = await db.get(Company, t.company_id)
    note = f"Remplacé à la demande du client (ticket {t.number})"
    today = date.today()
    if action == "adresse_facturation":
        old = (await db.execute(select(Address).where(Address.entity_id == co.id, Address.address_type == AddressType.billing,
                                                      Address.is_active == True))).scalars().all()
        for a in old:                                   # désactivée, pas effacée : l'historique reste
            a.is_primary = a.is_active = False
        street = f"{v['numero']} {v['rue']}"
        db.add(Address(entity_id=co.id, address_type=AddressType.billing, street_1=street,
                       street_2=f"bureau {v['bureau']}" if v.get("bureau") else None, city=v["ville"],
                       province=v["province"], postal_code=v["code_postal"], country="CA", is_primary=True, is_active=True))
        db.add(EntityLog(entity_id=co.id, user_id=user_id, action="address_changed", field_name="Adresse de facturation",
                         old_value=p["avant"], new_value=p["nouveau"], description=note))
        await db.flush()
        if co.parent_company_id or await branches.branch_site(db, co.id):     # comme l'ajout à l'écran (TASK-002.4)
            await branches.sync_branch_site(db, co)
        return f"L'adresse de facturation a été changée pour : {p['nouveau']}."
    if action == "telephone_compagnie":
        if co.office_phone:
            await fi.add(db, co.id, "phone", co.office_phone, valid_to=today, note=note, user_id=user_id)
        db.add(EntityLog(entity_id=co.id, user_id=user_id, action="updated", field_name="Téléphone bureau",
                         old_value=co.office_phone, new_value=p["nouveau"], description=note))
        co.office_phone = p["nouveau"]
        return f"Le numéro de téléphone de {co.name} a été changé pour le {p['nouveau']}."
    ct = await db.get(Contact, t.contact_id)
    field, kind, label = {"telephone_contact": ("phone", "phone", "Votre numéro de téléphone"),
                          "cellulaire_contact": ("mobile", "phone", "Votre numéro de cellulaire"),
                          "courriel_contact": ("email", "email", "Votre adresse courriel")}[action]
    old = getattr(ct, field)
    if old:
        await fi.add(db, ct.id, kind, old, valid_to=today, note=note, user_id=user_id)
    db.add(EntityLog(contact_id=ct.id, user_id=user_id, action="updated", field_name=field, old_value=old,
                     new_value=p["nouveau"], description=note))
    setattr(ct, field, p["nouveau"])
    if action == "courriel_contact":                    # le courriel de la personne pour cette compagnie suit aussi
        from app.models.contact_company import ContactCompany
        for cc in (await db.execute(select(ContactCompany).where(ContactCompany.contact_id == ct.id,
                                                                 ContactCompany.company_id == co.id))).scalars().all():
            if cc.email and old and cc.email.lower() == old.lower():
                cc.email = p["nouveau"]
    return f"{label} a été changé pour : {p['nouveau']}."


async def finish(tid, user_id) -> None:
    """Changement fait -> message au client dans le ticket, ticket fermé, courriel « Ticket fermé » ; erreur gardée."""
    from app.api.v1.endpoints import tickets as T
    from app.core.database import AsyncSessionLocal
    from app.models.ticket import TicketMessage
    async with AsyncSessionLocal() as db:
        t = await T._get_ticket(tid, db)
        req = dict(t.zeko_request or {})
        p = req.get("plan") or {}
        try:
            phrase = await apply(db, t, p, user_id)
        except Exception as e:
            await db.rollback()
            t = await T._get_ticket(tid, db)
            req.update(etat="erreur", erreur=f"Le changement n'a pas pu être fait : {e}"[:500])
            t.zeko_request = req
            await db.commit()
            return
        # le texte du client est déjà le bon : pas de réécriture par Zéko (TASK-006.25)
        db.add(TicketMessage(ticket_id=t.id, user_id=user_id, author_kind="tech", body=phrase,
                             client_text=phrase, client_text_state="pret"))
        req.update(etat="fait", resultat=phrase, fait_le=datetime.now(timezone.utc).isoformat())
        t.zeko_request = req
        if not t.assigned_to_id:
            t.assigned_to_id = user_id
        await db.commit()
        t = await T._get_ticket(tid, db)
        if T._contact_email(t):
            try:
                await T.apply_summary(t, "ferme", db, user_id)
                return
            except Exception as e:
                await db.rollback()
                t = await T._get_ticket(tid, db)
                req = dict(t.zeko_request or {})
                req["erreur"] = f"Changement fait, mais le courriel « Ticket fermé » n'est pas parti : {e}"[:500]
                t.zeko_request = req
                await db.commit()
                return
        # personne à qui écrire : fermé quand même, dit sur le ticket -- même fermeture que « → Fermé » (TASK-006.52,
        # Philippe 2026-12-01 : « si le contact n'a pas de courriel, je veux avoir une facture quand même ») : chronos
        # arrêtés, facture créée (pas envoyée : aucun courriel)
        t.status = "ferme"
        T._close_open_periods(t, "fermeture")
        await db.flush()
        inv = await T._generate_invoice(t, db)
        t.closed_at = t.closed_at or datetime.now(timezone.utc)
        req["erreur"] = ("Changement fait et ticket fermé, mais ce contact n'a pas de courriel : le client n'a rien reçu."
                         + (f" Facture {inv.number} créée, à envoyer à la main." if inv else ""))
        t.zeko_request = req
        await db.commit()


async def analyse(tid) -> None:
    from app.api.v1.endpoints import tickets as T
    from app.core import zeko
    from app.core.database import AsyncSessionLocal
    from app.core.zeko_mail import _json
    async with AsyncSessionLocal() as db:
        t = await T._get_ticket(tid, db)
        req = dict(t.zeko_request or {})
        if req.get("etat") != "analyse":
            return
        contact = f"{t.contact.first_name} {t.contact.last_name}".strip() if t.contact else "inconnue"
        prompt = PROMPT.format(company=t.company.name, contact=contact, subject=req.get("objet") or t.title,
                               text=(req.get("demande") or "")[:4000])
    try:
        model = (await zeko.config())["model_chat"]
        found = _json(await zeko.complete([{"role": "user", "content": prompt}], purpose="zeko_request", model=model))
    except Exception as e:
        found, err = None, str(e)
    async with AsyncSessionLocal() as db:
        t = await T._get_ticket(tid, db)
        req = dict(t.zeko_request or {})
        if req.get("etat") != "analyse":                   # annulé pendant la lecture
            return
        if found is None:
            req.update(etat="erreur", erreur=f"Zéko n'a pas pu lire la demande : {err}"[:500])
        elif not found:
            req.update(etat="impossible", raison="Zéko n'a pas compris la demande : le ticket reste ouvert pour toi.")
        else:
            p = await plan(db, t, req, found)
            req.update(etat={"pret": "en_cours"}.get(p["etat"], p["etat"]), plan=p,
                       **({"question": p["question"]} if p.get("question") else {}),
                       **({"raison": p["raison"]} if p.get("raison") else {}))
        t.zeko_request = req
        await db.commit()
        go = req["etat"] == "en_cours"
        uid = req.get("par")
    if go:
        await finish(tid, uid)


async def run_pending() -> int:
    """Une demande à la fois (le modèle local est en file, TASK-006.27) : à lire, puis oui reçu à appliquer."""
    from app.core.database import AsyncSessionLocal
    from app.models.ticket import Ticket
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Ticket.id, Ticket.zeko_request).where(Ticket.zeko_request.is_not(None),
                                 Ticket.zeko_request["etat"].astext.in_(("analyse", "oui"))).limit(1))).all()
    for tid, req in rows:
        if req.get("etat") == "oui":
            async with AsyncSessionLocal() as db:
                from app.api.v1.endpoints import tickets as T
                t = await T._get_ticket(tid, db)
                r = dict(t.zeko_request)
                r["etat"] = "en_cours"
                t.zeko_request = r
                await db.commit()
            await finish(tid, req.get("oui_par") or req.get("par"))
        else:
            await analyse(tid)
    return len(rows)


async def run_poller():
    import asyncio
    await asyncio.sleep(25)
    while True:
        n = 0
        try:
            n = await run_pending()
        except Exception:
            log.exception("Demandes réglées par Zéko")
        await asyncio.sleep(1 if n else 4)
