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
    """Appels qui sonnent sur mon poste. TASK-012.5 : un poste à plusieurs appareils (bureau + app du cellulaire,
    « Concurrent Registrations ») donne un canal par appareil pour le même appel -> une seule fenêtre par appelant.
    Philippe : « si c'est le contact, on met le ticket du contact ; sinon on s'en va à la page des tickets de
    l'entreprise » ; TASK-012.5 : + factures en souffrance (core/caller_card.py)."""
    from app.core.caller_card import card
    rows = (await db.execute(select(VoipRinging).where(VoipRinging.user_id == user.id)
                             .order_by(VoipRinging.started_at))).scalars().all()
    out, seen = [], set()
    for r in rows:
        key = (r.extension, r.caller_num) if r.caller_num else (r.extension, r.channel)
        if key in seen:
            continue
        seen.add(key)
        out.append({"id": str(r.id), "extension": r.extension, "caller_num": r.caller_num, "caller_name": r.caller_name,
                    "started_at": r.started_at.isoformat(), **await card(db, r.contact_id, r.company_id)})
    return out


@router.get("/recent")
async def recent(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Derniers appels reçus sur mon poste (TASK-012.5), avec le contact reconnu maintenant."""
    from app.core.caller_card import recent_calls
    return await recent_calls(db, user.id)


@router.get("/last-unknown")
async def last_unknown(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Bouton « ajouter le dernier appel en contact » : seulement 10 min après un appel d'un numéro inconnu."""
    from app.core.caller_card import last_unknown as last
    return {"call": await last(db, user.id)}


@router.get("/contact-search")
async def contact_search(q: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Recherche de contact tolérante aux fautes et aux accents (« Joanne » trouve Johanne), TASK-012.5."""
    from app.core.caller_card import search_contacts
    return await search_contacts(db, q)


class AddNumberIn(BaseModel):
    contact_id: uuid.UUID
    number: str
    field: str = "mobile"
    replace: bool = False


class NewContactIn(BaseModel):
    first_name: str
    last_name: str = ""
    number: str
    kind: str = "mobile"
    other: str | None = None
    company_id: uuid.UUID | None = None
    allow_duplicate: bool = False


@router.post("/create-contact")
async def create_contact_from_call(body: NewContactIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Nouveau contact depuis un appel : cellulaire ou numéro de l'entreprise, + l'autre numéro (TASK-012.5)."""
    from app.core.caller_card import NumberError, create_from_call
    try:
        return await create_from_call(db, user, body.first_name, body.last_name, body.number, body.kind, body.other,
                                      body.company_id, body.allow_duplicate)
    except NumberError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/add-number")
async def add_number(body: AddNumberIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """« Ajouter ce numéro à un contact » (TASK-012.5) : le prochain appel de ce numéro sera reconnu."""
    from app.core.caller_card import NumberError, add_number as add
    try:
        r = await add(db, body.contact_id, body.number, body.field, user.id, body.replace)
    except NumberError as e:
        raise HTTPException(status_code=409 if "contient déjà" in str(e) else 422, detail=str(e))
    await db.commit()
    return r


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
