// Calculs de la navigation (TASK-064) : position sur l'itinéraire, distance restante, sortie du trajet.
import { haversine } from './km'

// Point le plus proche sur un segment (approximation plane locale, suffisante à l'échelle d'une rue)
function projectOnSegment(p, a, b) {
  const k = Math.cos(p.lat * Math.PI / 180)
  const ax = a.lon * k, ay = a.lat, bx = b.lon * k, by = b.lat, px = p.lon * k, py = p.lat
  const dx = bx - ax, dy = by - ay
  const L2 = dx * dx + dy * dy
  let t = L2 ? ((px - ax) * dx + (py - ay) * dy) / L2 : 0
  t = Math.max(0, Math.min(1, t))
  return { lat: ay + t * dy, lon: (ax + t * dx) / k, t }
}

// shape : [[lat, lon], ...]. Retourne { index (segment), point, offRouteM, remainingM }
export function locate(shape, p, hintIndex = 0) {
  let best = null
  const from = Math.max(0, hintIndex - 30)
  for (let i = from; i < shape.length - 1; i++) {
    const a = { lat: shape[i][0], lon: shape[i][1] }, b = { lat: shape[i + 1][0], lon: shape[i + 1][1] }
    const q = projectOnSegment(p, a, b)
    const d = haversine(p, q)
    if (!best || d < best.d) best = { i, q, d }
    if (best && i > hintIndex + 400 && d > best.d + 2000) break
  }
  if (!best) return { index: 0, point: p, offRouteM: Infinity, remainingM: 0 }
  let rem = haversine(best.q, { lat: shape[best.i + 1][0], lon: shape[best.i + 1][1] })
  for (let j = best.i + 1; j < shape.length - 1; j++) rem += haversine({ lat: shape[j][0], lon: shape[j][1] }, { lat: shape[j + 1][0], lon: shape[j + 1][1] })
  return { index: best.i, point: best.q, offRouteM: best.d, remainingM: rem }
}

// Distance le long de l'itinéraire entre la position projetée (segment i) et l'index de forme `target`
export function distanceAlong(shape, loc, target) {
  if (target <= loc.index) return 0
  let d = haversine(loc.point, { lat: shape[loc.index + 1][0], lon: shape[loc.index + 1][1] })
  for (let j = loc.index + 1; j < target && j < shape.length - 1; j++) d += haversine({ lat: shape[j][0], lon: shape[j][1] }, { lat: shape[j + 1][0], lon: shape[j + 1][1] })
  return d
}

export function bearing(a, b) {
  const r = x => x * Math.PI / 180
  const y = Math.sin(r(b.lon - a.lon)) * Math.cos(r(b.lat))
  const x = Math.cos(r(a.lat)) * Math.sin(r(b.lat)) - Math.sin(r(a.lat)) * Math.cos(r(b.lat)) * Math.cos(r(b.lon - a.lon))
  return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360
}

// Flèche selon le type de manœuvre Valhalla
export function arrow(type) {
  return ({ 1: '⬆', 2: '↱', 3: '↰', 4: '🏁', 5: '🏁', 6: '🏁', 7: '⬆', 8: '⬆', 9: '↗', 10: '➡', 11: '↘', 12: '↩', 13: '↪', 14: '↙', 15: '⬅', 16: '↖',
    17: '⬆', 18: '↗', 19: '↖', 20: '↗', 21: '↖', 22: '⬆', 23: '↗', 24: '↖', 25: '⬆', 26: '⟳', 27: '↗', 28: '⛴', 29: '⛴', 37: '↗', 38: '↖' })[type] || '⬆'
}

export function fmtDist(m) {
  if (m == null) return ''
  if (m >= 1000) return `${(m / 1000).toLocaleString('fr-CA', { maximumFractionDigits: m >= 10000 ? 0 : 1 })} km`
  if (m >= 100) return `${Math.round(m / 50) * 50} m`
  return `${Math.max(0, Math.round(m / 10) * 10)} m`
}

export function fmtDuration(s) {
  const m = Math.round(s / 60)
  if (m < 60) return `${m} min`
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')}`
}
