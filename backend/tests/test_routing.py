"""TASK-064 : décodage des itinéraires Valhalla (polyline6) et lecture d'une réponse (interface RouteProvider)."""
import asyncio

import httpx

from app.core import routing


def _enc(coords):
    out, plat, plon = [], 0, 0
    for lat, lon in coords:
        for v, p in ((round(lat * 1e6), plat), (round(lon * 1e6), plon)):
            d = v - p
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 0x20:
                out.append(chr((0x20 | (d & 0x1F)) + 63)); d >>= 5
            out.append(chr(d + 63))
        plat, plon = round(lat * 1e6), round(lon * 1e6)
    return "".join(out)


def test_polyline6_roundtrip():
    pts = [(46.02, -73.44), (46.0215, -73.4412), (45.5017, -73.5673)]
    dec = routing.decode_polyline6(_enc(pts))
    assert all(abs(a - c) < 1e-6 and abs(b - d) < 1e-6 for (a, b), (c, d) in zip(dec, pts))


def test_valhalla_parse(monkeypatch):
    shape = _enc([(46.02, -73.44), (46.03, -73.45), (46.04, -73.46)])
    body = {"trip": {"summary": {"length": 2.5, "time": 240}, "legs": [{"shape": shape, "maneuvers": [
        {"instruction": "Conduisez vers le nord.", "type": 1, "length": 1.2, "time": 100, "begin_shape_index": 0},
        {"instruction": "Tournez à droite sur Rue Lépine.", "verbal_pre_transition_instruction": "Tournez à droite sur Rue Lépine.",
         "type": 10, "length": 1.3, "time": 140, "begin_shape_index": 1, "street_names": ["Rue Lépine"]}]}]}}

    def handler(req):
        assert req.url.path == "/route"
        return httpx.Response(200, json=body)
    real = httpx.AsyncClient
    monkeypatch.setattr(routing.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    r = asyncio.run(routing.Valhalla("http://valhalla.test").route((46.02, -73.44), (46.04, -73.46)))
    assert r.distance_m == 2500 and r.time_s == 240 and len(r.shape) == 3
    assert r.maneuvers[1].street == "Rue Lépine" and r.maneuvers[1].begin_index == 1


def test_road_distance_none_when_down(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("down")
    real = httpx.AsyncClient
    monkeypatch.setattr(routing.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    assert asyncio.run(routing.road_distance_m((46, -73), (46.1, -73.1))) is None
