"""Heure du RDV d'un ticket (TASK-047.12, Philippe 2026-11-01 : « si un ticket a un rdv, il ne doit pas figurer dans les
alertes s'il n'est pas échu »).

Le RDV vit dans Google Agenda (appointments.google_event_id, plusieurs par ticket depuis TASK-015.21) ; tickets.rdv_start
garde l'heure du prochain pour la cloche :
- écrite tout de suite quand le RDV est créé / modifié / relié dans ERPCRM ;
- relue de Google toutes les 10 min (un RDV déplacé directement dans Google, TASK-026.6) : les événements de la veille à
  dans 120 jours ; un RDV à venir qu'on ne retrouve plus (supprimé ou repoussé au-delà) -> heure effacée, le ticket
  revient dans la cloche (jamais caché par erreur).
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

log = logging.getLogger("ticket_rdv")
INTERVAL = 600


def _parse(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)      # journée entière : minuit


async def refresh(db) -> int:
    """Relit les RDV dans Google (TASK-015.21 : chaque RDV du ticket, table appointments) ; retourne le nombre de
    tickets dont l'heure du prochain RDV a change."""
    from app.core import google_calendar
    from app.core.ticket_appointments import refresh_rdv_start
    from app.models.appointment import Appointment
    from app.models.ticket import Ticket
    if not await google_calendar.is_configured(db):
        return 0
    now = datetime.now(timezone.utc)
    events = await google_calendar.list_events(db, now - timedelta(days=1), now + timedelta(days=120))
    if not events:
        return 0                                       # Google injoignable ou vide : on ne touche à rien
    by_id = {e["id"]: e for e in events if e.get("id")}
    rows = (await db.execute(select(Appointment).where(Appointment.google_event_id.is_not(None),
                                                       Appointment.ticket_id.is_not(None)))).scalars().all()
    touched = set()
    for a in rows:
        e = by_id.get(a.google_event_id)
        if e is None:
            if a.status == "confirme" and a.start_at > now:   # RDV a venir qu'on ne retrouve plus : supprime ou repousse loin
                a.status = "annule"
                touched.add(a.ticket_id)
            continue                                   # passé depuis plus d'un jour : l'heure gardée suffit
        if a.status != "confirme":                     # revenu dans Google (remis, ou repousse puis ramene)
            a.status = "confirme"
            touched.add(a.ticket_id)
        start, end = _parse(e.get("start")), _parse(e.get("end"))
        if start and start != a.start_at:
            a.start_at = start
            touched.add(a.ticket_id)
        if start and end and end > start and int((end - start).total_seconds() // 60) != a.duration_minutes:
            a.duration_minutes = int((end - start).total_seconds() // 60)
    await db.flush()
    n = 0
    for tid in touched:
        before = (await db.get(Ticket, tid)).rdv_start
        await refresh_rdv_start(db, tid)
        n += (await db.get(Ticket, tid)).rdv_start != before
    await db.commit()
    return n


async def run_refresher():
    from app.core.database import AsyncSessionLocal
    await asyncio.sleep(45)
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await refresh(db)
        except Exception:
            log.exception("Relecture des RDV des tickets échouée")
        await asyncio.sleep(INTERVAL)
