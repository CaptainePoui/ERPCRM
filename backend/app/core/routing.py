"""Itinéraires et recherche d'adresses de l'app mobile (TASK-064, D11).

Le calcul d'itinéraire passe par l'interface `RouteProvider` : Valhalla auto-hébergé aujourd'hui ; Google ou TomTom
pourront s'ajouter comme une autre classe (même méthode `route`) sans toucher à l'app.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)

# Québec + Ontario (ouest, sud, est, nord) : la recherche d'adresses reste dans ces deux provinces
QC_ON_BBOX = (-95.2, 41.6, -57.1, 63.0)


class RoutingUnavailable(Exception):
    pass


@dataclass
class Maneuver:
    instruction: str
    verbal: str | None
    type: int
    distance_m: float
    time_s: float
    begin_index: int          # index dans `shape`
    street: str | None = None


@dataclass
class Route:
    distance_m: float
    time_s: float
    shape: list[tuple[float, float]]           # [(lat, lon)]
    maneuvers: list[Maneuver] = field(default_factory=list)
    provider: str = ""


class RouteProvider:
    name = "base"

    async def route(self, start: tuple[float, float], end: tuple[float, float]) -> Route:   # pragma: no cover
        raise NotImplementedError


def decode_polyline6(s: str) -> list[tuple[float, float]]:
    coords, idx, lat, lon = [], 0, 0, 0
    while idx < len(s):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(s[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += d
            else:
                lon += d
        coords.append((lat / 1e6, lon / 1e6))
    return coords


class Valhalla(RouteProvider):
    name = "valhalla"

    def __init__(self, url: str | None = None):
        self.url = (url or settings.VALHALLA_URL).rstrip("/")

    async def route(self, start, end) -> Route:
        body = {"locations": [{"lat": start[0], "lon": start[1]}, {"lat": end[0], "lon": end[1]}],
                "costing": "auto", "units": "kilometers", "language": "fr-FR",
                "directions_options": {"units": "kilometers", "language": "fr-FR"}}
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post(f"{self.url}/route", json=body)
        except httpx.HTTPError as ex:
            raise RoutingUnavailable(f"Service d'itinéraire injoignable ({ex.__class__.__name__})")
        if r.status_code != 200:
            raise RoutingUnavailable(f"Aucun itinéraire ({r.status_code}) : {r.text[:200]}")
        trip = r.json()["trip"]
        shape: list = []
        mans: list[Maneuver] = []
        for leg in trip["legs"]:
            off = len(shape)
            shape.extend(decode_polyline6(leg["shape"]))
            for m in leg["maneuvers"]:
                mans.append(Maneuver(instruction=m.get("instruction", ""), verbal=m.get("verbal_pre_transition_instruction"),
                                     type=m.get("type", 0), distance_m=m.get("length", 0) * 1000, time_s=m.get("time", 0),
                                     begin_index=off + m.get("begin_shape_index", 0),
                                     street=(m.get("street_names") or [None])[0]))
        s = trip["summary"]
        return Route(distance_m=s["length"] * 1000, time_s=s["time"], shape=shape, maneuvers=mans, provider=self.name)


def provider() -> RouteProvider:
    return Valhalla()


async def road_distance_m(start, end) -> float | None:
    """Distance routière (trou de suivi à estimer) ; None si le service est indisponible."""
    try:
        return (await provider().route(start, end)).distance_m
    except Exception as ex:   # noqa: BLE001
        log.warning("Itinéraire pour un trou de suivi indisponible : %s", ex)
        return None


async def photon_search(q: str, lat: float | None = None, lon: float | None = None, limit: int = 8) -> list[dict]:
    params = {"q": q, "limit": limit, "lang": "fr", "bbox": ",".join(str(v) for v in QC_ON_BBOX)}
    if lat is not None and lon is not None:
        params.update({"lat": lat, "lon": lon})
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(f"{settings.PHOTON_URL.rstrip('/')}/api", params=params)
        r.raise_for_status()
    except httpx.HTTPError as ex:
        raise RoutingUnavailable(f"Recherche d'adresses injoignable ({ex.__class__.__name__})")
    return [_feature(f) for f in r.json().get("features", [])]


def _feature(f: dict) -> dict:
    p, (flon, flat) = f.get("properties", {}), f["geometry"]["coordinates"]
    street = " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
    name = p.get("name")
    line1 = name if name and name != street else street or name or ""
    line2 = ", ".join(x for x in (street if line1 != street else None, p.get("city"), p.get("state")) if x)
    return {"label": line1, "detail": line2, "lat": flat, "lon": flon, "source": "osm"}


async def photon_reverse(lat: float, lon: float) -> dict | None:
    """Adresse la plus proche d'un point (appui long sur la carte de l'app, Philippe 2026-12-11). None si rien autour."""
    # d'abord une adresse civique à moins de 80 m (sinon Photon donne surtout la rue), puis n'importe quoi de proche
    base = {"lat": lat, "lon": lon, "lang": "fr", "limit": 1}
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            for extra in ({"layer": "house", "radius": 0.08}, {}):
                r = await c.get(f"{settings.PHOTON_URL.rstrip('/')}/reverse", params={**base, **extra})
                r.raise_for_status()
                feats = r.json().get("features", [])
                if feats:
                    return _feature(feats[0])
    except httpx.HTTPError as ex:
        raise RoutingUnavailable(f"Recherche d'adresses injoignable ({ex.__class__.__name__})")
    return None


async def geocode(address: str) -> tuple[float, float] | None:
    try:
        res = await photon_search(address, limit=1)
    except RoutingUnavailable:
        return None
    return (res[0]["lat"], res[0]["lon"]) if res else None
