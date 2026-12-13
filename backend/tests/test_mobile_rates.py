"""TASK-064 : taux ARC 2 paliers + bonus Simple IP."""
from datetime import date
from decimal import Decimal as D

import pytest

from app.core.mobile_rates import CraRate, NoRateError, bonus_for_date, compute, rate_for_year, recompute_year

R = [CraRate(2025, D("0.45"), D("0.39"), 5000), CraRate(2026, D("0.47"), D("0.41"), 5000)]
B = [(date(2025, 1, 1), D("0.10"))]


def test_prompt_example_bonus_follows_cra():
    c25 = compute(100, 0, date(2025, 6, 1), R, B)
    assert c25.total_tier1 == D("0.55") and c25.amount == D("55.00")
    c26 = compute(100, 0, date(2026, 6, 1), R, B)      # l'ARC passe à 0,47 : 0,57 sans toucher au bonus
    assert c26.total_tier1 == D("0.57") and c26.amount == D("57.00")


def test_tier_split_across_limit():
    c = compute(200, 4900, date(2025, 3, 1), R, B)
    assert (c.km_tier1, c.km_tier2) == (100, 100)
    assert c.amount == D("100") * D("0.55") + D("100") * D("0.49")


def test_all_tier2_after_limit():
    c = compute(50, 6000, date(2025, 3, 1), R, B)
    assert c.km_tier1 == 0 and c.km_tier2 == 50 and c.amount == D("24.50")


def test_missing_year_uses_previous_and_flags():
    rate, to_confirm = rate_for_year(2027, R)
    assert rate.year == 2026 and to_confirm
    assert compute(10, 0, date(2027, 1, 5), R, B).to_confirm


def test_no_rate_at_all():
    with pytest.raises(NoRateError):
        rate_for_year(2020, R)


def test_bonus_by_effective_date():
    bs = [(date(2025, 1, 1), D("0.10")), (date(2026, 1, 1), D("0.12"))]
    assert bonus_for_date(date(2025, 12, 31), bs) == D("0.10")
    assert bonus_for_date(date(2026, 1, 1), bs) == D("0.12")
    assert bonus_for_date(date(2024, 5, 1), bs) == D("0")


def test_recompute_year_cumul_retired_and_frozen():
    items = [
        {"km": 3000, "date": date(2025, 1, 10), "status": "remboursee", "frozen": True},
        {"km": 1000, "date": date(2025, 2, 10), "status": "retiree"},
        {"km": 2500, "date": date(2025, 3, 10), "status": "active"},
    ]
    out = recompute_year(items, R, B)
    assert out[0][1] is None and out[1][1] is None          # remboursée jamais recalculée ; retirée ignorée
    c = out[2][1]
    assert (c.km_tier1, c.km_tier2) == (2000, 500)          # cumul 3000 (la retirée ne compte pas)
