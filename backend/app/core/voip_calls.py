"""Appels avec le serveur VoIP (TASK-012.2) : cliquer un numéro pour appeler, pop-up quand le poste sonne.

Philippe 2026-11-19 : « cliquer sur les numéros de téléphone, que mon téléphone appelle… quand les clients m'appellent
(mon poste c'est le 221) le pop-up apparaît pour aller dans sa page d'entreprise ou de contact… 3 boutons : répondre,
entreprise et contact (contact n'apparaît que si c'est le numéro d'un contact) » ; « pour chacun des techniciens : un
appel au 221 n'apparaît pas au 223 ; un groupe qui fait sonner le 221 et le 223 : les deux ont le pop-up ».

Chaque utilisateur a son poste (users.voip_extension) sur un serveur VoIP (Admin → Intégrations ; users.voip_server_id,
vide = le premier UCM). Pour l'instant, seulement Grandstream UCM :
- appeler : action « dialOutbound » (caller = son poste, outbound = le numéro) : son téléphone sonne, puis il compose ;
- sonnerie : « listUnBridgedChannels » chaque seconde ; un canal « PJSIP/221-… » (ou SIP/) en état Ringing = le 221
  sonne, callernum = qui appelle. La table voip_ringing relaie vers les écrans (mise à jour en direct) ;
- répondre : API du téléphone Grandstream (GET http://{ip du téléphone}/cgi-bin/api-phone_operation?passcode=…&cmd=
  acceptcall) ; l'adresse vient du UCM (listAccount, champ addr) ; mot de passe admin des téléphones dans le serveur.
"""
import asyncio
import logging
import re
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import delete, func, select

log = logging.getLogger("voip_calls")
INTERVAL = 1.0
LAST: dict = {}          # serveur -> dernière erreur de lecture (mémoire)


def digits(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def dial_number(v: str) -> str:
    """Numéro à composer : 10 chiffres pour un numéro nord-américain (le UCM ajoute ce que ses routes demandent)."""
    d = digits(v)
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d


async def server_for(db, user) -> dict:
    from app.core import voip_servers
    servers = await voip_servers._raw(db)
    s = next((x for x in servers if x["id"] == user.voip_server_id), None) if user.voip_server_id else None
    s = s or next((x for x in servers if x.get("provider") == "ucm"), None)
    if not s:
        raise ValueError("Aucun UCM dans Admin → Intégrations → Serveur VoIP")
    if s.get("provider") != "ucm":
        raise ValueError(f"Les appels passent seulement par un UCM pour l'instant ({s.get('name')} est un autre type)")
    return s


def _client(s: dict) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10, verify=False)          # UCM local, certificat auto-signé


async def _phone_ip(c, s: dict, extension: str) -> str:
    """Adresse du téléphone d'un poste, donnée par le UCM (listAccount, champ addr)."""
    from app.core.voip_servers import Ucm
    acc = await Ucm(c, s).action("listAccount", options="extension,addr", item_num="1000", page="1", sidx="extension")
    row = next((a for a in acc.get("account") or [] if str(a.get("extension")) == str(extension)), None)
    addr = (row or {}).get("addr") or ""
    ip = addr.split(",")[0].strip().rsplit(":", 1)[0] if addr and addr != "-" else ""
    if not ip:
        raise ValueError(f"Le téléphone du poste {extension} n'est pas enregistré sur le UCM")
    return ip


async def dial(db, user, number: str) -> str:
    """« Appeler » (Philippe 2026-11-19) : le UCM compose (dialOutbound : il fait sonner le poste, puis appelle le
    numéro d'un coup, avec la vraie sonnerie dans l'oreillette) et ERPCRM fait décrocher le téléphone du poste dès qu'il
    sonne (CTI acceptcall), donc rien à toucher. Essayé puis abandonné : le téléphone qui tape les chiffres (api-send_key,
    un chiffre aux ~2 s, pas de sonnerie entendue). Depuis TASK-012.3 : api-make_call d'abord (il existe sur GXP2170 ;
    son « Invalid Request » du 2026-11-19 venait de « Click-To-Dial Feature » désactivé), le UCM en secours.
    Sans mot de passe des téléphones : le poste sonne et on décroche à la main."""
    from app.core.crypto import decrypt
    from app.core.voip_servers import Ucm
    if not user.voip_extension:
        raise ValueError("Ton poste n'est pas indiqué (Admin → Utilisateurs)")
    n = dial_number(number)
    if len(n) < 3:
        raise ValueError("Numéro invalide")
    ext = str(user.voip_extension)
    s = await server_for(db, user)
    async with _client(s) as c:
        ucm = Ucm(c, s)
        ip = await _phone_ip(c, s, ext) if s.get("phone_password") else None
        # TASK-012.3 (Philippe 2026-11-20) : le TÉLÉPHONE compose (api-make_call) -> un vrai appel sortant, le numéro est
        # dans son historique et « Recomposer » le rappelle (par le UCM, l'historique gardait un appel reçu du 221).
        # Exige « Click-To-Dial Feature » activé dans le téléphone (call.dial.clickToDial.enable, Non par défaut).
        # Refus du téléphone -> le UCM comme avant ; pas de réponse à temps -> on s'arrête (il compose peut-être déjà).
        if ip:
            try:
                r = await c.get(f"http://{ip}/cgi-bin/api-make_call",
                                params={"passcode": decrypt(s["phone_password"]), "phonenumber": n})
                # Succès = « "response": "success" » : le GXP2170 de Philippe répond aussi « "body": "" » quand il compose
                # (journal 2026-12-14/15) ; le lire comme un refus relançait l'appel par le UCM = 2 appels (TASK-012.6).
                if r.status_code == 200 and '"response":"success"' in r.text.replace(" ", ""):
                    return n
                log.warning("api-make_call refusé par %s (%s) : %s -- appel par le UCM", ip, r.status_code, r.text[:200])
            except httpx.TimeoutException:
                raise ValueError(f"Le téléphone ({ip}) n'a pas répondu à temps : vérifie s'il compose déjà avant de réessayer")
            except httpx.HTTPError as e:
                log.warning("api-make_call impossible sur %s (%s) -- appel par le UCM", ip, e)
        await ucm.action("dialOutbound", caller=ext, outbound=n)
        if not ip:
            return n
        for _ in range(25):                           # ~7 s : décrocher dès que le poste sonne
            await asyncio.sleep(0.3)
            j = await ucm.action("listUnBridgedChannels")
            if any(e == ext for (e, _chan) in ringing_extensions(j.get("channel") or [])):
                try:
                    r = await c.get(f"http://{ip}/cgi-bin/api-phone_operation",
                                    params={"passcode": decrypt(s["phone_password"]), "cmd": "acceptcall"})
                except httpx.HTTPError:
                    raise ValueError(f"Le UCM compose, mais le téléphone ({ip}) ne répond pas : décroche à la main")
                if '"body":true' not in r.text.replace(" ", ""):
                    raise ValueError("Le UCM compose, mais le téléphone n'a pas décroché : décroche à la main")
                return n
        raise ValueError("Le UCM compose, mais ton poste n'a pas sonné à temps : décroche à la main s'il sonne")


async def answer(db, user, ring) -> None:
    """Décroche le téléphone du poste (API du téléphone Grandstream)."""
    from app.core.crypto import decrypt
    from app.core.voip_servers import Ucm
    s = await server_for(db, user)
    if not s.get("phone_password"):
        raise ValueError("Mot de passe des téléphones absent (Admin → Intégrations → Serveur VoIP → Modifier)")
    async with _client(s) as c:
        ip = await _phone_ip(c, s, ring.extension)
        try:
            r = await c.get(f"http://{ip}/cgi-bin/api-phone_operation",
                            params={"passcode": decrypt(s["phone_password"]), "cmd": "acceptcall"})
        except httpx.HTTPError:
            raise ValueError(f"Le téléphone ({ip}) ne répond pas : décroche à la main")
        body = r.text.lower().replace(" ", "")
        # succès documenté : {"response": "success", "body": true} ; 401 / « unauthorized » = mot de passe ou Remote Control
        if r.status_code != 200 or '"body":true' not in body:
            hint = (" — dans le téléphone : Network > Remote Control : Action URI Support activé, adresse d'ERPCRM dans "
                    "« Action URI Allowed IP List », Remote Control Pop-up Window Support désactivé ; mot de passe = admin du téléphone"
                    if r.status_code == 401 or "unauthorized" in body else "")
            raise ValueError(f"Le téléphone refuse de répondre ({r.status_code}){hint} : décroche à la main")


async def match_caller(db, number: str) -> tuple:
    """(contact_id, company_id). Numéro d'une compagnie (téléphone bureau) -> la compagnie ; cellulaire d'un seul contact
    -> ce contact (et sa compagnie) ; plusieurs contacts avec ce numéro -> probablement la compagnie (Philippe)."""
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany
    d = digits(number)[-10:]
    if len(d) < 10:
        return None, None
    norm = lambda col: func.right(func.regexp_replace(col, r"\D", "", "g"), 10)
    from app.models.communication import CommunicationChannel
    cos = (await db.execute(select(Company.id).where(norm(Company.office_phone) == d).limit(5))).scalars().all()
    if not cos:                                    # autres numéros de la compagnie (Coordonnées), TASK-003.8
        cos = (await db.execute(select(Company.id).join(CommunicationChannel, CommunicationChannel.entity_id == Company.id)
                                .where(CommunicationChannel.channel_type == "phone", norm(CommunicationChannel.value) == d)
                                .limit(5))).scalars().all()
    mob = (await db.execute(select(Contact.id).where(norm(Contact.mobile) == d).limit(5))).scalars().all()
    other = (await db.execute(select(Contact.id).where((norm(Contact.phone) == d) | (norm(Contact.phone_other) == d))
                              .limit(5))).scalars().all()

    async def company_of(cid):
        links = (await db.execute(select(ContactCompany).where(ContactCompany.contact_id == cid,
                                                               ContactCompany.is_active.is_(True)))).scalars().all()
        link = next((x for x in links if x.is_primary), None) or (links[0] if links else None)
        return link.company_id if link else None

    contact = mob[0] if len(mob) == 1 else None
    if cos:
        return contact, cos[0]
    if contact:
        return contact, await company_of(contact)
    cands = list(dict.fromkeys(mob + other))
    if len(cands) == 1:
        return cands[0], await company_of(cands[0])
    if cands:
        companies = {await company_of(c) for c in cands} - {None}
        return None, (companies.pop() if len(companies) == 1 else None)
    return None, None


_CHAN = re.compile(r"^(?:PJSIP|SIP)/(\d+)-", re.I)


def ringing_extensions(channels: list) -> dict:
    """{(poste, canal): (numéro, nom)} pour les postes qui sonnent."""
    out = {}
    for ch in channels or []:
        m = _CHAN.match(str(ch.get("channel") or ""))
        # « Ringing » = le poste sonne (appel entrant). « Ring » = le poste compose lui-même (appel sortant, avec le numéro
        # sortant de l'entreprise comme appelant) : 2026-12-13, chaque appel fait du cellulaire s'affichait comme entrant.
        if not m or str(ch.get("state") or "").strip().lower() != "ringing":
            continue
        num, name = str(ch.get("callernum") or ""), str(ch.get("callername") or "")
        if num == m.group(1):                     # le poste lui-même (appel sortant) : pas de pop-up
            continue
        out[(m.group(1), str(ch["channel"]))] = (num if num not in ("s", "") else None, name or None)
    return out


async def _poll_server(db, s: dict, users: list):
    from app.core.voip_servers import Ucm
    from app.models.voip import VoipRinging
    async with _client(s) as c:
        j = await Ucm(c, s).action("listUnBridgedChannels")
    ringing = ringing_extensions(j.get("channel") or [])
    by_ext = {}
    for u in users:
        by_ext.setdefault(str(u.voip_extension), []).append(u)
    want = {}                                     # (user_id, canal) -> (poste, numéro, nom)
    for (ext, chan), (num, name) in ringing.items():
        for u in by_ext.get(ext, []):
            want[(u.id, chan)] = (ext, num, name)
    have = {(r.user_id, r.channel): r for r in (await db.execute(
        select(VoipRinging).where(VoipRinging.server_id == s["id"]))).scalars().all()}
    gone = [r.id for k, r in have.items() if k not in want]
    new = [(k, v) for k, v in want.items() if k not in have]
    if not gone and not new:                      # rien n'a changé : aucune écriture (pas d'annonce aux écrans)
        return
    if gone:
        await db.execute(delete(VoipRinging).where(VoipRinging.id.in_(gone)))
    from app.core.caller_card import log_call
    for (uid, chan), (ext, num, name) in new:
        await log_call(db, uid, ext, num, name)        # derniers appels (TASK-012.5) : un seul par appel, pas par appareil
        contact_id, company_id = await match_caller(db, num) if num else (None, None)
        db.add(VoipRinging(user_id=uid, server_id=s["id"], extension=ext, channel=chan, caller_num=num,
                           caller_name=name, contact_id=contact_id, company_id=company_id))
    await db.commit()


async def poll_once(db):
    from app.core import voip_servers
    from app.models.user import User
    from app.models.voip import VoipRinging
    users = (await db.execute(select(User).where(User.is_active.is_(True), User.voip_extension.is_not(None),
                                                 User.voip_extension != ""))).scalars().all()
    servers = await voip_servers._raw(db)
    ucms = [s for s in servers if s.get("provider") == "ucm"]
    if not ucms:
        return
    first = ucms[0]["id"]
    for s in ucms:
        mine = [u for u in users if (u.voip_server_id or first) == s["id"]]
        if not mine:
            continue
        try:
            await _poll_server(db, s, mine)
            LAST.pop(s["id"], None)
        except (ValueError, httpx.HTTPError) as e:
            await db.rollback()
            if LAST.get(s["id"]) != str(e):
                log.warning("Lecture des appels impossible (%s) : %s", s.get("name"), e)
            LAST[s["id"]] = str(e)
            stale = (await db.execute(select(VoipRinging.id).where(VoipRinging.server_id == s["id"]))).scalars().all()
            if stale:                             # serveur muet : pas de pop-up figé
                await db.execute(delete(VoipRinging).where(VoipRinging.id.in_(stale)))
                await db.commit()
            raise


async def run_voip_poller():
    from app.core.database import AsyncSessionLocal
    await asyncio.sleep(20)
    async with AsyncSessionLocal() as db:        # au démarrage : pas de pop-up resté d'avant
        from app.models.voip import VoipRinging
        if (await db.execute(select(func.count()).select_from(VoipRinging))).scalar():
            await db.execute(delete(VoipRinging))
            await db.commit()
    while True:
        wait = INTERVAL
        try:
            async with AsyncSessionLocal() as db:
                await poll_once(db)
        except (ValueError, httpx.HTTPError):
            wait = 15                             # UCM injoignable ou refus : on réessaie sans insister
        except Exception as e:                    # noqa: BLE001 -- la lecture reprend
            log.warning("Lecture des appels : %s", e)
            wait = 15
        await asyncio.sleep(wait)
