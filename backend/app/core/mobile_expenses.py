"""Dépenses des employés (TASK-064, D6-D7) : création de la dépense de kilométrage, recalcul de l'année, journal,
remboursement par lot (seul moment où les livres de Simple IP — table `expenses` — reçoivent une écriture)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mobile_rates
from app.core.mobile_km import Point, compute_trip, total_km
from app.models.mobile import (EmployeeExpense, EmployeeExpenseCategory, EmployeeExpenseLog, KmBonus, KmRateCra,
                               MobileTrip, MobileTripPoint)

KM_ACCOUNTING_CATEGORY = "Dépenses de carburant/kilométrage"
MOTIVES = {"ticket_client": "Ticket / client", "livraison": "Livraison", "materiel": "Achat / ramassage de matériel", "autre": "Autre"}   # livraison : Philippe 2026-12-11


def _now():
    return datetime.now(timezone.utc)


def log(db: AsyncSession, actor_id, action: str, expense_id=None, trip_id=None, **details):
    def conv(v):
        if isinstance(v, (Decimal,)):
            return float(v)
        if isinstance(v, (date, datetime)):
            return v.isoformat()
        if isinstance(v, uuid.UUID):
            return str(v)
        return v
    db.add(EmployeeExpenseLog(expense_id=expense_id, trip_id=trip_id, user_id=actor_id, action=action,
                              details={k: conv(v) for k, v in details.items()}))


async def load_rates(db) -> tuple[list[mobile_rates.CraRate], list[tuple[date, Decimal]]]:
    rates = [mobile_rates.CraRate(r.year, Decimal(r.rate_tier1), Decimal(r.rate_tier2), r.tier1_limit_km)
             for r in (await db.execute(select(KmRateCra))).scalars().all()]
    bonuses = [(b.effective_date, Decimal(b.bonus_per_km)) for b in (await db.execute(select(KmBonus))).scalars().all()]
    return rates, bonuses


def effective_km(e: EmployeeExpense) -> float:
    return float(e.km_corrected if e.km_corrected is not None else (e.km_gps or 0))


async def recompute_user_year(db: AsyncSession, user_id, year: int, actor_id=None, reason: str = "recalcul") -> int:
    """Recalcule toutes les dépenses km non remboursées d'un employé pour une année civile (cumul des paliers).
    Retourne le nombre de dépenses dont le montant a changé. Ne fait pas le commit."""
    rows = (await db.execute(select(EmployeeExpense).where(
        EmployeeExpense.user_id == user_id, EmployeeExpense.kind == "km",
        EmployeeExpense.expense_date >= date(year, 1, 1), EmployeeExpense.expense_date <= date(year, 12, 31))
        .order_by(EmployeeExpense.expense_date, EmployeeExpense.created_at))).scalars().all()
    rates, bonuses = await load_rates(db)
    items = [{"km": effective_km(e), "date": e.expense_date, "status": e.status, "frozen": e.status == "remboursee", "e": e} for e in rows]
    changed = 0
    for it, calc in mobile_rates.recompute_year(items, rates, bonuses):
        if calc is None:
            continue
        e = it["e"]
        before = Decimal(e.amount or 0)
        e.km_tier1, e.km_tier2, e.rate_year = calc.km_tier1, calc.km_tier2, calc.rate_year
        e.rate_cra_tier1, e.rate_cra_tier2, e.rate_bonus = calc.cra_tier1, calc.cra_tier2, calc.bonus
        e.rate_total_tier1, e.rate_total_tier2 = calc.total_tier1, calc.total_tier2
        e.rate_to_confirm = calc.to_confirm
        if e.status == "active":
            e.amount = calc.amount
        if before != Decimal(e.amount or 0):
            changed += 1
            log(db, actor_id, reason, expense_id=e.id, avant=before, apres=e.amount)
    return changed


async def recompute_years(db, years: set, actor_id) -> int:
    """Recalcule les dépenses km NON remboursées de ces années, pour chaque employé (D : jamais une remboursée)."""
    n = 0
    for year in years:
        users = (await db.execute(select(EmployeeExpense.user_id).where(
            EmployeeExpense.kind == "km", EmployeeExpense.expense_date >= date(year, 1, 1),
            EmployeeExpense.expense_date <= date(year, 12, 31)).distinct())).scalars().all()
        for uid in users:
            n += await recompute_user_year(db, uid, year, actor_id, reason="recalcul_taux")
    return n


async def trip_km(db: AsyncSession, trip: MobileTrip) -> dict:
    """Km GPS + trous estimés par l'itinéraire routier. {km, km_estimes, trous:[{debut, fin, km}], points}"""
    from app.core.routing import road_distance_m
    pts = (await db.execute(select(MobileTripPoint).where(MobileTripPoint.trip_id == trip.id)
                            .order_by(MobileTripPoint.recorded_at))).scalars().all()
    res = compute_trip([Point(p.recorded_at, p.lat, p.lon, p.accuracy, p.speed) for p in pts])
    routed = [await road_distance_m((g.start.lat, g.start.lon), (g.end.lat, g.end.lon)) for g in res.gaps]
    km, est = total_km(res, routed)
    gaps = [{"debut": g.start.t.isoformat(), "fin": g.end.t.isoformat(),
             "de": [g.start.lat, g.start.lon], "a": [g.end.lat, g.end.lon],
             "km": round((r if r is not None else g.straight_m * 1.3) / 1000, 2), "routier": r is not None}
            for g, r in zip(res.gaps, routed)]
    return {"km": km, "km_estimes": est, "trous": gaps, "points": len(pts), "points_gardes": len(res.kept), "rejets": res.rejected}


async def preview_amount(db: AsyncSession, user_id, d: date, km: float, exclude_id=None) -> dict:
    """Montant qu'aurait une dépense de km ce jour-là (cumul de l'année avant cette date)."""
    rows = (await db.execute(select(EmployeeExpense).where(
        EmployeeExpense.user_id == user_id, EmployeeExpense.kind == "km", EmployeeExpense.status != "retiree",
        EmployeeExpense.expense_date >= date(d.year, 1, 1), EmployeeExpense.expense_date <= d))).scalars().all()
    before = sum(effective_km(e) for e in rows if e.id != exclude_id)
    rates, bonuses = await load_rates(db)
    c = mobile_rates.compute(km, before, d, rates, bonuses)
    return {"km": km, "montant": float(c.amount), "taux_palier1": float(c.total_tier1), "taux_palier2": float(c.total_tier2),
            "km_palier1": c.km_tier1, "km_palier2": c.km_tier2, "taux_a_confirmer": c.to_confirm, "annee_taux": c.rate_year,
            "cumul_annee_avant": round(before, 2)}


async def create_km_expense(db: AsyncSession, trip: MobileTrip, km_gps: float, km_corrected: float | None, actor_id) -> EmployeeExpense:
    from app.core import clock
    d = (trip.started_at or _now()).astimezone(clock.business_tz()).date()
    e = EmployeeExpense(user_id=trip.user_id, kind="km", status="active", expense_date=d, company_id=trip.company_id,
                        ticket_id=trip.ticket_id, note=trip.note, trip_id=trip.id, km_gps=km_gps, km_corrected=km_corrected,
                        reimbursable=True, amount=Decimal("0"))
    db.add(e)
    await db.flush()
    log(db, actor_id, "creation", expense_id=e.id, trip_id=trip.id, km_gps=km_gps, km_corrige=km_corrected)
    await recompute_user_year(db, trip.user_id, d.year, actor_id, reason="calcul")
    return e


async def reimburse(db: AsyncSession, user_id, start: date, end: date, actor_id) -> dict:
    """Marque remboursées les dépenses actives d'un employé sur la période et écrit chacune (payée par l'employé)
    dans les livres (`expenses`), comme les remboursements d'employé existants. Ne fait pas le commit."""
    from app.models.purchases import Expense, ExpenseCategory, ExpenseLine, Vendor
    from app.models.user import User
    rows = (await db.execute(select(EmployeeExpense).where(
        EmployeeExpense.user_id == user_id, EmployeeExpense.status == "active",
        EmployeeExpense.expense_date >= start, EmployeeExpense.expense_date <= end)
        .order_by(EmployeeExpense.expense_date))).scalars().all()
    unconfirmed = [e for e in rows if e.kind == "recu" and not e.confirmed]
    rows = [e for e in rows if not (e.kind == "recu" and not e.confirmed)]
    to_confirm = [e for e in rows if e.kind == "km" and e.rate_to_confirm]
    if to_confirm:
        raise ValueError(f"{len(to_confirm)} déplacement(s) au « taux à confirmer » : entrez d'abord le taux ARC de l'année")
    emp = await db.get(User, user_id)
    cats = {c.id: c.accounting_category_id for c in (await db.execute(select(EmployeeExpenseCategory))).scalars().all()}
    km_cat = (await db.execute(select(ExpenseCategory.id).where(ExpenseCategory.name == KM_ACCOUNTING_CATEGORY))).scalar_one_or_none()
    vendors = {v.name.lower(): v.id for v in (await db.execute(select(Vendor))).scalars().all()}
    now, total, n_books = _now(), Decimal("0"), 0
    for e in rows:
        e.status, e.reimbursed_at, e.reimbursed_by = "remboursee", now, actor_id
        log(db, actor_id, "rembourse", expense_id=e.id, montant=e.amount)
        if not e.reimbursable:
            continue          # carte de l'entreprise : le relevé de carte l'apporte déjà dans les livres (D7)
        total += Decimal(e.amount or 0)
        amt = Decimal(e.amount or 0)
        if e.kind == "km":
            desc = f"Kilométrage {emp.full_name if emp else ''} {e.expense_date} — {effective_km(e):.1f} km".strip()
            x = Expense(expense_date=e.expense_date, category_id=km_cat, description=desc, tax_mode="exclusive",
                        tax_code="aucune", amount=amt, subtotal=amt, tps_amount=Decimal("0"), tvq_amount=Decimal("0"), total=amt,
                        paid_through="Remboursement d'employé", notes="Créée par l'app mobile (remboursement d'employé)",
                        source="mobile", lines=[])
            x.lines.append(ExpenseLine(line_class="service_non_taxable", description=desc, amount=amt, tax_code="aucune",
                                       category_id=km_cat, sort_order=0))
        else:
            tps, tvq = Decimal(e.tps or 0), Decimal(e.tvq or 0)
            sub = Decimal(e.subtotal) if e.subtotal is not None else amt - tps - tvq
            cat = cats.get(e.category_id)
            is_meal = bool(e.category and e.category.name.lower().startswith("repas"))
            cls = "repas_representation" if is_meal else ("materiel_taxable" if (tps or tvq) else "materiel_non_taxable")
            desc = f"Reçu {e.vendor or ''} {e.expense_date} ({emp.full_name if emp else ''})".replace("  ", " ")
            x = Expense(expense_date=e.expense_date, vendor_id=vendors.get((e.vendor or "").lower()), category_id=cat,
                        description=desc, tax_mode="exclusive", tax_code="tps_tvq" if (tps or tvq) else "aucune",
                        amount=sub, subtotal=sub, tps_amount=tps, tvq_amount=tvq, total=amt,
                        paid_through="Remboursement d'employé", notes=(e.note or "") + " — app mobile, reçu de l'employé",
                        source="mobile", lines=[])
            x.lines.append(ExpenseLine(line_class=cls, description=e.vendor, amount=sub,
                                       tax_code="tps_tvq" if (tps or tvq) else "aucune", category_id=cat, sort_order=0))
        db.add(x)
        await db.flush()
        e.accounting_expense_id = x.id
        n_books += 1
    return {"rembourses": len(rows), "montant": float(total), "ecritures": n_books,
            "recus_non_verifies_ignores": len(unconfirmed)}
