"""Textos (TASK-047.21) : liste des conversations, fil d'un numéro, envoyer. Section de privilèges « courriels »."""
import uuid
from pathlib import Path
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import get_current_user
from app.core import sms
from app.core.database import get_db
from app.models.company import Company
from app.models.contact import Contact
from app.models.sms import SmsMessage
from app.models.user import User

router = APIRouter()


def _msg(m: SmsMessage) -> dict:
    return {"id": str(m.id), "direction": m.direction, "body": m.body, "media_count": m.media_count,
            "media": len(m.media) if m.media is not None else None, "status": m.status,
            "sent_by": m.sent_by, "sent_at": m.sent_at.isoformat(), "read": m.read_at is not None}


async def _names(db, contact_ids, company_ids) -> tuple[dict, dict]:
    cn = {i: f"{f or ''} {l or ''}".strip() for i, f, l in (await db.execute(
        select(Contact.id, Contact.first_name, Contact.last_name).where(Contact.id.in_(contact_ids)))).all()} if contact_ids else {}
    co = dict((await db.execute(select(Company.id, Company.name).where(Company.id.in_(company_ids)))).all()) if company_ids else {}
    return cn, co


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    import json
    from app.api.v1.endpoints.settings import get_setting
    from app.core.sms_sync import STATE_KEY
    p = await sms.public(db)
    try:
        st = json.loads(await get_setting(db, STATE_KEY) or "{}")
    except ValueError:
        st = {}
    from app.core.sms_sync import LAST
    return {"connected": p["has_key"], "channel": p.get("channel"), "last_sync": LAST.get("ok"), "error": LAST.get("error") or st.get("error")}


@router.get("/conversations")
async def conversations(q: str | None = Query(None), db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Un numéro = une conversation ; la plus récente d'abord."""
    last = (select(SmsMessage.number, func.max(SmsMessage.sent_at).label("at"),
                   func.count().filter(SmsMessage.direction == "in", SmsMessage.read_at.is_(None)).label("unread"))
            .group_by(SmsMessage.number).subquery())
    rows = (await db.execute(select(SmsMessage, last.c.unread).join(last, (last.c.number == SmsMessage.number)
                                                                   & (last.c.at == SmsMessage.sent_at))
                             .order_by(SmsMessage.sent_at.desc()))).all()
    seen, out = set(), []
    cn, co = await _names(db, {m.contact_id for m, _u in rows if m.contact_id}, {m.company_id for m, _u in rows if m.company_id})
    for m, unread in rows:
        if m.number in seen:
            continue
        seen.add(m.number)
        item = {"number": m.number, "contact_id": str(m.contact_id) if m.contact_id else None,
                "contact_name": cn.get(m.contact_id), "company_id": str(m.company_id) if m.company_id else None,
                "company_name": co.get(m.company_id), "last": _msg(m), "unread": unread}
        if q:
            ql = q.lower()
            hay = " ".join(str(x or "") for x in (m.number, item["contact_name"], item["company_name"], m.body)).lower()
            if ql not in hay and ql.replace(" ", "").replace("-", "") not in m.number:
                continue
        out.append(item)
    return out[:300]


async def _thread(db, number: str, mark_read: bool = True) -> dict:
    n = sms.normalize(number)
    if not n:
        raise HTTPException(status_code=422, detail="Numéro invalide")
    msgs = (await db.execute(select(SmsMessage).where(SmsMessage.number == n).order_by(SmsMessage.sent_at))).scalars().all()
    if mark_read and any(m.direction == "in" and m.read_at is None for m in msgs):   # sinon pas d'écriture (boucle d'écran)
        await db.execute(update(SmsMessage).where(SmsMessage.number == n, SmsMessage.direction == "in",
                                                  SmsMessage.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))
        await db.commit()
    contact_id = next((m.contact_id for m in reversed(msgs) if m.contact_id), None)
    company_id = next((m.company_id for m in reversed(msgs) if m.company_id), None)
    if not msgs:
        from app.core.sms_sync import match_number
        contact_id, company_id = await match_number(db, n)
    cn, co = await _names(db, {contact_id} - {None}, {company_id} - {None})
    return {"number": n, "contact_id": str(contact_id) if contact_id else None, "contact_name": cn.get(contact_id),
            "company_id": str(company_id) if company_id else None, "company_name": co.get(company_id),
            "messages": [_msg(m) for m in msgs]}


@router.get("/thread")
async def thread(number: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _thread(db, number)


class SendIn(BaseModel):
    number: str
    message: str


@router.post("/send")
async def send(body: SendIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    text = (body.message or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="Le texto est vide")
    ok, detail = await sms.send(db, body.number, text)
    if not ok:
        raise HTTPException(status_code=422, detail=detail)
    try:                                           # le message envoyé apparaît tout de suite dans le fil
        from app.core.sms_sync import sync
        await sync(db)
    except Exception:                              # noqa: BLE001 -- il arrivera à la lecture suivante
        await db.rollback()
    return await _thread(db, body.number, mark_read=False)


@router.get("/contact/{contact_id}")
async def contact_threads(contact_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Fiche contact : ses numéros qu'on peut texter (cellulaire d'abord) et le fil de chacun qui en a un."""
    c = await db.get(Contact, contact_id)
    if not c:
        raise HTTPException(status_code=404, detail="Contact introuvable")
    numbers = []
    for label, v in (("Cellulaire", c.mobile), ("Téléphone", c.phone), ("Autre téléphone", c.phone_other)):
        n = sms.normalize(v or "")
        if n and n not in [x["number"] for x in numbers]:
            numbers.append({"label": label, "number": n, "shown": v})
    for n in (await db.execute(select(SmsMessage.number).where(SmsMessage.contact_id == contact_id).distinct())).scalars():
        if n not in [x["number"] for x in numbers]:
            numbers.append({"label": "Textos", "number": n, "shown": n})
    have = set((await db.execute(select(SmsMessage.number).where(SmsMessage.number.in_([x["number"] for x in numbers])).distinct())).scalars()) if numbers else set()
    for x in numbers:
        x["has_texts"] = x["number"] in have
    return {"numbers": numbers}


MEDIA_DIR = Path(__file__).resolve().parents[4] / "storage" / "sms_media"
_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp", "image/heic": ".heic",
        "video/mp4": ".mp4", "video/3gpp": ".3gp", "audio/amr": ".amr", "audio/mpeg": ".mp3", "application/pdf": ".pdf",
        "text/vcard": ".vcf", "text/x-vcard": ".vcf", "text/plain": ".txt"}


@router.get("/media/{message_id}/{index}")
async def media(message_id: uuid.UUID, index: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Photo / fichier d'un texto (TASK-047.22). Le fournisseur demande la connexion : ERPCRM le lit une fois, garde une copie."""
    import mimetypes
    import httpx
    from fastapi.responses import FileResponse
    from app.core.sms_sync import _Reader
    m = await db.get(SmsMessage, message_id)
    if not m or not m.media or not (0 <= index < len(m.media)):
        raise HTTPException(status_code=404, detail="Pièce jointe introuvable")
    hit = [x for x in MEDIA_DIR.glob(f"{m.id}_{index}.*") if x.suffix != ".part"]
    if not hit:
        url = str(m.media[index])
        if not url.startswith("https://"):
            raise HTTPException(status_code=404, detail="Pièce jointe introuvable")
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                rd = _Reader(client, await sms._raw(db))
                await rd.open()
                r = await rd.fetch(url)
        except httpx.HTTPStatusError as e:
            raise HTTPException(status_code=404 if e.response.status_code == 404 else 502,
                                detail="Pièce jointe plus disponible chez ScopChat" if e.response.status_code == 404
                                else "ScopChat ne donne pas la pièce jointe pour le moment")
        except httpx.HTTPError:
            raise HTTPException(status_code=502, detail="ScopChat ne répond pas")
        ctype = (r.headers.get("content-type") or "application/octet-stream").split(";")[0].strip().lower()
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        p = MEDIA_DIR / f"{m.id}_{index}{_EXT.get(ctype) or mimetypes.guess_extension(ctype) or '.bin'}"
        tmp = p.with_suffix(p.suffix + ".part")
        tmp.write_bytes(r.content)
        tmp.replace(p)
        hit = [p]
    p = hit[0]
    ctype = next((k for k, v in _EXT.items() if v == p.suffix), None) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return FileResponse(p, media_type=ctype, filename=f"texto-{m.sent_at:%Y-%m-%d}-{index + 1}{p.suffix}",
                        content_disposition_type="inline")
