import base64
import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.models.email_open import EmailOpen
from app.models.user import User

router = APIRouter()

# 1x1 PNG transparent -- pixel invisible integre dans les courriels (suivi
# d'ouverture style Zoho, TASK infrastructure de suivi).
_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

ENTITY_TYPES = ["ticket", "invoice", "devis", "task", "appointment",
                "portal", "statement", "mail"]   # 2026-12-04 : invitation / mot de passe du portail, état de compte, courriels écrits dans ERPCRM


@router.get("/{entity_type}/{entity_id}.png")
async def track_open(entity_type: str, entity_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    """
    Endpoint PUBLIC (aucune authentification) -- le client courriel du
    destinataire charge cette image sans jamais avoir de jeton d'acces. Chaque
    chargement cree une NOUVELLE ligne (historique complet des ouvertures, pas
    juste la derniere). N'echoue jamais visiblement (retourne toujours le pixel,
    meme si entity_type est inconnu) pour ne jamais casser l'affichage du courriel.
    """
    if entity_type in ENTITY_TYPES:
        db.add(EmailOpen(entity_type=entity_type, entity_id=entity_id))
        await db.commit()
    return Response(content=_PIXEL_PNG, media_type="image/png", headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
    })


class EmailOpenOut(BaseModel):
    opened_at: datetime


@router.get("/{entity_type}/{entity_id}/opens", response_model=list[EmailOpenOut])
async def list_opens(entity_type: str, entity_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Historique complet des ouvertures (plus recent en premier), pour affichage."""
    result = await db.execute(
        select(EmailOpen)
        .where(EmailOpen.entity_type == entity_type, EmailOpen.entity_id == entity_id)
        .order_by(EmailOpen.opened_at.desc())
    )
    return [EmailOpenOut(opened_at=o.opened_at) for o in result.scalars().all()]


@router.get("/rdv/{token}.ics")
async def rdv_ics(token: str):
    """Endpoint PUBLIC : bouton « Outlook / autre agenda » du courriel de RDV (Philippe 2026-11-18/19). Le lien est signe
    (core/email.rdv_ics_token) et porte tout le RDV : rien a lire en base, aucun identifiant devinable."""
    from fastapi import HTTPException
    from app.core.email import rdv_ics_from_token
    ics = rdv_ics_from_token(token)
    if not ics:
        raise HTTPException(status_code=404, detail="Lien expiré")
    return Response(content=ics, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="rendez-vous.ics"'})
