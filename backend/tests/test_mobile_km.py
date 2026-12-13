"""TASK-064 : calcul des km (filtrage, Haversine, aller-retour, trous)."""
from datetime import datetime, timedelta, timezone

from app.core.mobile_km import Point, compute_trip, haversine_m, total_km

T0 = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)
# ~111,2 m par 0,001 degré de latitude
STEP = 0.001


def line(n, start_lat=45.5, lon=-73.6, dlat=STEP, dt=5, t0=T0, acc=5.0):
    return [Point(t0 + timedelta(seconds=i * dt), start_lat + i * dlat, lon, acc) for i in range(n)]


def test_haversine_known_distance():
    # Montréal (45.5017,-73.5673) -> Québec (46.8139,-71.2080) ~ 233 km à vol d'oiseau
    assert 230_000 < haversine_m(45.5017, -73.5673, 46.8139, -71.2080) < 236_000


def test_straight_line_sum():
    r = compute_trip(line(11))
    assert abs(r.gps_m - 10 * 111.2) < 5
    assert not r.gaps


def test_round_trip_counts_real_path():
    aller = line(11)
    retour = [Point(aller[-1].t + timedelta(seconds=5 * (i + 1)), aller[-1].lat - (i + 1) * STEP, -73.6, 5.0) for i in range(10)]
    r = compute_trip(aller + retour)
    km, est = total_km(r, [])
    assert abs(r.gps_m - 20 * 111.2) < 10      # départ = arrivée, mais 2,2 km parcourus
    assert km == round(r.gps_m / 1000, 2) and est == 0


def test_bad_accuracy_ignored():
    pts = line(5)
    pts.insert(2, Point(pts[1].t + timedelta(seconds=2), 45.9, -73.6, 80.0))
    r = compute_trip(pts)
    assert r.rejected["precision"] == 1
    assert abs(r.gps_m - 4 * 111.2) < 5


def test_impossible_jump_ignored():
    pts = line(5)
    pts.insert(2, Point(pts[1].t + timedelta(seconds=2), 45.6, -73.6, 5.0))   # 11 km en 2 s
    r = compute_trip(pts)
    assert r.rejected["saut"] == 1
    assert abs(r.gps_m - 4 * 111.2) < 5


def test_stationary_noise_ignored():
    pts = [Point(T0 + timedelta(seconds=5 * i), 45.5 + (0.00003 if i % 2 else 0), -73.6, 8.0) for i in range(60)]
    r = compute_trip(pts)                        # ±3 m de bruit pendant 5 minutes à l'arrêt
    assert r.gps_m == 0
    assert r.rejected["arret"] == 59


def test_slow_movement_still_counts():
    # 4 m par point (marche lente) : chaque point seul est sous le seuil, mais le cumul depuis le dernier gardé compte
    pts = [Point(T0 + timedelta(seconds=5 * i), 45.5 + i * 0.000036, -73.6, 5.0) for i in range(101)]
    r = compute_trip(pts)
    assert 380 < r.gps_m <= 401


def test_gap_detected_and_estimated():
    a = line(5)
    b = line(5, start_lat=a[-1].lat + 0.02, t0=a[-1].t + timedelta(minutes=4))   # 2,2 km sans point pendant 4 min
    r = compute_trip(a + b)
    assert len(r.gaps) == 1
    assert abs(r.gps_m - 8 * 111.2) < 10
    km, est = total_km(r, [3000.0])               # itinéraire routier : 3 km
    assert est == 3.0 and abs(km - (r.gps_m / 1000 + 3.0)) < 0.01
    km2, est2 = total_km(r, [None])               # itinéraire indisponible -> vol d'oiseau × 1,3
    assert abs(est2 - r.gaps[0].straight_m * 1.3 / 1000) < 0.01


def test_pause_without_moving_is_not_a_gap():
    a = line(3)
    b = [Point(a[-1].t + timedelta(minutes=10), a[-1].lat, a[-1].lon, 5.0)]
    r = compute_trip(a + b)
    assert not r.gaps


def test_zigzag_a_l_arret_ne_compte_pas():
    """Philippe 2026-12-11 : arrêté sur place, le GPS sautait dans tous les sens (≈150 m comptés). Points à 15-25 m
    autour du vrai endroit (précision 25 m), en zigzag ; avant ce correctif, ce test comptait des centaines de mètres."""
    import math
    pts = []
    for i in range(40):                                   # 40 points sur 3 min 20 s, au même endroit
        a = i * 2.4
        dm = 15 + (i % 3) * 5                             # 15 à 25 m du vrai endroit
        pts.append(Point(T0 + timedelta(seconds=i * 5), 45.5 + dm * math.cos(a) / 111320,
                         -73.6 + dm * math.sin(a) / (111320 * math.cos(math.radians(45.5))),
                         45.0 if i < 4 else 25.0, 0.2))
    r = compute_trip(pts)
    assert r.gps_m < 20, r.gps_m


def test_depart_attend_une_bonne_precision():
    pts = [Point(T0, 45.5, -73.6, 45.0), Point(T0 + timedelta(seconds=5), 45.5004, -73.6, 40.0)] + \
          line(5, start_lat=45.501, t0=T0 + timedelta(seconds=10))
    r = compute_trip(pts)
    assert r.rejected["depart"] == 2
    assert r.kept[0].lat == 45.501


def test_depart_sans_bonne_precision_apres_60_s():
    pts = [Point(T0 + timedelta(seconds=i * 15), 45.5 + i * STEP, -73.6, 35.0) for i in range(8)]
    r = compute_trip(pts)
    assert r.kept and (r.kept[0].t - T0).total_seconds() >= 60


def test_en_mouvement_lent_avec_vitesse_compte():
    pts = [Point(T0 + timedelta(seconds=i * 5), 45.5 + i * 0.0002, -73.6, 15.0, 4.5) for i in range(11)]
    r = compute_trip(pts)
    assert r.gps_m > 180
