"""Taux du kilométrage (TASK-064, D10) — code pur, testé dans tests/test_mobile_rates.py.

Taux = taux ARC de l'année (palier 1 jusqu'à la limite, 5 000 km par défaut, palier 2 au-delà) + bonus Simple IP
($/km, en vigueur à la date du déplacement, ajouté aux DEUX paliers). Cumul par employé et par année civile.
Année sans taux ARC entré : taux de l'année précédente, dépense marquée « taux à confirmer ».
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

C = Decimal("0.01")


@dataclass(frozen=True)
class CraRate:
    year: int
    tier1: Decimal
    tier2: Decimal
    limit_km: int = 5000


@dataclass(frozen=True)
class KmCalc:
    km_tier1: float
    km_tier2: float
    rate_year: int
    cra_tier1: Decimal
    cra_tier2: Decimal
    bonus: Decimal
    total_tier1: Decimal
    total_tier2: Decimal
    amount: Decimal
    to_confirm: bool


class NoRateError(Exception):
    """Aucun taux ARC pour cette année ni pour une année précédente."""


def rate_for_year(year: int, rates: list[CraRate]) -> tuple[CraRate, bool]:
    """(taux, à confirmer). Taux de l'année si entré, sinon celui de la plus récente année précédente."""
    by_year = {r.year: r for r in rates}
    if year in by_year:
        return by_year[year], False
    older = [r for r in rates if r.year < year]
    if not older:
        raise NoRateError(f"Aucun taux ARC entré pour {year} ni avant")
    return max(older, key=lambda r: r.year), True


def bonus_for_date(d: date, bonuses: list[tuple[date, Decimal]]) -> Decimal:
    """Bonus en vigueur à la date d : le plus récent dont la date d'entrée en vigueur est <= d ; aucun = 0."""
    valid = [b for b in bonuses if b[0] <= d]
    return max(valid, key=lambda b: b[0])[1] if valid else Decimal("0")


def compute(km: float, km_before_in_year: float, d: date, rates: list[CraRate],
            bonuses: list[tuple[date, Decimal]]) -> KmCalc:
    rate, to_confirm = rate_for_year(d.year, rates)
    bonus = bonus_for_date(d, bonuses)
    km = max(0.0, float(km))
    room = max(0.0, rate.limit_km - max(0.0, km_before_in_year))
    k1 = round(min(km, room), 3)
    k2 = round(km - k1, 3)
    t1, t2 = rate.tier1 + bonus, rate.tier2 + bonus
    amount = (Decimal(str(k1)) * t1 + Decimal(str(k2)) * t2).quantize(C, rounding=ROUND_HALF_UP)
    return KmCalc(k1, k2, rate.year, rate.tier1, rate.tier2, bonus, t1, t2, amount, to_confirm)


def recompute_year(items: list[dict], rates: list[CraRate], bonuses: list[tuple[date, Decimal]]) -> list[tuple[dict, KmCalc | None]]:
    """Recalcule une année d'un employé. items = dépenses km dans l'ordre (date, création), chacune
    {km, date, status, frozen}. Retirée -> ne compte pas dans le cumul ; remboursée (frozen) -> compte dans le cumul
    mais n'est jamais recalculée (None)."""
    out, cum = [], 0.0
    for it in items:
        if it["status"] == "retiree":
            out.append((it, None))
            continue
        if it.get("frozen"):
            out.append((it, None))
        else:
            out.append((it, compute(it["km"], cum, it["date"], rates, bonuses)))
        cum += float(it["km"])
    return out
