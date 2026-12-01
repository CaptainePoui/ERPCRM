"""Appels (TASK-012.2) : cliquer un numéro pour appeler, appels qui sonnent sur MON poste (pop-up), répondre.
Chaque utilisateur ne voit que les appels de son propre poste (users.voip_extension)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import get_current_user
from app.core.database import get_db
from app.models.company import Company
from app.models.contact import Contact
from app.models.ticket import Ticket
from app.models.user import User
from app.models.voip import VoipRinging

router = APIRouter()


@router.get("/me")
async def me(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Ce que l'écran peut offrir à cet utilisateur : appeler (poste + UCM), répondre (mot de passe des téléphones)."""
    from app.core import voip_calls
    out = {"extension": user.voip_extension, "can_dial": False, "can_answer": False}
    if user.voip_extension:
        try:
            s = await voip_calls.server_for(db, user)
            out.update(can_dial=True, can_answer=bool(s.get("phone_password")), server=s.get("name"))
        except ValueError as e:
            out["why"] = str(e)
    return out


class DialIn(BaseModel):
    number: str


@router.post("/dial")
async def dial(body: DialIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core import voip_calls
    import httpx
    try:
        n = await voip_calls.dial(db, user, body.number)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Le UCM ne répond pas")
    return {"ok": True, "number": n, "extension": user.voip_extension}


@router.get("/ringing")
async def ringing(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(VoipRinging).where(VoipRinging.user_id == user.id)
                             .order_by(VoipRinging.started_at))).scalars().all()
    out = []
    for r in rows:
        c = await db.get(Contact, r.contact_id) if r.contact_id else None
        co = await db.get(Company, r.company_id) if r.company_id else None
        # Philippe : « si c'est le contact, on met le ticket du contact ; sinon on s'en va à la page des tickets de
        # l'entreprise » -> ticket ouvert le plus récent du contact, sinon le nombre de tickets ouverts de la compagnie
        t, co_open = None, 0
        if r.contact_id:
            t = (await db.execute(select(Ticket).where(Ticket.contact_id == r.contact_id, Ticket.status.not_in(("ferme", "facture")))
                                  .order_by(Ticket.updated_at.desc()).limit(1))).scalar()
        if not t and r.company_id:
            from sqlalchemy import func
            co_open = (await db.execute(select(func.count()).select_from(Ticket).where(
                Ticket.company_id == r.company_id, Ticket.status.not_in(("ferme", "facture"))))).scalar() or 0
        out.append({"id": str(r.id), "extension": r.extension, "caller_num": r.caller_num, "caller_name": r.caller_name,
                    "started_at": r.started_at.isoformat(),
                    "contact": {"id": str(c.id), "name": f"{c.first_name or ''} {c.last_name or ''}".strip()} if c else None,
                    "company": {"id": str(co.id), "name": co.name} if co else None,
                    "ticket": {"id": str(t.id), "number": t.number, "title": t.title} if t else None,
                    "company_open_tickets": co_open})
    return out


@router.post("/ringing/{ring_id}/answer")
async def answer(ring_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.core import voip_calls
    import httpx
    r = await db.get(VoipRinging, ring_id)
    if not r or r.user_id != user.id:
        raise HTTPException(status_code=404, detail="L'appel ne sonne plus")
    try:
        await voip_calls.answer(db, user, r)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Le UCM ne répond pas")
    return {"ok": True}
