"""Taux ARC du kilométrage lus automatiquement sur la page officielle de l'ARC (TASK-064, D32).

Chaque nuit vers 1 h (heure de l'entreprise), le tableau « Prescribed per-kilometre rates » est lu :
- année absente de `km_rates_cra` -> ajoutée ; taux différents -> ajustés ; identiques -> rien n'est écrit ;
- après un ajout ou un ajustement, les dépenses km NON remboursées de l'année (et des suivantes, qui utilisent ce taux
  tant que le leur manque) sont recalculées ; une dépense remboursée ne bouge jamais ;
- seuls l'année en cours et la précédente (et la suivante si l'ARC l'a déjà publiée) sont prises ;
- une page illisible ou un chiffre invraisemblable -> rien n'est écrit, l'état « échec » fait afficher une alerte à
  l'administrateur dans l'app (entrer le taux à la main dans Paramètres).
L'état de la dernière vérification est gardé dans app_settings (`mobile_cra_sync`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from html.parser import HTMLParser

import httpx

from app.core.config import settings
from app.core.database import AsyncSessionLocal

log = logging.getLogger(__name__)

STATE_KEY = "mobile_cra_sync"
RUN_HOUR = 1                       # 1 h du matin, heure de l'entreprise (America/Toronto par défaut)
MIN_RATE, MAX_RATE = Decimal("0.30"), Decimal("2.00")


class CraParseError(Exception):
    pass


@dataclass(frozen=True)
class CraRow:
    year: int
    tier1: Decimal
    tier2: Decimal
    limit_km: int


class _Tables(HTMLParser):
    """Tableaux de la page : [(légende, [[cellules]])], texte des cellules nettoyé."""

    def __init__(self):
        super().__init__()
        self.tables: list[tuple[str, list[list[str]]]] = []
        self._depth = 0
        self._caption = None
        self._rows = None
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._caption, self._rows = "", []
        elif self._depth == 1:
            if tag == "caption":
                self._cell = []
            elif tag == "tr":
                self._row = []
            elif tag in ("td", "th"):
                self._cell = []

    def handle_endtag(self, tag):
        if tag == "table" and self._depth:
            if self._depth == 1:
                self.tables.append((self._caption or "", self._rows or []))
            self._depth -= 1
        elif self._depth == 1:
            if tag == "caption" and self._cell is not None:
                self._caption = " ".join("".join(self._cell).split())
                self._cell = None
            elif tag in ("td", "th") and self._cell is not None and self._row is not None:
                self._row.append(" ".join("".join(self._cell).split()))
                self._cell = None
            elif tag == "tr" and self._row is not None:
                self._rows.append(self._row)
                self._row = None

    def handle_data(self, data):
        if self._depth == 1 and self._cell is not None:
            self._cell.append(data)


def _money(s: str) -> Decimal:
    m = re.fullmatch(r"\$?\s*(\d+)[.,](\d{2})\s*\$?", s.strip())
    if not m:
        raise CraParseError(f"Montant illisible : {s!r}")
    return Decimal(f"{m.group(1)}.{m.group(2)}")


def parse(html: str) -> list[CraRow]:
    """Lignes du tableau des taux prescrits (provinces). Lève CraParseError si la page a changé de forme."""
    p = _Tables()
    p.feed(html)
    table = next((rows for cap, rows in p.tables if "per-kilometre rates" in cap.lower() and "prior" not in cap.lower()), None)
    if not table or len(table) < 2:
        raise CraParseError("Tableau « Prescribed per-kilometre rates » introuvable")
    head = [h.lower() for h in table[0]]
    try:
        i_year = next(i for i, h in enumerate(head) if h.startswith("year"))
        i_t1 = next(i for i, h in enumerate(head) if h.startswith("first") and "province" in h)
        i_t2 = next(i for i, h in enumerate(head) if h.startswith("additional") and "province" in h)
    except StopIteration:
        raise CraParseError(f"Colonnes inattendues : {table[0]}") from None
    lim = re.search(r"first\s+([\d,\s]+)\s*kilom", head[i_t1])
    limit_km = int(re.sub(r"\D", "", lim.group(1))) if lim else 0
    if not 1000 <= limit_km <= 50000:
        raise CraParseError(f"Limite du 1er palier illisible : {table[0][i_t1]!r}")
    out = []
    for r in table[1:]:
        if len(r) <= max(i_year, i_t1, i_t2) or not re.fullmatch(r"\d{4}", r[i_year]):
            continue
        out.append(CraRow(int(r[i_year]), _money(r[i_t1]), _money(r[i_t2]), limit_km))
    if not out:
        raise CraParseError("Aucune année lue dans le tableau")
    return out


def check_row(r: CraRow) -> None:
    """Refuse un chiffre invraisemblable (garde-fou avant toute écriture)."""
    if not (MIN_RATE <= r.tier1 <= MAX_RATE and MIN_RATE <= r.tier2 <= MAX_RATE):
        raise CraParseError(f"Taux {r.year} hors limites : {r.tier1} / {r.tier2}")
    if r.tier2 > r.tier1:
        raise CraParseError(f"Taux {r.year} : le 2e palier ({r.tier2}) dépasse le 1er ({r.tier1})")


def wanted(rows: list[CraRow], this_year: int) -> list[CraRow]:
    """Années gardées : la précédente, l'en cours et la suivante (publiée en décembre ou janvier)."""
    keep = [r for r in rows if this_year - 1 <= r.year <= this_year + 1]
    if not any(r.year in (this_year, this_year - 1) for r in keep):
        raise CraParseError(f"Ni {this_year} ni {this_year - 1} dans le tableau de l'ARC")
    for r in keep:
        check_row(r)
    return keep


async def fetch_html() -> str:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 (ERPCRM; lecture du taux de l'ARC)"}) as c:
        r = await c.get(settings.CRA_KM_RATES_URL)
        r.raise_for_status()
        return r.text


async def apply(db, rows: list[CraRow]) -> list[dict]:
    """Écrit seulement ce qui diffère ; recalcule les dépenses touchées. Retourne les changements faits."""
    from app.core import clock
    from app.core import mobile_expenses as svc
    from app.models.mobile import KmRateCra
    changes = []
    for r in rows:
        cur = await db.get(KmRateCra, r.year)
        if cur and (Decimal(cur.rate_tier1), Decimal(cur.rate_tier2), cur.tier1_limit_km) == (r.tier1, r.tier2, r.limit_km):
            continue
        if cur:
            before = {"palier1": cur.rate_tier1, "palier2": cur.rate_tier2, "limite": cur.tier1_limit_km}
            cur.rate_tier1, cur.rate_tier2, cur.tier1_limit_km = r.tier1, r.tier2, r.limit_km
        else:
            before = None
            db.add(KmRateCra(year=r.year, rate_tier1=r.tier1, rate_tier2=r.tier2, tier1_limit_km=r.limit_km))
        svc.log(db, None, "taux_arc_auto", annee=r.year, palier1=r.tier1, palier2=r.tier2, limite=r.limit_km,
                avant=({k: float(v) if isinstance(v, Decimal) else v for k, v in before.items()} if before else None),
                source=settings.CRA_KM_RATES_URL)
        await db.flush()
        n = await svc.recompute_years(db, set(range(r.year, max(r.year, clock.today().year) + 1)), None)
        changes.append({"annee": r.year, "palier1": float(r.tier1), "palier2": float(r.tier2), "limite": r.limit_km,
                        "avant": before and {k: float(v) for k, v in before.items()}, "recalculees": n})
    return changes


async def _save_state(db, state: dict):
    from app.models.app_settings import AppSetting
    s = await db.get(AppSetting, STATE_KEY)
    if s:
        s.value = json.dumps(state, ensure_ascii=False)
    else:
        db.add(AppSetting(key=STATE_KEY, value=json.dumps(state, ensure_ascii=False),
                          description="App mobile : dernière lecture automatique du taux ARC (TASK-064)"))


async def get_state(db) -> dict | None:
    from app.models.app_settings import AppSetting
    s = await db.get(AppSetting, STATE_KEY)
    try:
        return json.loads(s.value) if s else None
    except ValueError:
        return None


async def run_once() -> dict:
    """Une vérification complète (lecture, contrôles, écriture de ce qui change, état). Ne lève pas."""
    from app.core import clock
    started = datetime.now(timezone.utc).isoformat()
    try:
        rows = wanted(parse(await fetch_html()), clock.today().year)
    except Exception as ex:   # noqa: BLE001 -- page injoignable ou changée : on n'écrit rien, l'admin est averti
        log.warning("Taux ARC automatique : %s", ex)
        state = {"date": clock.today().isoformat(), "at": started, "ok": False, "error": str(ex)[:300]}
        async with AsyncSessionLocal() as db:
            prev = await get_state(db) or {}
            state["last_ok"] = prev.get("last_ok")
            await _save_state(db, state)
            await db.commit()
        return state
    async with AsyncSessionLocal() as db:
        changes = await apply(db, rows)
        state = {"date": clock.today().isoformat(), "at": started, "ok": True, "last_ok": clock.today().isoformat(),
                 "years": [r.year for r in rows], "changes": changes}
        await _save_state(db, state)
        await db.commit()
    if changes:
        log.info("Taux ARC automatique : %s", changes)
    return state


def due(state: dict | None, now_local: datetime) -> bool:
    """À faire : après 1 h, une fois par jour (rattrape le jour même si le serveur était arrêté à 1 h)."""
    return now_local.hour >= RUN_HOUR and (not state or state.get("date") != now_local.date().isoformat())


async def run_cra_rate_poller():
    """Tâche de fond (leader) : regarde toutes les 10 min s'il est l'heure de la vérification du jour."""
    from app.core import clock
    while True:
        try:
            async with AsyncSessionLocal() as db:
                state = await get_state(db)
            if due(state, clock.now()):
                await run_once()
        except Exception:   # noqa: BLE001
            log.exception("Taux ARC automatique")
        await asyncio.sleep(600)
