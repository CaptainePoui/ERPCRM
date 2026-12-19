"""TASK-006.80 : arrondi du temps d'un client sans facture récurrente (bloc + tolérance à la minute)."""
from app.api.v1.endpoints.tickets import _round_block_tolerance as r


def test_bloc_30_tolerance_5():
    assert [r(m, 30, 5) for m in (0, 1, 4, 30)] == [0, 30, 30, 30]
    assert [r(m, 30, 5) for m in (31, 35, 36, 60)] == [31, 35, 60, 60]
    assert [r(m, 30, 5) for m in (61, 64, 65, 66, 90, 95, 96)] == [61, 64, 65, 90, 90, 95, 120]


def test_sans_tolerance():
    assert [r(m, 30, 0) for m in (30, 31, 60, 61)] == [30, 60, 60, 90]
