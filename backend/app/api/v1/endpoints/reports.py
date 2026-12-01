"""Rapports (TASK-006.44, Philippe 2026-12-01 : « un rapport sur leur consommation de minutes gratuites à partir de la
portion Rapport à ajouter entre Agenda et Serveur »). Lecture seule ; section de privilèges « rapports »."""
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock, support_minutes
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.models.company import Company
from app.models.invoice import Invoice
from app.models.support_minutes import TicketSupportMinutes
from app.models.ticket import Ticket
from app.models.user import User

router = APIRouter()


def _ticket_no(t: Ticket) -> str:
    if t.number:
        return f"#{t.number}" if t.number[0].isdigit() else t.number
    return f"#{str(t.id)[:8].upper()}"


@router.get("/support-minutes")
async def support_minutes_report(on: date | None = Query(None), db: AsyncSession = Depends(get_db),
                                 _: User = Depends(get_current_user)):
    """Une ligne par compteur du mois (compagnie seule, ou maison mère et succursales qui partagent — TASK-006.46)."""
    on = on or clock.today()
    alls = await support_minutes.allowances(db, on)
    rows, seen = [], set()
    for a in alls.values():
        if id(a) in seen:
            continue
        seen.add(id(a))
        n = (await db.execute(select(TicketSupportMinutes.ticket_id).where(
            TicketSupportMinutes.company_id.in_(a.members), TicketSupportMinutes.cycle_start == a.cycle_start))).scalars().all()
        rows.append({"company_id": a.company_id, "company_name": a.names.get(a.company_id, "?"), "tickets": len(set(n)), **a.out()})
    rows.sort(key=lambda r: (-r["used_minutes"], r["company_name"].lower()))
    return {"on": on, "per_service": await support_minutes.per_service(db), "rows": rows}


@router.get("/support-minutes/{company_id}")
async def support_minutes_company(company_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                                  _: User = Depends(get_current_user)):
    """Le mois en cours de la compagnie et tous ses mois passés, avec les tickets qui ont pris des minutes."""
    company = await db.get(Company, company_id)
    a = await support_minutes.allowance(db, company_id, clock.today())
    members = a.members if a else [company_id]          # TASK-006.46 : tout le groupe qui partage
    names = dict((await db.execute(select(Company.id, Company.name).where(Company.id.in_(members)))).all())
    q = (select(TicketSupportMinutes, Ticket, Invoice.number)
         .join(Ticket, Ticket.id == TicketSupportMinutes.ticket_id)
         .outerjoin(Invoice, Invoice.id == TicketSupportMinutes.invoice_id)
         .where(TicketSupportMinutes.company_id.in_(members))
         .order_by(TicketSupportMinutes.cycle_start.desc(), TicketSupportMinutes.created_at))
    cycles: dict[date, dict] = {}
    for r, t, inv_no in (await db.execute(q)).all():
        c = cycles.setdefault(r.cycle_start, {"cycle_start": r.cycle_start, "cycle_end": r.cycle_end,
                                              "allowance_minutes": r.allowance_minutes, "used_seconds": 0, "tickets": []})
        c["allowance_minutes"] = r.allowance_minutes        # la plus récente du mois
        c["used_seconds"] += r.seconds
        c["tickets"].append({"ticket_id": t.id, "number": _ticket_no(t), "title": t.title,
                             "company_id": r.company_id, "company_name": names.get(r.company_id, "?"), "minutes": round(r.seconds / 60),
                             "invoice_id": r.invoice_id, "invoice_number": inv_no, "at": r.created_at})
    if a and a.cycle_start not in cycles:
        cycles[a.cycle_start] = {"cycle_start": a.cycle_start, "cycle_end": a.cycle_end, "allowance_minutes": a.minutes,
                                 "used_seconds": 0, "tickets": []}
    out = []
    for c in sorted(cycles.values(), key=lambda c: c["cycle_start"], reverse=True):
        used = c.pop("used_seconds")
        out.append({**c, "last_day": c["cycle_end"] - timedelta(days=1), "used_minutes": round(used / 60), "remaining_minutes": max(0, c["allowance_minutes"] * 60 - used) // 60})
    return {"company_id": company_id, "company_name": company.name if company else "?",
            "current": a.out() if a else None, "cycles": out}
