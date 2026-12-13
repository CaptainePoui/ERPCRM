import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/manrope'
import './index.css'

// Nouvelle version mise en ligne pendant qu'une page était ouverte (2026-12-11, Philippe sur l'app : « 'text/html' is not a
// valid JavaScript MIME type… TripMap ») : les anciens fichiers n'existent plus ; on recharge la page une fois (au plus
// une fois par minute) pour prendre la nouvelle version. Un déplacement en cours reprend tout seul (gardé sur le téléphone).
export function reloadForNewVersion() {
  try {
    const last = +sessionStorage.getItem('reload-new-version') || 0
    if (Date.now() - last < 60000) return false
    sessionStorage.setItem('reload-new-version', String(Date.now()))
  } catch { /* stockage privé : on recharge quand même */ }
  location.reload()
  return true
}
window.addEventListener('vite:preloadError', e => { if (reloadForNewVersion()) e.preventDefault() })

// L'app mobile (/m) charge seulement son code ; l'ERP, le portail et le reste chargent App (2026-12-11, LTE faible)
const mobile = location.pathname === '/m' || location.pathname.startsWith('/m/')
const root = createRoot(document.getElementById('root'))
const show = ({ default: Root }) => root.render(<StrictMode><Root /></StrictMode>)
const failed = e => { if (!reloadForNewVersion()) throw e }
// chaque import() dans sa propre fonction : écrits côte à côte (« ? : » ou if/else), la construction les fusionnait et
// préchargeait aussi les fichiers de l'ERP pour l'app mobile
function loadMobile() { return import('./mobile/MobileRoot.jsx') }
function loadErp() { return import('./App.jsx') }
;(mobile ? loadMobile : loadErp)().then(show, failed)
