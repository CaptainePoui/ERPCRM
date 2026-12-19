// App mobile Simple IP (TASK-064) : PWA installable sous /m, pour Philippe et ses employés.
// Mise en page propre (pas la barre latérale du web), connexion par les comptes ERPCRM existants.
import { Suspense, lazy, useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import './mobile.css'
import mapi, { getUser, isLoggedIn, logout } from './mapi'
import { initTracker, subscribe, clearInterruption, currentTrip, gpsPermission, askGps, GPS_DENIED } from './tracker'
import { canSms, elapsed, hhmm, km, setCanSms, useTick } from './common'
import Login from './pages/Login'
import Home from './pages/Home'
import Clients from './pages/Clients'
import { CompanyView, ContactView } from './pages/ClientViews'
import Tickets from './pages/Tickets'
import TicketView from './pages/TicketView'
import Receipt from './pages/Receipt'
import Expenses, { ExpenseView } from './pages/Expenses'
import Texts, { TextThread } from './pages/Texts'         // TASK-064.2 : textos dans l'app
import { MyVehicle } from './pages/Vehicles'   // D34 : véhicules de compagnie
import { PhoneLayer, PhonePage, usePhone } from './PhoneUI'      // TASK-064 point 2 : poste SIP ; derniers appels dans la page Téléphone (TASK-064.2)
import Privacy from './pages/Privacy'
import StopTrip from './pages/StopTrip'
import { mapDiag, sendMapHosts, setMapStyle } from './pages/mapStyle'

// Erreurs du téléphone envoyées au journal du serveur (2026-12-17 : page grise sur iPhone, introuvable sur l'ordinateur)
if (typeof window !== 'undefined' && !window.__mErrHook) {
  window.__mErrHook = true
  window.addEventListener('error', e => mapDiag('erreur page', `${e.message} @ ${(e.filename || '').split('/').pop()}:${e.lineno}`))
  window.addEventListener('unhandledrejection', e => mapDiag('erreur promesse', e.reason?.message || e.reason))
}

const Navigation = lazy(() => import('./pages/Navigation'))

function useHeadForPwa() {
  useEffect(() => {
    const added = []
    const add = (tag, attrs) => {
      const el = document.createElement(tag)
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v))
      document.head.appendChild(el)
      added.push(el)
    }
    add('link', { rel: 'manifest', href: '/m/manifest.webmanifest' })
    add('link', { rel: 'apple-touch-icon', href: '/m/apple-touch-icon.png' })
    add('meta', { name: 'theme-color', content: '#0066CC' })
    add('meta', { name: 'apple-mobile-web-app-capable', content: 'yes' })
    add('meta', { name: 'mobile-web-app-capable', content: 'yes' })
    add('meta', { name: 'apple-mobile-web-app-title', content: 'Simple IP' })
    add('meta', { name: 'apple-mobile-web-app-status-bar-style', content: 'default' })
    const vp = document.querySelector('meta[name=viewport]')
    const oldVp = vp?.getAttribute('content')
    vp?.setAttribute('content', 'width=device-width, initial-scale=1, viewport-fit=cover')
    const oldTitle = document.title
    document.title = 'Simple IP'
    document.documentElement.lang = 'fr-CA'
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/m/sw.js', { scope: '/m/' }).then(reg => {
        reg.update().catch(() => {})
        const send = () => {
          const urls = performance.getEntriesByType('resource').map(e => e.name).filter(u => u.includes('/assets/'))
          ;(reg.active || reg.waiting || reg.installing)?.postMessage({ type: 'cache-urls', urls })
        }
        if (reg.active) send(); else navigator.serviceWorker.ready.then(send)
        navigator.serviceWorker.ready.then(r => sendMapHosts(r.active))
      }).catch(() => {})
    }
    // Mises à jour sans réinstaller : la page s'ouvre avec sa copie et le réseau la met à jour pour la fois suivante ; une app
    // restée ouverte en mémoire se recharge au retour après 30 min, jamais pendant un déplacement (suivi GPS en cours).
    let hiddenSince = null
    const onVis = () => {
      if (document.visibilityState === 'hidden') { hiddenSince = Date.now(); return }
      if (hiddenSince && Date.now() - hiddenSince > 30 * 60 * 1000 && navigator.onLine && !currentTrip()) location.reload()
      hiddenSince = null
    }
    document.addEventListener('visibilitychange', onVis)
    added.push({ remove: () => document.removeEventListener('visibilitychange', onVis) })
    return () => { added.forEach(el => el.remove()); if (oldVp) vp?.setAttribute('content', oldVp); document.title = oldTitle }
  }, [])
}

function SyncBadge({ s }) {
  if (!s.online) return <span className="m-sync off">Hors ligne{s.pending ? ` · ${s.pending} en attente` : ''}</span>
  if (s.pending) return <span className="m-sync m-pulse">⟳ {s.pending} en attente de synchronisation</span>
  return null
}

function TripBanner({ s, onStop }) {
  const nav = useNavigate()
  useTick(1000)
  if (!s.trip) return null
  const t = s.trip
  return (
    <div className="m-banner">
      <div className="m-grow" onClick={() => nav('/m/nav')} role="button">
        <b>{km(s.km)}</b> · {elapsed(t.started_at)}
        <small>{t.company_name || t.dest_label || 'Déplacement rapide'}{t.ticket_label ? ` · ${t.ticket_label}` : ''}{s.tracking ? '' : ' · GPS en pause'}</small>
      </div>
      <button className="m-btn red small" onClick={onStop}>Arrêter</button>
    </div>
  )
}

function Menu({ user, vehicle, sms, onClose, onLogout }) {
  // TASK-064.2 (Philippe 2026-12-17) : « Aide à l'installation » retirée au complet ; « Derniers appels » seulement dans la
  // page Téléphone (ouvrable pendant un appel) ; « Textos » si le privilège Courriels le permet (comme dans l'ERP)
  const items = [
    ['/m', '🏠', 'Accueil'], ['/m/clients', '👥', 'Clients'], ['/m/tickets', '🎫', 'Tickets'], ['/m/telephone', '☎️', 'Téléphone'],
    ...(sms ? [['/m/textos', '💬', 'Textos']] : []),
    ['/m/depenses', '💵', 'Mes dépenses'], ['/m/recu', '🧾', 'Reçu'],
  ]
  if (vehicle) items.push(['/m/vehicule', '🚚', 'Mon véhicule'])                       // D34
  // Véhicules de compagnie : réglés dans ERPCRM, fiche de l'employé (Philippe 2026-12-11), plus dans le menu de l'app
  // TASK-064.1 (Philippe 2026-12-17) : plus aucun menu d'administration dans l'app ; « Dépenses des employés » et
  // « Paramètres » sont dans l'ERP (Employés › Réglages de l'app, fiche de l'employé › Dépenses de l'app)
  return (
    <div className="m-menu">
      <nav>
        <div style={{ padding: '0 12px 12px', borderBottom: '1px solid var(--m-line)', marginBottom: 8 }}>
          <b>{user?.full_name}</b><div className="m-muted" style={{ fontSize: 14 }}>{user?.is_admin ? 'Administrateur' : 'Employé'}</div>
        </div>
        {items.map(([to, ic, label]) => (
          <NavLink key={to} to={to} end={to === '/m'} onClick={onClose}><span>{ic}</span>{label}</NavLink>
        ))}
        <button className="m-link" onClick={onLogout}><span>🚪</span>Déconnexion</button>
      </nav>
      <div className="m-shade" onClick={onClose} />
    </div>
  )
}

// Comment activer la position pour l'app (iPhone : Safari ; Android : Chrome)
function GpsHelp({ onOk, floating }) {
  const [msg, setMsg] = useState(null)
  const ios = /iPhone|iPad/.test(navigator.userAgent)
  async function retry() {
    const r = await askGps()
    if (r === 'granted') onOk(); else setMsg(r === 'denied' ? 'Toujours refusé : fais les étapes ci-dessus, puis reviens dans l\'app.' : 'Position pas encore trouvée, réessaie dehors ou dans quelques secondes.')
  }
  return (
    <div className="m-card" style={{ ...(floating ? { position: 'fixed', left: 0, right: 0, top: 'calc(env(safe-area-inset-top) + 8px)', maxHeight: '80vh', overflow: 'auto' } : { position: 'relative' }),
      zIndex: 90, margin: 8, border: '2px solid var(--m-red, #DC2626)' }}>
      <b>📍 Le GPS est bloqué pour l'app</b>
      <div className="m-muted" style={{ fontSize: 15, margin: '6px 0' }}>Sans lui, les kilomètres ne sont pas calculés. Pour l'activer :</div>
      {ios ? <ol style={{ margin: '0 0 8px', paddingLeft: 20, fontSize: 15, lineHeight: 1.5 }}>
        <li>Réglages › <b>Confidentialité et sécurité</b> › <b>Service de localisation</b> : activé ; plus bas, <b>Sites web Safari</b> : « Lors de l'utilisation de l'app » et <b>Position exacte</b> activée.</li>
        <li>Réglages › <b>Apps</b> › <b>Safari</b> › <b>Localisation</b> : « Demander » ou « Autoriser ».</li>
        <li>Reviens ici et appuie sur « Réessayer » : réponds <b>Autoriser</b>.</li>
      </ol> : <ol style={{ margin: '0 0 8px', paddingLeft: 20, fontSize: 15, lineHeight: 1.5 }}>
        <li>Paramètres › <b>Position</b> : activée ; Chrome : « Autoriser seulement si l'app est en cours d'utilisation ».</li>
        <li>Dans Chrome, 🔒 à côté de l'adresse › Autorisations › <b>Position</b> : Autoriser.</li>
        <li>Reviens ici et appuie sur « Réessayer ».</li>
      </ol>}
      {msg && <div className="m-err">{msg}</div>}
      <div style={{ display: 'flex', gap: 8 }}>
        <button className="m-btn small green" style={{ width: 'auto' }} onClick={retry}>Réessayer</button>
        <button className="m-btn small sec" style={{ width: 'auto' }} onClick={onOk}>Plus tard</button>
      </div>
    </div>
  )
}

function Shell() {
  const [s, setS] = useState(null)
  const [me, setMe] = useState(null)
  const [menu, setMenu] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [gpsErr, setGpsErr] = useState(null)
  const nav = useNavigate()
  const loc = useLocation()
  const user = me?.user || getUser()

  useEffect(() => { initTracker(); return subscribe(setS) }, [])
  const ph = usePhone()
  // Ouvertures de l'app (TASK-007.6, tableau de bord de l'employé) : au démarrage, puis au retour après 5 min ailleurs
  useEffect(() => {
    let hiddenAt = null
    mapi.post('/opened').catch(() => {})
    const f = () => {
      if (document.visibilityState === 'hidden') hiddenAt = Date.now()
      else if (hiddenAt && Date.now() - hiddenAt > 5 * 60000) { hiddenAt = null; mapi.post('/opened').catch(() => {}) }
    }
    document.addEventListener('visibilitychange', f)
    return () => document.removeEventListener('visibilitychange', f)
  }, [])
  // Présence (comme l'ERP) : les chronos des tickets continuent tant que l'app est ouverte (arrêt après 5 min sans signal)
  useEffect(() => {
    const beat = () => { if (document.visibilityState === 'visible') mapi.post('/presence').catch(() => {}) }
    beat()
    const i = setInterval(beat, 60000)
    document.addEventListener('visibilitychange', beat)
    return () => { clearInterval(i); document.removeEventListener('visibilitychange', beat) }
  }, [])
  useEffect(() => {
    mapi.get('/me').then(r => { setMe(r.data); setCanSms(r.data.sms); setMapStyle(r.data.map_style_url, r.data.map_style_dark_url) }).catch(() => setMe(m => m || { offline: true }))
  }, [loc.pathname === '/m'])
  useEffect(() => {
    const f = e => setGpsErr(e.detail)
    window.addEventListener('m-gps-error', f)
    // Position refusée d'avance (réglage du téléphone) : on le dit tout de suite, pas au milieu d'un trajet
    const check = () => { if (document.visibilityState === 'visible') gpsPermission().then(st => setGpsErr(e => st === 'denied' ? GPS_DENIED : (st === 'granted' && e === GPS_DENIED ? null : e))) }
    check()
    document.addEventListener('visibilitychange', check)
    return () => { window.removeEventListener('m-gps-error', f); document.removeEventListener('visibilitychange', check) }
  }, [])

  if (me && me.privacy_accepted === false) return <Privacy onAccepted={() => setMe({ ...me, privacy_accepted: true })} />
  const onNav = loc.pathname.startsWith('/m/nav')
  const title = { '/m': 'Simple IP', '/m/clients': 'Clients', '/m/tickets': 'Tickets', '/m/depenses': 'Mes dépenses', '/m/textos': 'Textos',
    '/m/recu': 'Reçu', '/m/telephone': 'Téléphone', '/m/vehicule': 'Mon véhicule' }[loc.pathname] || (loc.pathname.startsWith('/m/textos/') ? 'Textos' : 'Simple IP')

  return (
    <div className="m-app">
      {!onNav && (
        <header className="m-header">
          {/* Philippe 2026-12-11 : le bouton accueil sur toutes les pages (la carte a le sien) ; 2026-12-18 (TASK-064.5) :
              « la maison est à gauche, le menu est à droite » — le menu s'ouvre aussi par la droite */}
          <button className="m-iconbtn" onClick={() => nav('/m')} aria-label="Accueil" disabled={loc.pathname === '/m'} style={loc.pathname === '/m' ? { opacity: .45 } : undefined}>🏠</button>
          <h1>{title}</h1>
          {s && <SyncBadge s={s} />}
          <button className="m-iconbtn" onClick={() => setMenu(true)} aria-label="Menu">☰</button>
        </header>
      )}
      {s && !onNav && <TripBanner s={s} onStop={() => setStopping(true)} />}
      {s?.interruption && (
        <div className="m-warn" style={{ margin: 8 }}>
          Le suivi a été interrompu de {hhmm(s.interruption.from)} à {hhmm(s.interruption.to)}. Le trajet manquant sera
          complété par l'itinéraire routier et marqué « estimé ». Garde l'app ouverte à l'écran pendant un déplacement.
          <div style={{ marginTop: 8 }}><button className="m-btn small sec" onClick={clearInterruption}>Compris</button></div>
        </div>
      )}
      {gpsErr === GPS_DENIED ? <GpsHelp floating={onNav} onOk={() => setGpsErr(null)} />
        : gpsErr && s?.trip && <div className="m-err" style={{ margin: 8 }} onClick={() => setGpsErr(null)}>{gpsErr}</div>}
      <main className={onNav ? '' : 'm-main'} style={ph.call && !onNav ? { paddingBottom: 150 } : undefined}>
        <Routes>
          <Route index element={<Home me={me} s={s} />} />
          <Route path="clients" element={<Clients />} />
          <Route path="c/:id" element={<CompanyView />} />
          <Route path="p/:id" element={<ContactView />} />
          <Route path="tickets" element={<Tickets />} />
          <Route path="t/:id" element={<TicketView />} />
          <Route path="recu" element={<Receipt />} />
          <Route path="recu/:id" element={<Receipt />} />
          <Route path="depenses" element={<Expenses />} />
          <Route path="depense/:id" element={<ExpenseView user={user} />} />
          <Route path="textos" element={<Texts />} />
          <Route path="textos/:num" element={<TextThread />} />
          <Route path="telephone" element={<PhonePage />} />
          <Route path="vehicule" element={<MyVehicle />} />
          <Route path="nav" element={<Suspense fallback={<div className="m-main">Chargement de la carte…</div>}><Navigation s={s} onStop={() => setStopping(true)} /></Suspense>} />
          <Route path="*" element={<Navigate to="/m" />} />
        </Routes>
      </main>
      {menu && <Menu user={user} vehicle={me?.vehicle} sms={me?.sms ?? canSms()} onClose={() => setMenu(false)} onLogout={async () => { (await import('./phone')).stop(); await logout(); nav('/m/login') }} />}
      <PhoneLayer />
      {stopping && <StopTrip onClose={() => setStopping(false)} onDone={id => { setStopping(false); nav(id === 'vehicule' ? '/m/vehicule' : id ? `/m/depense/${id}` : '/m/depenses') }} />}
    </div>
  )
}

export default function MobileApp() {
  useHeadForPwa()
  const [logged, setLogged] = useState(isLoggedIn())
  const nav = useNavigate()
  useEffect(() => {
    const f = () => { setLogged(false); nav('/m/login') }
    window.addEventListener('m-logged-out', f)
    return () => window.removeEventListener('m-logged-out', f)
  }, [nav])
  return (
    <Routes>
      <Route path="login" element={logged ? <Navigate to="/m" /> : <div className="m-app"><main className="m-main"><Login onLogin={() => { setLogged(true); nav('/m') }} /></main></div>} />
      <Route path="*" element={logged ? <Shell /> : <Navigate to="/m/login" />} />
    </Routes>
  )
}
