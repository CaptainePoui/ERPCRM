"""Calcul des km d'un déplacement (TASK-064, D10) — code pur, sans base de données, testé dans tests/test_mobile_km.py.

Règles du prompt de Philippe (2026-12-09) :
- point ignoré si sa précision est pire que 50 m ; le 1er point compté doit être précis à 20 m (60 s au plus d'attente) ;
- saut impossible ignoré (plus de 200 km/h depuis le dernier point gardé) ;
- petits déplacements à l'arrêt ignorés (bruit GPS) : un point trop près du dernier point gardé est ignoré ; le
  mouvement lent finit quand même par compter, parce qu'on compare toujours au dernier point GARDÉ ;
- distance = somme Haversine des points gardés (un aller-retour compte le vrai trajet, pas départ↔arrivée) ;
- trou (app en arrière-plan sur iPhone) : plus de GAP_SECONDS sans point ET au moins GAP_MIN_M de distance ->
  segment à compléter par l'itinéraire routier, marqué « estimé ».
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

EARTH_RADIUS_M = 6371008.8
MAX_ACCURACY_M = 50.0
MAX_SPEED_KMH = 200.0
MIN_STEP_M = 10.0            # en dessous (ou sous la précision du point), c'est du bruit à l'arrêt
GAP_SECONDS = 90.0           # le téléphone envoie un point aux ~5 s : 90 s sans point = suivi interrompu
GAP_MIN_M = 300.0            # un trou sans déplacement réel (attente à un feu, app cachée sur place) ne compte pas
# 2026-12-11 (Philippe : « 150 m en restant sur place, en zigzag ») : départ seulement avec une bonne précision, et
# un saut plus petit que la somme des précisions des deux points pendant que le GPS dit « immobile » est du bruit
START_ACCURACY_M = 20.0      # le 1er point compté doit être précis à 20 m...
START_WAIT_S = 60.0          # ...sauf après 60 s sans mieux (on prend alors ce qu'il y a, ≤ 50 m)
STILL_SPEED_MS = 0.55        # moins de 2 km/h selon le GPS = immobile


@dataclass
class Point:
    t: datetime
    lat: float
    lon: float
    accuracy: float | None = None
    speed: float | None = None


@dataclass
class Gap:
    start: Point          # dernier point avant la coupure
    end: Point            # premier point après
    straight_m: float     # distance à vol d'oiseau (repli si l'itinéraire routier est indisponible)


@dataclass
class TripResult:
    kept: list[Point] = field(default_factory=list)
    gps_m: float = 0.0                       # mesuré par le GPS, trous exclus
    gaps: list[Gap] = field(default_factory=list)
    rejected: dict = field(default_factory=lambda: {"precision": 0, "saut": 0, "arret": 0, "depart": 0})


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def compute_trip(points: list[Point]) -> TripResult:
    r = TripResult()
    last: Point | None = None
    pts = sorted(points, key=lambda x: x.t)
    first_t = pts[0].t if pts else None
    for p in pts:
        if p.accuracy is not None and p.accuracy > MAX_ACCURACY_M:
            r.rejected["precision"] += 1
            continue
        if last is None:
            if p.accuracy is not None and p.accuracy > START_ACCURACY_M and (p.t - first_t).total_seconds() < START_WAIT_S:
                r.rejected["depart"] += 1
                continue
            r.kept.append(p)
            last = p
            continue
        d = haversine_m(last.lat, last.lon, p.lat, p.lon)
        dt = (p.t - last.t).total_seconds()
        if dt <= 0:
            continue
        if d / dt * 3.6 > MAX_SPEED_KMH:
            r.rejected["saut"] += 1
            continue
        if dt > GAP_SECONDS and d >= GAP_MIN_M:
            r.gaps.append(Gap(start=last, end=p, straight_m=d))
            r.kept.append(p)
            last = p
            continue
        if d < max(MIN_STEP_M, p.accuracy or 0.0) or (
                p.speed is not None and 0 <= p.speed < STILL_SPEED_MS and d < (p.accuracy or 0.0) + (last.accuracy or 0.0)):
            r.rejected["arret"] += 1
            continue
        r.gps_m += d
        r.kept.append(p)
        last = p
    return r


def total_km(result: TripResult, gap_route_m: list[float | None]) -> tuple[float, float]:
    """(km total, km estimés). gap_route_m[i] = distance routière du trou i (None = itinéraire indisponible ->
    vol d'oiseau × 1,3, facteur routier usuel)."""
    est = 0.0
    for g, routed in zip(result.gaps, gap_route_m):
        est += routed if routed is not None else g.straight_m * 1.3
    return round((result.gps_m + est) / 1000, 2), round(est / 1000, 2)
