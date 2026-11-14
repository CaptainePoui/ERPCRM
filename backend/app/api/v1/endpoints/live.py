"""Flux d'evenements de l'ecran (TASK-058) : GET /api/v1/events.

L'ecran garde cette connexion ouverte ; il recoit les noms des tables changees (core/live_events.py) et recharge les
pages concernees. Aucune donnee ne passe ici. Pas de Depends(get_db) : une session de base ne doit pas rester ouverte
pendant toute la duree du flux (le jeton est verifie une fois, avec une session courte).
"""
import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from jose import JWTError

from app.api.v1.endpoints.auth import oauth2_scheme
from app.core import live_events
from app.core.database import AsyncSessionLocal
from app.core.security import decode_token

router = APIRouter()
KEEPALIVE_S = 25


@router.get("")
async def events(request: Request, token: str = Depends(oauth2_scheme)):
    try:
        uid = uuid.UUID(str(decode_token(token).get("sub")))
    except (JWTError, ValueError, TypeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token invalide")
    from app.models.user import User
    async with AsyncSessionLocal() as db:
        user = await db.get(User, uid)
        if not user or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Utilisateur introuvable")

    q = live_events.subscribe()

    async def stream():
        try:
            yield "retry: 3000\n: ok\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    tables = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_S)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps({'tables': tables})}\n\n"
        finally:
            live_events.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
