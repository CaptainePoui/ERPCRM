"""Adresse IP du visiteur et IP bannies -- TASK-017.2 (2026-12-04).

Le trafic public passe par Cloudflare : le serveur ne voit que des adresses de Cloudflare ; la vraie adresse du visiteur
est dans l'en-tete cf-connecting-ip. Une IP bannie est refusee par ERPCRM (pages publiques et portail) et, si Cloudflare
est configure (Administration -> Integrations), bloquee aussi chez Cloudflare (core/cloudflare.py).
"""
import time

from fastapi import HTTPException, Request
from sqlalchemy import select

_cache = {"at": 0.0, "ips": set()}
_TTL = 30


def client_ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or request.headers.get("x-real-ip")
            or (request.client.host if request.client else "") or "").strip()[:64]


def forget() -> None:
    _cache["at"] = 0.0


async def blocked(db, ip: str) -> bool:
    if not ip:
        return False
    if time.monotonic() - _cache["at"] > _TTL:
        from app.models.portal_security import BlockedIp
        _cache["ips"] = set((await db.execute(select(BlockedIp.ip))).scalars().all())
        _cache["at"] = time.monotonic()
    return ip in _cache["ips"]


async def refuse_if_blocked(db, request: Request) -> str:
    """Refuse (403) une IP bannie ; retourne l'IP du visiteur."""
    ip = client_ip(request)
    if await blocked(db, ip):
        raise HTTPException(status_code=403, detail="Accès refusé")
    return ip
