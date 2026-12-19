// Suivi des déplacements et synchronisation hors-ligne de l'app mobile (TASK-064).
// - Le GPS ne tourne QUE pendant un déplacement démarré par l'employé (Loi 25) : watchPosition est arrêté à l'arrêt.
// - Un point environ toutes les 5 s ou tous les 15 m, gardé d'abord sur le téléphone (IndexedDB), envoyé par lots.
// - Écran gardé allumé (Wake Lock) ; si l'app passe en arrière-plan (iPhone : plus de GPS), le trou est signalé au
//   retour et le serveur le complète par l'itinéraire routier (segment « estimé »).
// - Tout ce qui doit aller au serveur passe par une file (démarrage, points, arrêt, reçus) rejouée quand le réseau revient.
import mapi from './mapi'
import { kvGet, kvSet, qAdd, qAll, qDel, qPut, pAdd, pForTrip, pCount, pDel } from './idb'
import { step, GAP_S } from './km'

const listeners = new Set()
let trip = null              // déplacement en cours (copie en mémoire de kv 'trip')
let watchId = null
let wakeLock = null
let lastRecorded = null      // dernier point enregistré (pour le pas de 5 s / 15 m)
let pending = 0
let syncing = false
let interruption = null      // { from, to } : à montrer au retour
let lastSyncError = null

const uid = () => (crypto.randomUUID ? crypto.randomUUID() : 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2))

function emit() {
  const s = snapshot()
  listeners.forEach(fn => { try { fn(s) } catch { /* écran démonté */ } })
}

export function snapshot() {
  const km = trip ? ((trip.km?.meters || 0) + (trip.km?.estimated || 0)) / 1000 : 0
  return { trip, km, pending, online: navigator.onLine, interruption, lastSyncError, tracking: watchId != null }
}

export function subscribe(fn) {
  listeners.add(fn)
  fn(snapshot())
  return () => listeners.delete(fn)
}

export function clearInterruption() { interruption = null; emit() }

async function saveTrip() { await kvSet('trip', trip || undefined) }

async function refreshPending() {
  const q = await qAll()
  pending = q.length + (await pCount())
}

// ------------------------------------------------------------------ Wake Lock

async function lockScreen() {
  try {
    if ('wakeLock' in navigator && document.visibilityState === 'visible' && !wakeLock) {
      wakeLock = await navigator.wakeLock.request('screen')
      wakeLock.addEventListener('release', () => { wakeLock = null })
    }
  } catch { wakeLock = null }
}

function unlockScreen() {
  if (holds.size) return               // une page ou un appel garde l'écran allumé
  try { wakeLock?.release() } catch { /* déjà relâché */ } wakeLock = null
}

// Qui garde l'écran allumé en plus d'un déplacement : la page Navigation (D27), la page Téléphone et tout appel en cours
// (2026-12-11, Philippe : « l'écran s'est fermé, l'application était pas supposée la garder ouverte » : écran fermé =
// l'iPhone met la page en pause et le poste se déconnecte, un appel en cours tombe).
const holds = new Set()
let pageHold = false                    // gardé pour le retour dans l'app (ci-dessous) : vrai si quelqu'un garde l'écran
export function holdScreen(on, who = 'navigation') {
  if (on) holds.add(who); else holds.delete(who)
  pageHold = holds.size > 0
  if (on) lockScreen()
  else if (watchId == null) unlockScreen()
}

// ------------------------------------------------------------------ GPS

function onPosition(pos) {
  if (!trip) return
  const c = pos.coords
  const p = { t: pos.timestamp || Date.now(), lat: c.latitude, lon: c.longitude, acc: c.accuracy, speed: c.speed, heading: c.heading }
  // chaque position brute sert à la navigation (suivi de la carte) ; l'enregistrement, lui, garde ~5 s / 15 m
  window.dispatchEvent(new CustomEvent('m-position', { detail: p }))
  if (lastRecorded) {
    const dt = (p.t - lastRecorded.t) / 1000
    const moved = Math.hypot((p.lat - lastRecorded.lat) * 111320, (p.lon - lastRecorded.lon) * 111320 * Math.cos(p.lat * Math.PI / 180))
    if (dt < 5 && moved < 15) return
  }
  lastRecorded = p
  const r = step(trip.km || { last: null, meters: 0, estimated: 0 }, p)
  trip.km = r.state
  if (r.gap) trip.gaps = [...(trip.gaps || []), { from: r.gap.from.t, to: r.gap.to.t }]
  if (!trip.start_lat) { trip.start_lat = p.lat; trip.start_lon = p.lon }
  // Chemin parcouru, pour la ligne bleue de la carte (2026-12-11, Philippe : « que je voie mon petit chemin que je fais
  // avec une belle petite ligne bleue ») : gardé avec le déplacement (survit à un rechargement), allégé au besoin
  // Seulement les points comptés (2026-12-11 : sinon la ligne zigzague autour de l'endroit où on est arrêté)
  if (r.kept) {
    trip.trace = [...(trip.trace || []), [Math.round(p.lon * 1e6) / 1e6, Math.round(p.lat * 1e6) / 1e6]]
    if (trip.trace.length > 4000) trip.trace = trip.trace.filter((_, i) => i % 2 === 0 || i === trip.trace.length - 1)
    window.dispatchEvent(new CustomEvent('m-trace', { detail: trip.trace }))
  }
  pAdd({ trip_ref: trip.ref, t: new Date(p.t).toISOString(), lat: p.lat, lon: p.lon, acc: p.acc, speed: p.speed })
    .then(() => { pending++; saveTrip(); emit() })
}

// Position refusée pour la page web (2026-12-11, Philippe : « le GPS n'était pas activé pour la page web, j'ai dû
// l'activer ») : on le détecte d'avance et à chaque erreur, et l'app montre comment l'activer (GpsHelp)
export const GPS_DENIED = 'Accès à la position refusé'
export async function gpsPermission() {
  try { return (await navigator.permissions?.query({ name: 'geolocation' }))?.state || 'unknown' } catch { return 'unknown' }
}
export function askGps() {
  return new Promise(res => navigator.geolocation?.getCurrentPosition(() => res('granted'), e => res(e.code === 1 ? 'denied' : 'error'), { enableHighAccuracy: true, timeout: 15000 }))
}

function startWatch() {
  if (watchId != null || !('geolocation' in navigator)) return
  watchId = navigator.geolocation.watchPosition(onPosition, err => {
    window.dispatchEvent(new CustomEvent('m-gps-error', { detail: err.code === 1 ? GPS_DENIED : 'Position GPS indisponible' }))
  }, { enableHighAccuracy: true, maximumAge: 0, timeout: 30000 })
  lockScreen()
}

function stopWatch() {
  if (watchId != null) navigator.geolocation.clearWatch(watchId)
  watchId = null
  unlockScreen()
}

let hiddenAt = null
document.addEventListener('visibilitychange', () => {
  if (pageHold && document.visibilityState === 'visible') lockScreen()   // le téléphone relâche l'écran quand l'app est cachée
  if (!trip) return
  if (document.visibilityState === 'hidden') {
    hiddenAt = Date.now()
    kvSet('hidden_at', hiddenAt)
  } else {
    lockScreen()
    const from = hiddenAt
    hiddenAt = null
    kvSet('hidden_at', undefined)
    if (from && (Date.now() - from) / 1000 > GAP_S) {
      interruption = { from, to: Date.now() }
      emit()
    }
  }
})

// ------------------------------------------------------------------ déplacement

export async function startTrip({ kind = 'rapide', company_id = null, company_name = null, ticket_id = null, ticket_label = null,
  dest_label = null, dest_unit = null, dest_lat = null, dest_lon = null } = {}) {
  if (trip) return trip
  const ref = uid()
  trip = { ref, kind, company_id, company_name, ticket_id, ticket_label, dest_label, dest_unit, dest_lat, dest_lon,
    started_at: new Date().toISOString(), km: { last: null, meters: 0, estimated: 0 }, gaps: [], server_id: null }
  await saveTrip()
  await qAdd({ type: 'trip_start', ref, payload: { client_ref: ref, kind, company_id, ticket_id, started_at: trip.started_at,
    dest_label, dest_unit, dest_lat, dest_lon } })
  lastRecorded = null
  startWatch()
  // position de départ tout de suite
  navigator.geolocation?.getCurrentPosition(onPosition, () => {}, { enableHighAccuracy: true, timeout: 15000 })
  await refreshPending()
  emit()
  sync()
  return trip
}

export async function setDestination(d) {
  if (!trip) return
  Object.assign(trip, d)
  await saveTrip()
  emit()
}

// L'arrêt : le serveur calcule (points tous envoyés d'abord). Retourne { ok, expense_id } ou { queued: true } hors ligne.
export async function stopTrip(payload) {
  if (!trip) return { ok: false }
  const ref = trip.ref
  stopWatch()
  await qAdd({ type: 'trip_stop', ref, payload: { ...payload, ended_at: new Date().toISOString() } })
  const done = trip
  trip = null
  await saveTrip()
  await refreshPending()
  emit()
  const res = await sync()
  const id = (await kvGet('stopped') || {})[ref]
  if (id) return { ok: true, expense_id: id, trip: done }
  return { queued: true, trip: done, error: res?.error }
}

// Km et montant avant de confirmer : il faut que les points soient sur le serveur
export async function previewStop(km_corrected) {
  if (!trip) return null
  await sync()
  const id = trip.server_id || (await kvGet('tripmap') || {})[trip.ref]
  if (!id) return { offline: true, km: snapshot().km }
  try {
    const { data } = await mapi.get(`/trips/${id}/preview`, { params: km_corrected != null ? { km_corrected } : {} })
    return data
  } catch (e) {
    if (!e.response) return { offline: true, km: snapshot().km }
    throw e
  }
}

// ------------------------------------------------------------------ reçus hors-ligne

export async function queueReceipt(blob, filename) {
  const ref = uid()
  await qAdd({ type: 'receipt', ref, blob, filename, mime: blob.type || 'image/jpeg', created: Date.now() })
  await refreshPending()
  emit()
  sync()
  return ref
}

export async function receiptServerId(ref) { return (await kvGet('receipts') || {})[ref] || null }

// ------------------------------------------------------------------ synchronisation

async function flushPoints(ref, id) {
  for (;;) {
    const batch = await pForTrip(ref, 500)
    if (!batch.length) return
    await mapi.post(`/trips/${id}/points`, { points: batch.map(p => ({ t: p.t, lat: p.lat, lon: p.lon, acc: p.acc, speed: p.speed })) })
    await pDel(batch.map(p => p.id))
  }
}

export async function sync() {
  if (syncing) return { busy: true }
  if (!navigator.onLine) { await refreshPending(); emit(); return { error: 'offline' } }
  syncing = true
  let firstError = null
  try {
    const map = await kvGet('tripmap') || {}
    for (const item of await qAll()) {
      try {
        await syncItem(item, map)
        if (item.error) { delete item.error }
      } catch (e) {
        const msg = e.response ? (e.response.data?.detail || `Erreur ${e.response.status}`) : 'Pas de réseau'
        firstError = firstError || (typeof msg === 'string' ? msg : 'Erreur')
        if (!e.response || e.response.status >= 500 || e.response.status === 401) break   // réseau/serveur : on réessaiera
        // Refus du serveur (4xx) : l'élément reste dans la file (jamais jeté, surtout pas une photo), marqué en erreur
        item.error = firstError
        item.tries = (item.tries || 0) + 1
        await qPut(item)
      }
    }
    if (trip && !firstError) {
      const id = trip.server_id || map[trip.ref]
      if (id) await flushPoints(trip.ref, id)
    }
    lastSyncError = firstError
    return firstError ? { error: firstError } : { ok: true }
  } catch (e) {
    lastSyncError = e.response ? (e.response.data?.detail || `Erreur ${e.response.status}`) : 'Pas de réseau'
    return { error: lastSyncError }
  } finally {
    syncing = false
    await refreshPending()
    emit()
  }
}

async function syncItem(item, map) {
  if (item.type === 'trip_start') {
    const { data } = await mapi.post('/trips', item.payload)
    map[item.ref] = data.id
    await kvSet('tripmap', map)
    if (trip && trip.ref === item.ref) { trip.server_id = data.id; await saveTrip() }
    await qDel(item.id)
  } else if (item.type === 'trip_stop') {
    const id = map[item.ref]
    if (!id) return                         // le démarrage n'est pas encore sur le serveur : prochain tour
    await flushPoints(item.ref, id)
    const { data } = await mapi.post(`/trips/${id}/stop`, item.payload)
    const stopped = await kvGet('stopped') || {}
    stopped[item.ref] = data.expense_id
    await kvSet('stopped', stopped)
    await qDel(item.id)
  } else if (item.type === 'receipt') {
    const fd = new FormData()
    fd.append('file', item.blob, item.filename || 'recu.jpg')
    fd.append('client_ref', item.ref)
    const { data } = await mapi.post('/receipts', fd)
    const rc = await kvGet('receipts') || {}
    rc[item.ref] = data.id
    await kvSet('receipts', rc)
    await qDel(item.id)
    window.dispatchEvent(new CustomEvent('m-receipt-synced', { detail: { ref: item.ref, id: data.id } }))
  } else if (item.type === 'expense_update') {
    let id = item.expense_id
    if (!id && item.receipt_ref) id = (await kvGet('receipts') || {})[item.receipt_ref]
    if (!id) return                         // le reçu n'est pas encore envoyé : prochain tour
    await mapi.put(`/expenses/${id}`, item.payload)
    await qDel(item.id)
  } else {
    await qDel(item.id)
  }
}

export async function queueItems() { return qAll() }

// ------------------------------------------------------------------ démarrage

let started = false
export async function initTracker() {
  if (started) return
  started = true
  trip = (await kvGet('trip')) || null
  if (trip) {
    const h = await kvGet('hidden_at')
    if (h && (Date.now() - h) / 1000 > GAP_S) interruption = { from: h, to: Date.now() }
    kvSet('hidden_at', undefined)
    startWatch()           // déplacement démarré volontairement et pas encore arrêté : le suivi reprend
  }
  await refreshPending()
  emit()
  window.addEventListener('online', () => sync())
  window.addEventListener('offline', () => emit())
  setInterval(() => { if (pending || trip) sync() }, 15000)
  sync()
}

export function currentTrip() { return trip }
export function currentTrace() { return trip?.trace || [] }
export function lastPosition() { return lastRecorded }
