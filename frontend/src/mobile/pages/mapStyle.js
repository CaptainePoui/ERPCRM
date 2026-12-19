// Style de carte (MapLibre) : donné par le serveur (/me → map_style_url et map_style_dark_url, tuiles OpenFreeMap par
// défaut, jamais tile.openstreetmap.org) ; gardé en mémoire locale pour le hors-ligne.
// Carte de nuit (Philippe 2026-12-17 : « elle brille très fort dans mon auto… une heure avant le coucher du soleil ») :
// de 1 h avant le coucher du soleil jusqu'au lever, calculés dans le téléphone pour l'endroit et la date (aucun capteur :
// une app web n'a pas accès au capteur de lumière). Bouton 🌙/☀️ pour forcer jusqu'au prochain changement automatique.
import { useEffect, useState } from 'react'
import mapi from '../mapi'

const FALLBACK = 'https://tiles.openfreemap.org/styles/liberty'
const FALLBACK_DARK = 'https://tiles.openfreemap.org/styles/dark'
export const NIGHT_BEFORE_SUNSET_MIN = 60
const ls = k => { try { return localStorage.getItem(k) } catch { return null } }

export function mapStyle(night = false) {
  return night ? (ls('m_map_style_dark') || FALLBACK_DARK) : (ls('m_map_style') || FALLBACK)
}
export function setMapStyle(url, dark) {
  try { if (url) localStorage.setItem('m_map_style', url); if (dark) localStorage.setItem('m_map_style_dark', dark) } catch { /* privé */ }
  sendMapHosts()
}

// Carte gardée dans le cellulaire (2026-12-17) : le service worker garde ce qui vient des serveurs de la carte
export function sendMapHosts(sw = navigator.serviceWorker?.controller) {
  try {
    const hosts = [...new Set([mapStyle(false), mapStyle(true)].map(u => new URL(u).host))]
    sw?.postMessage({ type: 'map-hosts', hosts })
  } catch { /* adresse invalide : les hôtes par défaut restent */ }
}

// Une fois par ouverture de l'app : combien de bouts de carte venaient du cellulaire et du réseau (vérification sur l'iPhone)
let statsSent = false
function reportTiles() {
  const sw = navigator.serviceWorker?.controller
  if (statsSent) return
  statsSent = true
  if (!sw || typeof MessageChannel === 'undefined') { mapDiag('tuiles', 'pas de service worker : rien gardé dans le cellulaire'); return }
  const ch = new MessageChannel()
  ch.port1.onmessage = e => mapDiag('tuiles', `${e.data.cell} du cellulaire, ${e.data.net} du réseau`)
  sw.postMessage({ type: 'map-stats' }, [ch.port2])
}

// Lever et coucher du soleil (algorithme de la NOAA, précis à la minute près) ; Date ou null (soleil de minuit / nuit polaire)
export function sunTimes(date, lat, lon) {
  const rad = Math.PI / 180
  const d0 = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())
  const jd = d0 / 86400000 + 2440587.5
  const n = Math.ceil(jd - 2451545.0 + 0.0008)      // jour entier (le jour julien commence à midi)
  const Js = n - lon / 360
  const M = (357.5291 + 0.98560028 * Js) % 360
  const C = 1.9148 * Math.sin(M * rad) + 0.02 * Math.sin(2 * M * rad) + 0.0003 * Math.sin(3 * M * rad)
  const L = (M + C + 180 + 102.9372) % 360
  const Jt = 2451545.0 + Js + 0.0053 * Math.sin(M * rad) - 0.0069 * Math.sin(2 * L * rad)
  const dec = Math.asin(Math.sin(L * rad) * Math.sin(23.4397 * rad))
  const cosH = (Math.sin(-0.833 * rad) - Math.sin(lat * rad) * Math.sin(dec)) / (Math.cos(lat * rad) * Math.cos(dec))
  if (cosH < -1 || cosH > 1) return { sunrise: null, sunset: null }
  const H = Math.acos(cosH) / rad / 360
  const toDate = j => new Date((j - 2440587.5) * 86400000)
  return { sunrise: toDate(Jt - H), sunset: toDate(Jt + H) }
}

export function isNight(pos, now = new Date()) {
  const lat = pos?.lat ?? 45.5, lon = pos?.lon ?? -73.57          // sans position : région de Montréal
  const { sunrise, sunset } = sunTimes(now, lat, lon)
  if (!sunrise || !sunset) return false
  return now < sunrise || now.getTime() >= sunset.getTime() - NIGHT_BEFORE_SUNSET_MIN * 60000
}

// Mode de la carte : automatique (vérifié chaque minute), ou forcé par le bouton jusqu'au prochain changement automatique
export function useNightMap(pos) {
  const [auto, setAuto] = useState(() => isNight(pos))
  const [forced, setForced] = useState(null)        // { night, autoWas }
  const lat = pos?.lat != null ? Math.round(pos.lat) : null, lon = pos?.lon != null ? Math.round(pos.lon) : null
  useEffect(() => {
    const f = () => setAuto(isNight(pos))
    f()
    const i = setInterval(f, 60000)
    return () => clearInterval(i)
  }, [lat, lon])
  const night = forced && forced.autoWas === auto ? forced.night : auto
  const toggle = () => setForced({ night: !night, autoWas: auto })
  return [night, toggle]
}

// Ce que la carte a vécu sur le téléphone (2026-12-17 : page grise sur l'iPhone de Philippe, introuvable sur l'ordinateur) :
// envoyé au journal du serveur (lignes « SIP <poste> app : event=carte … »), jamais bloquant.
export function mapDiag(event, reason) {
  try { mapi.post('/sip/diag', { events: [{ at: new Date().toISOString(), event: `carte ${event}`, reason: String(reason || '').slice(0, 300), online: navigator.onLine }] }).catch(() => {}) } catch { /* */ }
}

// Filet de sécurité : la carte (de nuit surtout) doit s'afficher en 8 s ; sinon la carte de jour est remise, et la
// raison est envoyée au serveur. Retourne une fonction à appeler au démontage.
export function guardStyle(map, night) {
  let shown = false
  let stats = null
  const ok = () => { shown = true; stats = setTimeout(reportTiles, 30000) }
  map.once('style.load', ok)
  const onErr = e => mapDiag('erreur', `${night ? 'nuit' : 'jour'} : ${e?.error?.message || e?.error || 'inconnue'}`)
  map.on('error', onErr)
  const t = setTimeout(() => {
    if (shown) return
    mapDiag('pas affichée en 8 s', night ? 'nuit -> carte de jour remise' : 'jour')
    if (night) { try { map.setStyle(mapStyle(false), { diff: false }) } catch (e) { mapDiag('erreur', e.message) } }
  }, 8000)
  return () => { clearTimeout(t); clearTimeout(stats); map.off('error', onErr) }
}
