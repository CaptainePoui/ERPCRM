"""Réponse du client à un devis depuis le lien du courriel, sans connexion -- TASK-005.40 (2026-12-04).

GET = ce que la page de confirmation montre ; POST accept / refuse = la réponse (jamais par un simple GET : un antivirus
de courriel qui ouvre les liens n'accepte rien tout seul)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import devis_flow, ip_block
from app.core.database import get_db

router = APIRouter()


async def _devis(token: str, db: AsyncSession):
    got = devis_flow.read_token(token)
    if not got:
        raise HTTPException(status_code=404, detail="Lien invalide")
    d = await devis_flow.load(db, got[0])
    if not d:
        raise HTTPException(status_code=404, detail="Devis introuvable")
    return d, got[1]


@router.get("/{token}")
async def view(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    await ip_block.refuse_if_blocked(db, request)
    from app.core.doc_pdf import devis_html
    d, email = await _devis(token, db)
    return {"number": d.number, "company": d.company.name if d.company else "", "total": float(d.total),
            "valid_until": d.valid_until.isoformat(), "email": email, "status": d.status,
            "closed": devis_flow.answerable(d), "html": await devis_html(d.id, db)}


@router.post("/{token}/accept")
async def accept(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    ip = await ip_block.refuse_if_blocked(db, request)
    d, email = await _devis(token, db)
    try:
        return await devis_flow.accept(db, d, email, ip)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


class RefuseIn(BaseModel):
    reason: str | None = None


@router.post("/{token}/refuse")
async def refuse(token: str, body: RefuseIn, request: Request, db: AsyncSession = Depends(get_db)):
    ip = await ip_block.refuse_if_blocked(db, request)
    d, email = await _devis(token, db)
    try:
        await devis_flow.refuse(db, d, email, ip, body.reason)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"ok": True}
