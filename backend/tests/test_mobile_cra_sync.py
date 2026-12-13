"""Lecture automatique du taux ARC (TASK-064, D32) : page réelle de l'ARC sauvegardée le 2026-12-10."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.mobile_cra_sync import CraParseError, CraRow, due, parse, wanted

PAGE = (Path(__file__).parent / "fixtures" / "cra_allowances_2026-12-10.html").read_text(encoding="utf-8")


def test_lit_la_vraie_page():
    rows = {r.year: r for r in parse(PAGE)}
    assert rows[2026] == CraRow(2026, Decimal("0.73"), Decimal("0.67"), 5000)
    assert rows[2025] == CraRow(2025, Decimal("0.72"), Decimal("0.66"), 5000)
    assert 2021 not in rows                     # tableau des années antérieures ignoré


def test_garde_annee_precedente_et_en_cours():
    assert [r.year for r in wanted(parse(PAGE), 2026)] == [2026, 2025]
    assert [r.year for r in wanted(parse(PAGE), 2027)] == [2026]   # 2027 pas encore publié : 2026 gardé


def test_page_changee_refusee():
    with pytest.raises(CraParseError):
        parse("<html><body><p>Page déplacée</p></body></html>")
    with pytest.raises(CraParseError):          # tableau sans les bonnes colonnes
        parse("<table><caption>Prescribed per-kilometre rates</caption><tr><th>Année</th><th>Taux</th></tr>"
              "<tr><td>2026</td><td>$0.73</td></tr></table>")


def test_chiffres_invraisemblables_refuses():
    bad = [CraRow(2026, Decimal("7.30"), Decimal("0.67"), 5000)]
    with pytest.raises(CraParseError):
        wanted(bad, 2026)
    with pytest.raises(CraParseError):          # 2e palier plus élevé que le 1er
        wanted([CraRow(2026, Decimal("0.67"), Decimal("0.73"), 5000)], 2026)
    with pytest.raises(CraParseError):          # aucune année utile
        wanted([CraRow(2019, Decimal("0.58"), Decimal("0.52"), 5000)], 2026)


def test_une_fois_par_jour_apres_1h():
    assert not due(None, datetime(2026, 12, 10, 0, 50))
    assert due(None, datetime(2026, 12, 10, 1, 5))
    assert not due({"date": "2026-12-10"}, datetime(2026, 12, 10, 14, 0))
    assert due({"date": "2026-12-09"}, datetime(2026, 12, 10, 9, 0))   # serveur arrêté à 1 h : rattrapé
