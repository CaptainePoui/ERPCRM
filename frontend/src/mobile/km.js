// Calcul local des km pendant le déplacement (affiché dans le bandeau). Mêmes règles que le serveur
// (backend/app/core/mobile_km.py), qui fait foi pour la dépense : précision <= 50 m, saut > 200 km/h ignoré,
// bruit à l'arrêt ignoré (moins de 10 m ou de la précision du point depuis le dernier point gardé).
// 2026-12-11 (Philippe : « il m'a localisé plein de points autour de moi, 150 m en restant sur place, en zigzag ») :
// - départ : le 1er point compté doit être précis à 20 m (sinon, après 60 s, on prend ce qu'il y a, ≤ 50 m) ;
// - immobile : le GPS dit moins de 2 km/h et le saut est plus petit que la somme des précisions des deux points -> bruit, ignoré.
export const MAX_ACC = 50, MAX_KMH = 200, MIN_STEP = 10, GAP_S = 90, GAP_MIN_M = 300
export const START_ACC = 20, START_WAIT_S = 60, STILL_MS = 0.55

export function haversine(a, b) {
  const R = 6371008.8, rad = x => x * Math.PI / 180
  const dp = rad(b.lat - a.lat), dl = rad(b.lon - a.lon)
  const h = Math.sin(dp / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(dl / 2) ** 2
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)))
}

// état : { last, meters, estimated }
export function step(state, p) {
  if (p.acc != null && p.acc > MAX_ACC) return { state, kept: false }
  if (!state.last) {
    const firstT = state.firstT ?? p.t
    if (p.acc != null && p.acc > START_ACC && (p.t - firstT) / 1000 < START_WAIT_S) return { state: { ...state, firstT }, kept: false }
    return { state: { ...state, firstT, last: p }, kept: true }
  }
  const d = haversine(state.last, p)
  const dt = (p.t - state.last.t) / 1000
  if (dt <= 0) return { state, kept: false }
  if (d / dt * 3.6 > MAX_KMH) return { state, kept: false }
  if (dt > GAP_S && d >= GAP_MIN_M) {
    return { state: { ...state, last: p, estimated: state.estimated + d * 1.3 }, kept: true, gap: { from: state.last, to: p } }
  }
  if (d < Math.max(MIN_STEP, p.acc || 0)) return { state, kept: false }
  if (p.speed != null && p.speed >= 0 && p.speed < STILL_MS && d < (p.acc || 0) + (state.last.acc || 0)) return { state, kept: false }
  return { state: { ...state, last: p, meters: state.meters + d }, kept: true }
}
