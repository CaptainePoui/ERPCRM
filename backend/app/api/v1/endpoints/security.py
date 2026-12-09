"""Administration -> Intégrations -> Sécurité du portail : Cloudflare, IP bannies, tentatives de connexion signalées
(« ce n'est pas moi ») -- TASK-017.2 (2026-12-04). Section de privilèges : Administration (chemin inconnu de _ROUTES)."""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import get_current_user
from app.core import cloudflare, ip_block
from app.core.database import get_db
from app.models.user import User

router = APIRouter()


class CloudflareIn(BaseModel):
    zone: str | None = None
    token: str | None = None          # vide = garder ; « - » = effacer


@router.get("/cloudflare")
async def get_cf(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.api.v1.endpoints.settings import get_setting
    return {"zone": await get_setting(db, "cloudflare_zone") or "", "token_set": bool(await get_setting(db, "cloudflare_token_enc"))}


@router.put("/cloudflare")
async def put_cf(p: CloudflareIn, db: AsyncSession = Depends(get_db), u: User = Depends(get_current_user)):
    from app.api.v1.endpoints.settings import set_setting
    from app.core.crypto import encrypt
    if p.zone is not None:
        await set_setting(db, "cloudflare_zone", p.zone.strip().lower())
    if p.token:
        await set_setting(db, "cloudflare_token_enc", "" if p.token.strip() == "-" else encrypt(p.token.strip()))
    await db.commit()
    return await get_cf(db, u)


@router.post("/cloudflare/test")
async def test_cf(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    try:
        return {"ok": True, "detail": await cloudflare.test(db)}
    except Exception as e:                               # noqa: BLE001
        return {"ok": False, "detail": str(e)}


def _ip_out(b, alerts_by_ip=None):
    return {"id": str(b.id), "ip": b.ip, "reason": b.reason, "created_at": b.created_at,
            "cloudflare": bool(b.cloudflare_rule_id), "cloudflare_error": b.cloudflare_error}


@router.get("/blocked-ips")
async def list_blocked(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.portal_security import BlockedIp
    rows = (await db.execute(select(BlockedIp).order_by(BlockedIp.created_at.desc()))).scalars().all()
    return [_ip_out(b) for b in rows]


class BlockIn(BaseModel):
    ip: str
    reason: str | None = None


@router.post("/blocked-ips")
async def add_blocked(p: BlockIn, db: AsyncSession = Depends(get_db), u: User = Depends(get_current_user)):
    import ipaddress
    from app.models.portal_security import BlockedIp
    try:
        ip = str(ipaddress.ip_address(p.ip.strip()))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Adresse IP invalide : {p.ip}")
    if (await db.execute(select(BlockedIp).where(BlockedIp.ip == ip))).scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"{ip} est déjà bannie")
    b = BlockedIp(ip=ip, reason=(p.reason or "").strip()[:2000] or None, created_by_user_id=u.id)
    if await cloudflare.configured(db):
        try:
            b.cloudflare_rule_id = await cloudflare.block(db, ip, f"ERPCRM : {b.reason or 'bannie depuis ERPCRM'}")
        except Exception as e:                           # noqa: BLE001 -- bannie dans ERPCRM quand même
            b.cloudflare_error = str(e)[:2000]
    db.add(b)
    await db.commit()
    ip_block.forget()
    return _ip_out(b)


@router.delete("/blocked-ips/{bid}")
async def remove_blocked(bid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.portal_security import BlockedIp
    b = await db.get(BlockedIp, bid)
    if not b:
        raise HTTPException(status_code=404, detail="Introuvable")
    if b.cloudflare_rule_id:
        try:
            await cloudflare.unblock(db, b.cloudflare_rule_id)
        except Exception as e:                           # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"Cloudflare refuse de débannir : {e}")
    await db.delete(b)
    await db.commit()
    ip_block.forget()
    return {"ok": True}


@router.get("/portal-alerts")
async def portal_alerts(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Codes de connexion signalés « ce n'est pas moi » (les plus récents) ; les montrer = vus (sortent de la cloche)."""
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.portal import PortalUser
    from app.models.portal_security import BlockedIp, PortalLoginCode
    rows = (await db.execute(select(PortalLoginCode, Contact.first_name, Contact.last_name, Company.name)
                             .join(PortalUser, PortalUser.id == PortalLoginCode.portal_user_id)
                             .join(Contact, Contact.id == PortalUser.contact_id)
                             .join(Company, Company.id == PortalUser.company_id)
                             .where(PortalLoginCode.cancelled_at.is_not(None))
                             .order_by(PortalLoginCode.cancelled_at.desc()).limit(100))).all()
    banned = set((await db.execute(select(BlockedIp.ip))).scalars().all())
    now = datetime.now(timezone.utc)
    out = []
    for c, fn, ln, co in rows:
        out.append({"id": str(c.id), "who": f"{fn or ''} {ln or ''}".strip(), "company": co, "ip": c.ip, "geo": c.geo,
                    "channel": c.channel, "requested_at": c.created_at, "cancelled_at": c.cancelled_at,
                    "code_used": bool(c.used_at), "banned": (c.ip or "") in banned})
        if not c.bell_seen_at:
            c.bell_seen_at = now
    await db.commit()
    return out

