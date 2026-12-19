// Navigation GPS intégrée (style Plans / Maps) : l'app reste ouverte, donc le suivi du kilométrage continue.
// Carte MapLibre (tuiles OpenFreeMap), itinéraire Valhalla auto-hébergé (instructions en français), voix (Web Speech),
// recalcul si on sort du trajet, heure d'arrivée, « Arrivé chez … », bouton Retour (départ ou bureau).
import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import mapi, { errMsg } from '../mapi'
import { currentTrace, currentTrip, holdScreen, lastPosition, setDestination, startTrip } from '../tracker'
import { km } from '../common'
import { arrow, bearing, distanceAlong, fmtDist, fmtDuration, locate } from '../navmath'
import { haversine } from '../km'
import { guardStyle, mapStyle, mapDiag, useNightMap } from './mapStyle'

const OFF_ROUTE_M = 50, ARRIVED_M = 40

function speak(text, muted) {
  if (muted || !text || !('speechSynthesis' in window)) return
  try {
    const u = new SpeechSynthesisUtterance(text)
    u.lang = 'fr-CA'
    const v = speechSynthesis.getVoices().find(x => /^fr[-_]CA/i.test(x.lang)) || speechSynthesis.getVoices().find(x => /^fr/i.test(x.lang))
    if (v) u.voice = v
    speechSynthesis.cancel()
    speechSynthesis.speak(u)
  } catch { /* voix indisponible */ }
}

// Appui long sur la carte (0,6 s sans bouger le doigt ; clic droit à l'ordinateur) : pendant le déplacement (NavMap) ET
// avant le départ (PlanMap, TASK-064.3).
function onLongPress(map, cb) {
  let pressT = null, pressAt = null
  const cancelPress = () => { clearTimeout(pressT); pressT = null }
  map.on('touchstart', e => {
    cancelPress()
    if (e.originalEvent.touches.length !== 1) return
    pressAt = e.point
    const ll = e.lngLat
    pressT = setTimeout(() => { pressT = null; try { navigator.vibrate?.(30) } catch { /* */ } cb(ll) }, 600)
  })
  map.on('touchmove', e => { if (pressT && pressAt && (Math.abs(e.point.x - pressAt.x) > 10 || Math.abs(e.point.y - pressAt.y) > 10)) cancelPress() })
  map.on('touchend', cancelPress)
  map.on('touchcancel', cancelPress)
  map.on('movestart', e => { if (e.originalEvent?.touches?.length > 1) cancelPress() })
  map.on('contextmenu', e => cb(e.lngLat))
}

// initialQ / notice : venu d'un ticket dont le client n'a pas d'adresse (recherche pré-remplie par son nom)
function DestinationSearch({ onPick, onCancel, initialQ = '', notice = null, near = null }) {
  const [q, setQ] = useState(initialQ)
  const [res, setRes] = useState([])
  const [err, setErr] = useState(null)
  // Seule la réponse du DERNIER texte s'affiche (TASK-064.3 : la dictée envoie ~10 recherches dans la même seconde ;
  // la réponse de « École » arrivait après celle de « École secondaire Daniel Johnson » et la remplaçait).
  const seq = useRef(0)
  useEffect(() => {
    const n = ++seq.current
    if (q.trim().length < 3) { setRes([]); return }
    const p = near || lastPosition()
    const t = setTimeout(() => mapi.get('/geo/search', { params: { q, lat: p?.lat, lon: p?.lon } })
      .then(r => { if (n === seq.current) { setRes(r.data.results); setErr(r.data.error) } })
      .catch(e => { if (n === seq.current) setErr(errMsg(e)) }), 250)
    return () => clearTimeout(t)
  }, [q])
  return (
    <div className="m-overlay" style={{ alignItems: 'flex-start', zIndex: 40 }}>
      <div className="m-sheet" style={{ borderRadius: '0 0 20px 20px', paddingTop: 'calc(env(safe-area-inset-top) + 12px)' }}>
        <input className="m-search" autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder="Adresse, commerce ou client" />
        {notice && <div className="m-warn">{notice}</div>}
        {err && <div className="m-warn">{err}</div>}
        {res.map((r, i) => (
          <div key={i} className="m-row" onClick={() => onPick(r)}>
            <span>{r.source === 'client' ? '🏢' : '📍'}</span>
            <div className="m-grow"><div className="t">{r.label}</div><div className="s">{r.detail}</div></div>
          </div>
        ))}
        <button className="m-btn sec" style={{ marginTop: 10 }} onClick={onCancel}>Fermer</button>
      </div>
    </div>
  )
}

const traceLine = pts => (pts.length > 1 ? { type: 'Feature', geometry: { type: 'LineString', coordinates: pts } } : { type: 'FeatureCollection', features: [] })

function NavMap({ s, onStop }) {
  const nav = useNavigate()
  const el = useRef(null)
  const mapRef = useRef(null)
  const meRef = useRef(null)
  const [pos, setPos] = useState(lastPosition())
  const [route, setRoute] = useState(null)
  const [dest, setDest] = useState(null)        // { lat, lon, label }
  const [err, setErr] = useState(null)
  const [muted, setMuted] = useState(() => { try { return localStorage.getItem('m_nav_muted') === '1' } catch { return false } })
  const [headingUp, setHeadingUp] = useState(true)
  const [follow, setFollow] = useState(true)
  const find = useLocation().state?.find          // ticket sans adresse (TicketView)
  const [searching, setSearching] = useState(!!find)
  const [apps, setApps] = useState(false)          // choix Google Maps / Plans / Waze
  const [arrived, setArrived] = useState(false)
  const [loading, setLoading] = useState(false)
  const st = useRef({ hint: 0, off: 0, lastReroute: 0, spoken: {}, heading: 0, lastP: null })
  const [picked, setPicked] = useState(null)      // appui long : { lat, lon, label, detail, busy }
  const pinRef = useRef(null)
  const trip = currentTrip()
  const [night, toggleNight] = useNightMap(pos)
  const routeLine = useRef(null)                  // itinéraire en cours : remis après un changement de carte jour/nuit
  const styleNight = useRef(night)
  const guardRef = useRef(null)

  // carte
  useEffect(() => {
    const map = new maplibregl.Map({ container: el.current, style: mapStyle(styleNight.current), center: pos ? [pos.lon, pos.lat] : [-73.57, 45.5],
      zoom: pos ? 16 : 9, attributionControl: { compact: true } })
    let unguard = guardStyle(map, styleNight.current)
    guardRef.current = g => { unguard(); unguard = g || (() => {}) }
    map.on('dragstart', () => setFollow(false))
    // Appui long (Philippe 2026-12-11 : « en appuyant longtemps, ça me choisit l'adresse où j'ai appuyé ; un autre appui
    // déplace l'épingle ») : 0,6 s sans bouger le doigt ; clic droit à l'ordinateur. « Y aller » confirme (pas de
    // changement de route sur un appui accidentel en conduisant).
    onLongPress(map, ll => dropPin(ll))
    // « style.load » : au chargement ET après chaque changement jour/nuit (setStyle efface nos couches)
    map.on('style.load', () => {
      // Chemin à faire (vers la destination) : bleu clair pointillé ; chemin déjà fait : ligne bleue pleine, par-dessus
      map.addSource('route', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } })
      map.addLayer({ id: 'route-casing', type: 'line', source: 'route', paint: { 'line-color': '#FFFFFF', 'line-width': 10, 'line-opacity': 0.85 }, layout: { 'line-cap': 'round', 'line-join': 'round' } })
      map.addLayer({ id: 'route', type: 'line', source: 'route', paint: { 'line-color': '#5AA9F0', 'line-width': 6, 'line-dasharray': [1.6, 1.1] }, layout: { 'line-cap': 'round', 'line-join': 'round' } })
      map.addSource('trace', { type: 'geojson', data: traceLine(currentTrace()) })
      map.addLayer({ id: 'trace-casing', type: 'line', source: 'trace', paint: { 'line-color': '#FFFFFF', 'line-width': 10 }, layout: { 'line-cap': 'round', 'line-join': 'round' } })
      map.addLayer({ id: 'trace', type: 'line', source: 'trace', paint: { 'line-color': '#0B63E5', 'line-width': 6 }, layout: { 'line-cap': 'round', 'line-join': 'round' } })
      if (routeLine.current) map.getSource('route').setData(routeLine.current)
    })
    const dot = document.createElement('div')
    dot.style.cssText = 'width:26px;height:26px;border-radius:50%;background:#0066CC;border:4px solid #fff;box-shadow:0 0 0 2px rgba(0,102,204,.35),0 2px 6px rgba(0,0,0,.4);position:relative'
    dot.innerHTML = '<div style="position:absolute;left:50%;top:-12px;transform:translateX(-50%);width:0;height:0;border-left:7px solid transparent;border-right:7px solid transparent;border-bottom:11px solid #0066CC"></div>'
    meRef.current = new maplibregl.Marker({ element: dot, rotationAlignment: 'map' })
    mapRef.current = map
    return () => { guardRef.current?.(null); map.remove(); mapRef.current = null }
  }, [])

  // carte de nuit / de jour : changée sur place, sans recharger la page
  useEffect(() => {
    if (styleNight.current === night || !mapRef.current) return
    styleNight.current = night
    try { mapRef.current.setStyle(mapStyle(night), { diff: false }); guardRef.current?.(guardStyle(mapRef.current, night)) }
    catch (e) { mapDiag('erreur', e.message) }
  }, [night])

  function dropPin(ll) {
    const map = mapRef.current
    if (!map) return
    setFollow(false)
    if (!pinRef.current) pinRef.current = new maplibregl.Marker({ color: '#DC2626' })
    pinRef.current.setLngLat(ll).addTo(map)
    const p = { lat: ll.lat, lon: ll.lng }
    setPicked({ ...p, label: 'Recherche de l\'adresse…', detail: '', busy: true })
    mapi.get('/geo/reverse', { params: p })
      .then(r => setPicked(cur => cur && cur.lat === p.lat && cur.lon === p.lon ? { ...r.data, busy: false } : cur))
      .catch(() => setPicked(cur => cur && cur.lat === p.lat && cur.lon === p.lon
        ? { ...p, label: 'Endroit choisi sur la carte', detail: 'Adresse introuvable (réseau ?)', busy: false } : cur))
  }
  function clearPin() { pinRef.current?.remove(); setPicked(null) }
  async function goPicked() {
    const p = picked
    clearPin()
    await pickDest({ label: p.label, detail: p.detail && !/^-?\d/.test(p.detail) ? p.detail : '', lat: p.lat, lon: p.lon })
  }

  // positions brutes du GPS (le déplacement doit être en cours : jamais de GPS hors déplacement)
  useEffect(() => {
    const f = e => setPos(e.detail)
    window.addEventListener('m-position', f)
    const g = e => mapRef.current?.getSource('trace')?.setData(traceLine(e.detail))      // ligne bleue du chemin fait
    window.addEventListener('m-trace', g)
    return () => { window.removeEventListener('m-position', f); window.removeEventListener('m-trace', g) }
  }, [])

  // destination : celle du déplacement (géocodée si besoin)
  useEffect(() => {
    if (!trip || dest) return
    if (trip.dest_lat != null) { setDest({ lat: trip.dest_lat, lon: trip.dest_lon, label: trip.company_name || trip.dest_label }); return }
    if (trip.dest_label) {
      mapi.post('/geo/geocode', { address: trip.dest_label }).then(r => {
        setDest({ lat: r.data.lat, lon: r.data.lon, label: trip.company_name || trip.dest_label })
        setDestination({ dest_lat: r.data.lat, dest_lon: r.data.lon })
      }).catch(e => setErr(`Adresse introuvable sur la carte (${errMsg(e)}) : cherche-la ci-dessous.`))
    }
  }, [trip?.ref, trip?.dest_label])

  async function computeRoute(from, to, heading = null) {
    setLoading(true)
    try {
      const { data } = await mapi.post('/geo/route', { from_lat: from.lat, from_lon: from.lon, to_lat: to.lat, to_lon: to.lon, heading })
      st.current.hint = 0; st.current.off = 0; st.current.spoken = {}
      setRoute(data); setErr(null); setArrived(false)
      const map = mapRef.current
      const src = map?.getSource('route')
      const line = { type: 'Feature', geometry: { type: 'LineString', coordinates: data.shape.map(([a, b]) => [b, a]) } }
      routeLine.current = line
      if (src) src.setData(line)
      if (data.maneuvers[0]) speak(data.maneuvers[0].verbal || data.maneuvers[0].instruction, muted)
    } catch (e) {
      setErr(e.response?.status === 503 ? `Itinéraire indisponible : ${errMsg(e)}` : errMsg(e))
    } finally { setLoading(false) }
  }

  // premier itinéraire dès qu'on a la position et la destination
  useEffect(() => {
    if (dest && pos && !route && !loading) computeRoute(pos, dest)
  }, [dest, !!pos])

  // à chaque position : carte, manœuvre, voix, sortie du trajet, arrivée
  const view = useRef({})
  useEffect(() => {
    const map = mapRef.current
    if (!pos || !map) return
    const S = st.current
    if (S.lastP && haversine(S.lastP, pos) > 3) S.heading = pos.heading != null && pos.speed > 1 ? pos.heading : bearing(S.lastP, pos)
    S.lastP = pos
    meRef.current.setLngLat([pos.lon, pos.lat]).setRotation(S.heading).addTo(map)
    if (follow) map.easeTo({ center: [pos.lon, pos.lat], bearing: headingUp ? S.heading : 0, pitch: headingUp ? 45 : 0, zoom: Math.max(map.getZoom(), 15.5), duration: 800 })
    if (!route || arrived) return
    const loc = locate(route.shape, pos, S.hint)
    S.hint = loc.index
    // arrivée
    if (dest && (haversine(pos, dest) < ARRIVED_M || loc.remainingM < 25)) {
      setArrived(true)
      speak(`Vous êtes arrivé${dest.label ? ` chez ${dest.label}` : ''}`, muted)
      return
    }
    // sortie du trajet : 3 positions de suite à plus de 50 m (précision correcte), recalcul au plus aux 10 s
    if (loc.offRouteM > OFF_ROUTE_M && (pos.acc == null || pos.acc < 40)) S.off++
    else S.off = 0
    if (S.off >= 3 && Date.now() - S.lastReroute > 10000 && dest) {
      S.lastReroute = Date.now(); S.off = 0
      speak('Recalcul de l\'itinéraire', muted)
      // sens de marche : le nouveau chemin continue vers l'avant (sinon demi-tour → encore hors trajet, TASK-064.3)
      computeRoute(pos, dest, S.lastP ? S.heading : null)
      return
    }
    // prochaine manœuvre
    const mi = route.maneuvers.findIndex(m => m.begin_index > loc.index)
    const next = mi >= 0 ? route.maneuvers[mi] : route.maneuvers[route.maneuvers.length - 1]
    const after = mi >= 0 ? route.maneuvers[mi + 1] : null
    const dNext = mi >= 0 ? distanceAlong(route.shape, loc, next.begin_index) : loc.remainingM
    const key = mi
    if (dNext < 450 && dNext > 250 && !S.spoken[`${key}-far`]) { S.spoken[`${key}-far`] = 1; speak(`Dans ${fmtDist(dNext)}, ${next.verbal || next.instruction}`, muted) }
    if (dNext < 60 && !S.spoken[`${key}-near`]) { S.spoken[`${key}-near`] = 1; speak(next.verbal || next.instruction, muted) }
    const remS = route.distance_m ? route.time_s * (loc.remainingM / route.distance_m) : 0
    view.current = { next, after, dNext, remM: loc.remainingM, remS }
  }, [pos, route, follow, headingUp])

  useEffect(() => { try { localStorage.setItem('m_nav_muted', muted ? '1' : '0') } catch { /* privé */ } if (muted) try { speechSynthesis.cancel() } catch { /* */ } }, [muted])

  async function pickDest(r) {
    setSearching(false)
    let d = r
    if (r.lat == null) {
      try { const g = await mapi.post('/geo/geocode', { address: r.detail }); d = { ...r, lat: g.data.lat, lon: g.data.lon } }
      catch (e) { setErr(errMsg(e)); return }
    }
    const nd = { lat: d.lat, lon: d.lon, label: d.label }
    if (!currentTrip()) await startTrip({ kind: d.company_id ? 'client' : 'rapide', company_id: d.company_id || null, company_name: d.source === 'client' ? d.label : null,
      dest_label: `${d.label}${d.detail ? `, ${d.detail}` : ''}`, dest_unit: d.unit || null, dest_lat: d.lat, dest_lon: d.lon })
    else await setDestination({ dest_label: `${d.label}${d.detail ? `, ${d.detail}` : ''}`, dest_unit: d.unit || null, dest_lat: d.lat, dest_lon: d.lon })
    setDest(nd); setRoute(null); setArrived(false); setFollow(true)
  }

  async function goBack() {
    const t = currentTrip()
    let target = null
    if (t?.start_lat != null) target = { lat: t.start_lat, lon: t.start_lon, label: 'point de départ' }
    try {
      const sres = await mapi.get('/settings')
      if (sres.data.office_address) {
        const useOffice = !target || window.confirm('Retour au bureau ? (Annuler = retour au point de départ)')
        if (useOffice) {
          const g = await mapi.post('/geo/geocode', { address: sres.data.office_address })
          target = { lat: g.data.lat, lon: g.data.lon, label: 'bureau' }
        }
      }
    } catch { /* hors ligne : point de départ */ }
    if (!target) { setErr('Aucun point de départ ni adresse du bureau (Paramètres)'); return }
    await setDestination({ dest_label: target.label === 'bureau' ? 'Bureau' : 'Retour au point de départ', dest_unit: null, dest_lat: target.lat, dest_lon: target.lon })
    setDest(target); setRoute(null); setArrived(false); setFollow(true)
  }

  const v = view.current
  const etaS = v.remS || route?.time_s            // avant la 1re position sur l'itinéraire : durée totale
  const eta = etaS ? new Date(Date.now() + etaS * 1000).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' }) : null
  return (
    <div className={`m-map ${night ? 'm-night' : ''}`}>
      <div ref={el} style={{ position: 'absolute', inset: 0 }} />
      {route && !arrived && v.next && (
        <div className="m-nav-top">
          <div className="big"><div className="arrow">{arrow(v.next.type)}</div>
            <div style={{ minWidth: 0 }}><div className="dist">{fmtDist(v.dNext)}</div><div className="instr">{v.next.instruction}</div></div></div>
          {v.after && <div className="next">Ensuite : {arrow(v.after.type)} {v.after.instruction}</div>}
        </div>
      )}
      {arrived && (
        <div className="m-nav-top" style={{ background: '#1E9E57' }}>
          <div className="instr" style={{ fontSize: 20 }}>🏁 Arrivé{dest?.label ? ` chez ${dest.label}` : ''}</div>
          {trip.dest_unit && <div className="instr" style={{ fontSize: 22 }}>🚪 {trip.dest_unit}</div>}
          <div className="next">Le déplacement reste ouvert pour le retour.</div>
        </div>
      )}
      {!route && (
        <div className="m-nav-top">
          <div className="instr">{loading ? 'Calcul de l\'itinéraire…' : !pos ? 'En attente de la position GPS…' : dest ? '' : 'Aucune destination : le kilométrage est suivi quand même.'}</div>
          {err && <div className="next" style={{ color: '#FFD08A' }}>{err}</div>}
        </div>
      )}
      {route && err && !arrived && <div className="m-nav-top" style={{ top: 'auto', bottom: 170, background: '#7A2E00' }}><div className="next" style={{ border: 0, margin: 0, padding: 0 }}>{err}</div></div>}
      <div className="m-nav-side" style={{ top: 'calc(env(safe-area-inset-top) + 150px)' }}>
        <button className="m-fab" onClick={() => nav('/m')} title="Accueil" aria-label="Accueil">🏠</button>
        <button className={`m-fab ${headingUp ? 'on' : ''}`} onClick={() => { setHeadingUp(!headingUp); setFollow(true) }} title="Sens de la route / nord en haut">{headingUp ? '🧭' : 'N'}</button>
        <button className="m-fab" onClick={() => setMuted(!muted)} title="Voix">{muted ? '🔇' : '🔊'}</button>
        <button className={`m-fab ${follow ? 'on' : ''}`} onClick={() => setFollow(true)} title="Suivre ma position">◎</button>
        <button className="m-fab" onClick={() => setSearching(true)} title="Destination">🔍</button>
        <button className="m-fab" onClick={toggleNight} title={night ? 'Carte de jour' : 'Carte de nuit'}>{night ? '☀️' : '🌙'}</button>
      </div>
      <div className="m-nav-bottom">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            {route && !arrived ? <><b style={{ fontSize: 22 }}>{eta}</b> <span className="m-muted">· {fmtDuration(v.remS || route.time_s)} · {fmtDist(v.remM ?? route.distance_m)}</span></>
              : <b>{dest?.label || trip.company_name || 'Déplacement'}</b>}
            <div className="m-muted" style={{ fontSize: 14, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
              Parcouru : {km(s?.km)}{dest?.label && route && !arrived ? ` · vers ${dest.label}` : ''}</div>
            {/* suite / bureau / local du client : jamais envoyée à la carte, montrée ici pour savoir à quelle porte aller (TASK-064.6) */}
            {trip.dest_unit && !arrived && <div style={{ fontSize: 17, fontWeight: 700, marginTop: 2 }}>🚪 {trip.dest_unit}</div>}
            {route?.has_toll && !arrived && <div style={{ fontSize: 15, fontWeight: 700, color: '#D97706', marginTop: 2 }}>⚠ Ce trajet passe par un péage</div>}
          </div>
          {/* Option de secours (détours, D30) : Google Maps, Plans ou Waze guide en arrière-plan ; au retour ici, le trou de
              suivi est bouché par l'itinéraire de Valhalla et marqué « estimé ». Chaque lien ouvre l'app si elle est installée. */}
          {dest && !arrived && (
            <button className="m-chip" style={{ flexShrink: 0, padding: '8px 10px', color: 'var(--m-blue)', border: 0, font: 'inherit', fontSize: 14, fontWeight: 700 }}
              onClick={() => setApps(true)}>Autre app ↗</button>
          )}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8 }}>
          <button className="m-btn sec small" style={{ width: '100%' }} onClick={() => nav(-1)}>Fermer</button>
          <button className="m-btn sec small" style={{ width: '100%' }} onClick={goBack}>Retour</button>
          <button className="m-btn red small" style={{ width: '100%' }} onClick={onStop}>Arrêter</button>
        </div>
      </div>
      {picked && (
        <div className="m-nav-top" style={{ top: 'auto', bottom: 170, zIndex: 3 }}>
          <div className="instr" style={{ fontSize: 17 }}>📍 {picked.label}</div>
          {picked.detail && <div className="next" style={{ border: 0, marginTop: 2, paddingTop: 0 }}>{picked.detail}</div>}
          <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 8, marginTop: 10 }}>
            <button className="m-btn small" style={{ width: '100%' }} disabled={picked.busy} onClick={goPicked}>Y aller</button>
            <button className="m-btn sec small" style={{ width: '100%' }} onClick={clearPin}>Annuler</button>
          </div>
        </div>
      )}
      {searching && <DestinationSearch onPick={pickDest} onCancel={() => setSearching(false)} initialQ={find?.q} notice={find?.notice} />}
      {apps && dest && (
        <div className="m-overlay" style={{ zIndex: 40 }}>
          <div className="m-sheet">
            <h2>Ouvrir l'itinéraire dans</h2>
            <p className="m-muted" style={{ marginTop: 0, fontSize: 15 }}>Le déplacement reste ouvert ici. Reviens dans l'app à l'arrivée : la partie faite
              dans l'autre app sera comptée par la route la plus courte (« estimé »).</p>
            {[['Google Maps', `https://www.google.com/maps/dir/?api=1&destination=${dest.lat},${dest.lon}&travelmode=driving`],
              ['Plans (Apple)', `https://maps.apple.com/?daddr=${dest.lat},${dest.lon}&dirflg=d`],
              ['Waze', `https://waze.com/ul?ll=${dest.lat},${dest.lon}&navigate=yes`]].map(([label, href]) => (
              <a key={label} className="m-btn sec" style={{ marginBottom: 8 }} href={href} target="_blank" rel="noreferrer" onClick={() => setApps(false)}>{label}</a>
            ))}
            <button className="m-btn" style={{ marginTop: 4 }} onClick={() => setApps(false)}>Rester sur la carte</button>
          </div>
        </div>
      )}
    </div>
  )
}

// Sans déplacement en cours (Philippe 2026-12-16 : « je veux voir la map avec la loupe pour marquer l'adresse… en bas
// le déplacement rapide qui, quand je marque une adresse, devient se déplacer à cette adresse ; je veux l'avoir sur la
// map pour m'assurer qu'on est à la bonne place »). Pas de suivi GPS (Loi 25) : la position est lue UNE fois, jamais
// gardée (seulement passée à la recherche d'adresses), pour centrer la carte et classer les adresses proposées (accord de Philippe, même jour).
// Le déplacement ne démarre qu'au bouton du bas.
function PlanMap() {
  const nav = useNavigate()
  const find = useLocation().state?.find          // ticket sans adresse : le déplacement garde le lien au ticket
  const el = useRef(null)
  const mapRef = useRef(null)
  const pinRef = useRef(null)
  const meRef = useRef(null)
  const [here, setHere] = useState(null)          // { lat, lon } lue une seule fois
  const [searching, setSearching] = useState(!!find)
  const [dest, setDest] = useState(null)          // { lat, lon, label, detail, company_id, source }
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [night, toggleNight] = useNightMap(here)
  const styleNight = useRef(night)
  const guardRef = useRef(null)

  useEffect(() => {
    if (styleNight.current === night || !mapRef.current) return
    styleNight.current = night
    try { mapRef.current.setStyle(mapStyle(night), { diff: false }); guardRef.current?.(guardStyle(mapRef.current, night)) }
    catch (e) { mapDiag('erreur', e.message) }
  }, [night])

  useEffect(() => {
    const map = new maplibregl.Map({ container: el.current, style: mapStyle(styleNight.current), center: [-73.57, 45.5], zoom: 9, attributionControl: { compact: true } })
    mapRef.current = map
    let unguard = guardStyle(map, styleNight.current)
    guardRef.current = g => { unguard(); unguard = g || (() => {}) }
    // punaise avant le départ (Philippe 2026-12-17) : l'endroit touché devient la destination ; un autre appui la déplace
    onLongPress(map, ll => dropPin(ll))
    navigator.geolocation?.getCurrentPosition(p => {
      const h = { lat: p.coords.latitude, lon: p.coords.longitude }
      setHere(h)
      if (!mapRef.current) return
      const dot = document.createElement('div')
      dot.style.cssText = 'width:22px;height:22px;border-radius:50%;background:#0066CC;border:4px solid #fff;box-shadow:0 0 0 2px rgba(0,102,204,.35),0 2px 6px rgba(0,0,0,.4)'
      meRef.current = new maplibregl.Marker({ element: dot }).setLngLat([h.lon, h.lat]).addTo(map)
      if (!pinRef.current) map.jumpTo({ center: [h.lon, h.lat], zoom: 14 })
    }, () => {}, { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 })
    return () => { guardRef.current?.(null); map.remove(); mapRef.current = null }
  }, [])

  async function pick(r) {
    setSearching(false); setErr(null)
    let d = r
    if (r.lat == null) {
      try { const g = await mapi.post('/geo/geocode', { address: r.detail }); d = { ...r, lat: g.data.lat, lon: g.data.lon } }
      catch (e) { setErr(errMsg(e)); return }
    }
    setDest(d)
    const map = mapRef.current
    if (!map) return
    if (!pinRef.current) pinRef.current = new maplibregl.Marker({ color: '#DC2626' })
    pinRef.current.setLngLat([d.lon, d.lat]).addTo(map)
    map.flyTo({ center: [d.lon, d.lat], zoom: 16, duration: 800 })
  }
  // Le point touché reste la destination ; l'adresse trouvée autour sert seulement de nom.
  function dropPin(ll) {
    const map = mapRef.current
    if (!map) return
    setErr(null)
    if (!pinRef.current) pinRef.current = new maplibregl.Marker({ color: '#DC2626' })
    pinRef.current.setLngLat(ll).addTo(map)
    const p = { lat: ll.lat, lon: ll.lng }
    setDest({ ...p, label: 'Recherche de l\'adresse…', detail: '', source: 'pin', pending: true })
    mapi.get('/geo/reverse', { params: p })
      .then(r => setDest(cur => cur && cur.lat === p.lat && cur.lon === p.lon
        ? { ...p, label: r.data.label, detail: r.data.detail && !/^-?\d/.test(r.data.detail) ? r.data.detail : '', source: 'pin' } : cur))
      .catch(() => setDest(cur => cur && cur.lat === p.lat && cur.lon === p.lon
        ? { ...p, label: 'Endroit choisi sur la carte', detail: '', source: 'pin' } : cur))
  }
  function clearDest() { pinRef.current?.remove(); pinRef.current = null; setDest(null); if (here) mapRef.current?.flyTo({ center: [here.lon, here.lat], zoom: 14 }) }

  async function go() {
    setBusy(true); setErr(null)
    try {
      if (!dest) await startTrip(find?.link || { kind: 'rapide' })
      else {
        const link = find?.link || { kind: dest.company_id ? 'client' : 'rapide', company_id: dest.company_id || null, company_name: dest.source === 'client' ? dest.label : null }
        await startTrip({ ...link, dest_label: `${dest.label}${dest.detail ? `, ${dest.detail}` : ''}`, dest_unit: dest.unit || null, dest_lat: dest.lat, dest_lon: dest.lon })
      }
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  return (
    <div className={`m-map ${night ? 'm-night' : ''}`}>
      <div ref={el} style={{ position: 'absolute', inset: 0 }} />
      <div className="m-nav-top" style={{ background: 'var(--m-card)', color: 'var(--m-text)', padding: 8, display: 'flex', gap: 8, alignItems: 'center' }}>
        <button className="m-fab" style={{ flexShrink: 0 }} onClick={() => nav('/m')} title="Accueil" aria-label="Accueil">🏠</button>
        <div className="m-search" role="button" onClick={() => setSearching(true)}
          style={{ flex: 1, minWidth: 0, margin: 0, cursor: 'text', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', color: dest ? 'var(--m-text)' : 'var(--m-muted)' }}>
          🔍 {dest ? dest.label : 'Rechercher une adresse'}</div>
        <button className="m-fab" style={{ flexShrink: 0 }} onClick={toggleNight} title={night ? 'Carte de jour' : 'Carte de nuit'}>{night ? '☀️' : '🌙'}</button>
      </div>
      <div className="m-nav-bottom">
        {err && <div className="m-err" style={{ marginBottom: 8 }}>{err}</div>}
        {dest && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <b>📍 {dest.label}</b>
              {dest.detail && <div className="m-muted" style={{ fontSize: 14, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{dest.detail}</div>}
            </div>
            <button className="m-btn sec small" style={{ width: 'auto', flexShrink: 0 }} onClick={clearDest} aria-label="Enlever la destination">✕</button>
          </div>
        )}
        <button className={`m-btn ${dest ? '' : 'green'}`} disabled={busy || dest?.pending} onClick={go}>
          🚗 {dest ? 'Se déplacer à cette adresse' : 'Déplacement rapide (sans destination)'}</button>
      </div>
      {searching && <DestinationSearch onPick={pick} onCancel={() => setSearching(false)} initialQ={find?.q} notice={find?.notice} near={here} />}
    </div>
  )
}

export default function Navigation(props) {
  const t = props.s?.trip || currentTrip()
  useEffect(() => { holdScreen(true); return () => holdScreen(false) }, [])
  return t ? <NavMap key={t.ref} {...props} /> : <PlanMap />
}
