"""Véhicules de compagnie (TASK-064, D34 ; Philippe 2026-12-10 : « mettre à l'employé s'il a un véhicule de
compagnie… calculer son kilométrage et voir s'il utilise son véhicule de compagnie de façon abusée… un portail un peu
différent… avec essence comme dépenses »).

- Un véhicule est confié à au plus un employé. Ses déplacements deviennent des lignes du REGISTRE du véhicule (km
  d'affaires) : aucune dépense de km, aucun remboursement. Il peut choisir « mon auto personnelle » à l'arrêt.
- Odomètre : l'employé l'entre au début de chaque mois. Km du mois = relevé du mois suivant - relevé du mois ; km
  personnels = km du mois - km d'affaires du registre. Beaucoup de km personnels = le signal d'abus ; c'est aussi la
  donnée de l'avantage imposable (usage personnel, ARC).
- Essence : catégorie de reçu réservée aux employés qui ont un véhicule ; le reçu est relié au véhicule.
- Limite assumée : l'app ne voit que les déplacements démarrés ; un usage personnel sans l'app ne se voit que par
  l'odomètre (pour un suivi continu il faut une boîte GPS dans le véhicule).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select


async def vehicle_of(db, user_id):
    from app.models.mobile import CompanyVehicle
    return (await db.execute(select(CompanyVehicle).where(CompanyVehicle.assigned_user_id == user_id,
                                                          CompanyVehicle.is_active.is_(True)))).scalar_one_or_none()


def trip_km(t) -> float:
    return float(t.km_corrected if t.km_corrected is not None else (t.gps_km or 0))


def _month_bounds(y: int, m: int):
    from app.core import clock
    tz = clock.business_tz()
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1)
    return start, end, datetime.combine(start, time(0), tz), datetime.combine(end, time(0), tz)


async def odometer_due(db, vehicle) -> bool:
    """Aucun relevé ce mois-ci (on le demande au début de chaque mois)."""
    from app.core import clock
    from app.models.mobile import VehicleOdometer
    t = clock.today()
    start, end, _a, _b = _month_bounds(t.year, t.month)
    n = (await db.execute(select(func.count()).select_from(VehicleOdometer).where(
        VehicleOdometer.vehicle_id == vehicle.id, VehicleOdometer.reading_date >= start, VehicleOdometer.reading_date < end))).scalar()
    return not n


async def month_summary(db, vehicle_id, y: int, m: int) -> dict:
    """Un mois du véhicule : km d'affaires (registre), essence, relevés, km totaux et personnels si les deux relevés existent."""
    from app.models.mobile import EmployeeExpense, MobileTrip, VehicleOdometer
    start, end, dt0, dt1 = _month_bounds(y, m)
    trips = (await db.execute(select(MobileTrip).where(MobileTrip.vehicle_id == vehicle_id, MobileTrip.status == "termine",
                                                       MobileTrip.started_at >= dt0, MobileTrip.started_at < dt1))).scalars().all()
    business = round(sum(trip_km(t) for t in trips), 1)
    gas = (await db.execute(select(func.coalesce(func.sum(EmployeeExpense.amount), 0)).where(
        EmployeeExpense.vehicle_id == vehicle_id, EmployeeExpense.status != "retiree",
        EmployeeExpense.expense_date >= start, EmployeeExpense.expense_date < end))).scalar()

    async def first_reading(a: date, b: date):
        return (await db.execute(select(VehicleOdometer).where(VehicleOdometer.vehicle_id == vehicle_id, VehicleOdometer.reading_date >= a,
                                                               VehicleOdometer.reading_date < b).order_by(VehicleOdometer.reading_date).limit(1))).scalar()
    r0 = await first_reading(start, end)
    nxt_end = date(end.year + (end.month == 12), end.month % 12 + 1, 1)
    r1 = await first_reading(end, nxt_end)
    total = (r1.km - r0.km) if r0 and r1 else None
    return {"year": y, "month": m, "business_km": business, "trips": len(trips), "gas": float(gas or 0),
            "odometer_start": r0.km if r0 else None, "odometer_next": r1.km if r1 else None,
            "total_km": total, "personal_km": round(total - business, 1) if total is not None else None}


async def open_trip(db, vehicle_id):
    from app.models.mobile import MobileTrip
    return (await db.execute(select(MobileTrip).where(MobileTrip.vehicle_id == vehicle_id, MobileTrip.status == "en_cours")
                             .order_by(MobileTrip.started_at.desc()).limit(1))).scalar()
