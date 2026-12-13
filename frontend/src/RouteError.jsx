import { useEffect } from 'react'
import { useRouteError } from 'react-router-dom'

// Erreur d'affichage : en français, avec « Recharger » ; un fichier d'une ancienne version introuvable recharge tout seul
const STALE = /MIME type|dynamically imported module|Importing a module script failed|Failed to fetch dynamically|error loading dynamically/i
export default function RouteError() {
  const err = useRouteError()
  const msg = String(err?.message || err?.statusText || err || '')
  const stale = STALE.test(msg)
  useEffect(() => {
    if (!stale) return
    try { if (Date.now() - (+sessionStorage.getItem('reload-new-version') || 0) < 60000) return; sessionStorage.setItem('reload-new-version', String(Date.now())) } catch { /* */ }
    location.reload()
  }, [stale])
  return (
    <div style={{ padding: 24, fontFamily: 'inherit', maxWidth: 520, margin: '40px auto', textAlign: 'center' }}>
      <h2 style={{ fontSize: 22, marginBottom: 8 }}>{stale ? 'Nouvelle version disponible' : 'Oups, un problème d\'affichage'}</h2>
      <p style={{ color: 'var(--c-muted, #667)', marginBottom: 16 }}>{stale ? 'L\'app a été mise à jour pendant qu\'elle était ouverte. Elle se recharge…'
        : 'Recharge la page. Si ça revient, dis-le à Philippe avec ce message :'}</p>
      {!stale && <code style={{ display: 'block', fontSize: 12, marginBottom: 16, wordBreak: 'break-word' }}>{msg.slice(0, 300)}</code>}
      <button className="btn-primary" style={{ minHeight: 44, padding: '0 20px' }} onClick={() => location.reload()}>Recharger</button>
    </div>
  )
}
