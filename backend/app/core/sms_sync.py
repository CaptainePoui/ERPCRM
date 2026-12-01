"""Textos reçus et envoyés : copie locale (sms_messages) lue chez le fournisseur toutes les minutes (TASK-047.21).

ScopChat, deux façons de lire (comme pour l'envoi, core/sms.py) :
- clé de canal : GET /channel-api/interactions, /channel-api/interactions/{id}/messages ;
- utilisateur (le cas de Philippe : pas le droit de créer une clé) : GET /tenant/me, /interactions/tenant/{id}?channelId=…,
  /messages/interaction/{id} (50 derniers ; messageId = les 50 d'avant).
Une conversation (« interaction ») est relue seulement si son dernier message n'est pas déjà ici. La 1re lecture prend
tout l'historique, marqué lu (pas 200 textos dans la cloche). Le numéro est relié au contact (cellulaire d'abord, puis
téléphone, autre téléphone, coordonnées) et à sa compagnie, sinon au téléphone d'une compagnie.
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import func, select, update

log = logging.getLogger("sms_sync")
INTERVAL = 60
STATE_KEY = "sms_sync_state"
LAST: dict = {}         # dernière lecture réussie / ratée, en mémoire (ne pas écrire en base chaque minute)


def _d10(v) -> str:
    d = re.sub(r"\D", "", str(v or ""))
    return d[-10:] if len(d) >= 10 else ""


def _when(v) -> datetime:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


async def match_number(db, number: str) -> tuple:
    """(contact_id, company_id) pour ce numéro, ou (None, None)."""
    from app.models.communication import CommunicationChannel
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany
    d = _d10(number)
    if not d:
        return None, None
    norm = lambda col: func.right(func.regexp_replace(col, r"\D", "", "g"), 10)
    contact = None
    for col in (Contact.mobile, Contact.phone, Contact.phone_other):
        contact = (await db.execute(select(Contact.id).where(norm(col) == d).limit(1))).scalar()
        if contact:
            break
    if not contact:
        ent = (await db.execute(select(CommunicationChannel.entity_id).where(
            CommunicationChannel.channel_type.in_(("phone", "mobile")), norm(CommunicationChannel.value) == d).limit(1))).scalar()
        if ent and await db.get(Contact, ent):
            contact = ent
        elif ent and await db.get(Company, ent):
            return None, ent
    if contact:
        links = (await db.execute(select(ContactCompany).where(ContactCompany.contact_id == contact,
                                                               ContactCompany.is_active.is_(True)))).scalars().all()
        link = next((x for x in links if x.is_primary), None) or (links[0] if links else None)
        return contact, (link.company_id if link else None)
    co = (await db.execute(select(Company.id).where(norm(Company.office_phone) == d).limit(1))).scalar()
    return None, co


class _Reader:
    """Lecture ScopChat selon le mode (clé ou utilisateur)."""

    def __init__(self, client, c: dict):
        from app.core import sms
        self.client, self.c, self.sms = client, c, sms
        self.base = (c.get("base_url") or sms.DEFAULT_URL["scopchat"]).rstrip("/")
        self.h = {}
        self.tenant = None

    async def open(self):
        from app.core.crypto import decrypt
        if self.c.get("api_key"):
            self.h = {"X-API-Key": decrypt(self.c["api_key"])}
            return
        if not self.sms._TOKEN.get("t"):
            await self._login()
        self.h = {"Authorization": f"Bearer {self.sms._TOKEN['t']}"}

    async def _login(self):
        from app.core.crypto import decrypt
        r = await self.client.post(f"{self.base}/login", json={"username": self.c["login_user"],
                                                               "password": decrypt(self.c["login_password"])})
        r.raise_for_status()
        self.sms._TOKEN["t"] = self.sms._token_of(r.json())

    async def get(self, path, **params):
        r = await self.client.get(f"{self.base}{path}", headers=self.h, params=params)
        if r.status_code == 401 and not self.c.get("api_key"):          # jeton expiré : une reconnexion
            await self._login()
            self.h = {"Authorization": f"Bearer {self.sms._TOKEN['t']}"}
            r = await self.client.get(f"{self.base}{path}", headers=self.h, params=params)
        r.raise_for_status()
        return r.json()

    async def interactions(self, offset: int, limit: int = 50) -> tuple[list, int]:
        page = {"limit": limit, **({"offset": offset} if offset else {})}    # offset=0 : erreur 500 chez ScopChat (vu 2026-11-19)
        if self.c.get("api_key"):
            j = await self.get("/channel-api/interactions", **page)
        else:
            if not self.tenant:
                me = await self.get("/tenant/me")
                self.tenant = (me.get("data") or me)["id"] if isinstance(me, dict) else None
            j = await self.get(f"/interactions/tenant/{self.tenant}", channelId=self.c.get("channel_id"), **page)
        lst = (j.get("interactions") or j.get("data") or j.get("items") or []) if isinstance(j, dict) else j
        total = int(j.get("totalCount") or len(lst)) if isinstance(j, dict) else len(lst)
        cid = self.c.get("channel_id")          # par sûreté : seulement NOTRE numéro (jamais celui d'un client)
        if cid:
            lst = [x for x in lst if not isinstance(x.get("channel"), dict) or x["channel"].get("id") in (None, cid)]
        return lst, total

    async def fetch(self, url: str) -> httpx.Response:
        """Une photo / un fichier d'un texto (l'adresse demande la connexion)."""
        r = await self.client.get(url, headers=self.h, follow_redirects=True)
        if r.status_code == 401 and not self.c.get("api_key"):
            await self._login()
            self.h = {"Authorization": f"Bearer {self.sms._TOKEN['t']}"}
            r = await self.client.get(url, headers=self.h, follow_redirects=True)
        r.raise_for_status()
        return r

    async def messages(self, iid: str, before: str | None = None) -> list:
        path = f"/channel-api/interactions/{iid}/messages" if self.c.get("api_key") else f"/messages/interaction/{iid}"
        j = await self.get(path, **({"messageId": before} if before else {}))
        if isinstance(j, dict):
            return j.get("messages") or j.get("data") or j.get("items") or []
        return j


def _media(m: dict) -> list[str]:
    return [u if isinstance(u, str) else (u.get("url") or "") for u in (m.get("mediaFiles") or []) if u]


async def _fill_media(db, rd, limit: int = 10):
    """Textos lus avant TASK-047.22 : on avait le nombre de photos, pas leur adresse. Relit leur conversation."""
    from app.models.sms import SmsMessage
    rows = (await db.execute(select(SmsMessage.conversation_id, func.min(SmsMessage.sent_at)).where(
        SmsMessage.media_count > 0, SmsMessage.media.is_(None), SmsMessage.conversation_id.is_not(None))
        .group_by(SmsMessage.conversation_id).limit(limit))).all()
    for iid, oldest in rows:
        found, before = {}, None
        while True:
            page = await rd.messages(iid, before)
            found.update({str(m["id"]): _media(m) for m in page if m.get("id") and _media(m)})
            if len(page) < 50 or min((_when(m.get("createdAt")) for m in page)) <= oldest:
                break
            before = min(page, key=lambda m: m.get("createdAt") or "")["id"]
        for m in (await db.execute(select(SmsMessage).where(SmsMessage.conversation_id == iid, SmsMessage.media_count > 0,
                                                            SmsMessage.media.is_(None)))).scalars():
            m.media = found.get(m.provider_id) or []      # [] = plus chez le fournisseur : on ne relit plus


async def sync(db, full: bool = False) -> dict:
    """Lit les nouveaux textos. full = tout relire (1re fois). Retourne {nouveaux, entrants}."""
    from app.api.v1.endpoints.settings import get_setting, set_setting
    from app.core import sms
    from app.models.sms import SmsMessage
    c = await sms._raw(db)
    if not (c.get("api_key") or c.get("login_password")):
        return {"nouveaux": 0, "entrants": 0}
    try:
        state = json.loads(await get_setting(db, STATE_KEY) or "{}")
    except (TypeError, ValueError):
        state = {}
    first = full or not state.get("initial_done")
    new = inbound = 0
    now = datetime.now(timezone.utc)
    async with httpx.AsyncClient(timeout=30) as client:
        rd = _Reader(client, c)
        await rd.open()
        offset, todo = 0, []
        while True:
            lst, total = await rd.interactions(offset)
            if not lst:
                break
            last_ids = [str(x.get("lastMessageId")) for x in lst if x.get("lastMessageId")]
            have = set((await db.execute(select(SmsMessage.provider_id).where(SmsMessage.provider_id.in_(last_ids)))).scalars())
            fresh = [x for x in lst if x.get("lastMessageId") and str(x["lastMessageId"]) not in have]
            todo += fresh
            offset += len(lst)
            # interactions récentes d'abord : une page sans rien de nouveau = on arrête (sauf 1re lecture)
            if offset >= total or (not first and not fresh):
                break
        for it in todo:
            number = sms.normalize(it.get("recipient") or (it.get("contact") or {}).get("accountId") or "") or str(it.get("recipient") or "")[:20]
            chan = ((it.get("channel") or {}).get("accountId") or c.get("channel_number") or "")[:20]
            msgs, before = [], None
            while True:
                page = await rd.messages(it["id"], before)
                msgs += page
                if not first or len(page) < 50:
                    break
                before = min(page, key=lambda m: m.get("createdAt") or "")["id"]
            ids = [str(m["id"]) for m in msgs if m.get("id")]
            have = set((await db.execute(select(SmsMessage.provider_id).where(SmsMessage.provider_id.in_(ids)))).scalars()) if ids else set()
            if not number:
                continue
            contact_id, company_id = await match_number(db, number)
            for m in msgs:
                mid = str(m.get("id") or "")
                if not mid or mid in have:
                    continue
                have.add(mid)
                out = str(m.get("direction") or "").upper() == "OUT"
                u = m.get("user") if isinstance(m.get("user"), dict) else None
                who = (f"{u.get('firstName') or ''} {u.get('lastName') or ''}".strip() if u else None) or \
                      ((m.get("apiKey") or {}).get("name") if isinstance(m.get("apiKey"), dict) else None)
                db.add(SmsMessage(provider="scopchat", provider_id=mid, conversation_id=str(it["id"]),
                                  direction="out" if out else "in", number=number, channel_number=chan,
                                  body=m.get("message") or "", media_count=len(_media(m)), media=_media(m) or None,
                                  status=m.get("statusCode"), sent_by=who if out else None, sent_at=_when(m.get("createdAt")),
                                  contact_id=contact_id, company_id=company_id,
                                  read_at=now if (first or out) else None))
                new += 1
                inbound += 0 if out else 1
        await db.flush()
        await _fill_media(db, rd)
    # numéros pas encore reconnus : un contact a pu être ajouté depuis
    for number in (await db.execute(select(SmsMessage.number).where(SmsMessage.contact_id.is_(None),
                                                                    SmsMessage.company_id.is_(None)).distinct())).scalars().all():
        contact_id, company_id = await match_number(db, number)
        if contact_id or company_id:
            await db.execute(update(SmsMessage).where(SmsMessage.number == number, SmsMessage.contact_id.is_(None),
                                                      SmsMessage.company_id.is_(None))
                             .values(contact_id=contact_id, company_id=company_id))
    if first or state.get("error"):
        if first:
            state["initial_done"] = now.isoformat(timespec="seconds")
        state.pop("error", None)
        await set_setting(db, STATE_KEY, json.dumps(state))
    await db.commit()
    LAST.update(ok=now.isoformat(timespec="seconds"), error=None)
    return {"nouveaux": new, "entrants": inbound if not first else 0}


async def run_sms_poller():
    from app.core.database import AsyncSessionLocal
    await asyncio.sleep(45)
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await sync(db)
        except Exception as e:                    # noqa: BLE001 -- la lecture reprend à la minute suivante
            log.warning("Lecture des textos impossible : %s", e)
            LAST["error"] = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC : {str(e)[:200]}"
        await asyncio.sleep(INTERVAL)
