import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ClientSearch } from './Clients'
import { startTrip } from '../tracker'
import { dateTime, statusChip, useLoad } from '../common'

export default function Home({ me, s }) {
  const nav = useNavigate()
  const { data: tickets } = useLoad('/tickets?tab=mine&status=ouverts&limit=5')
  const [busy, setBusy] = useState(false)
  async function quick() {
    if (s?.trip) { nav('/m/nav'); return }
    setBusy(true)
    // 2026-12-11 (Philippe : « quand je clique le bouton de la petite voiture, que la map apparaisse ») : la carte s'ouvre
    try { await startTrip({ kind: 'rapide' }); nav('/m/nav') } finally { setBusy(false) }
  }
  return (
    <div>
      {me?.offline && <div className="m-warn">Hors ligne : les données affichées peuvent être anciennes. Déplacements et reçus sont gardés sur le téléphone.</div>}
      {(me?.stale_trips || []).length > 0 && (
        <div className="m-warn">Un déplacement est ouvert depuis plus de 12 h (démarré le {dateTime(me.stale_trips[0].started_at)}).
          Arrête-le et corrige les km si tu as oublié de l'arrêter.</div>
      )}
      {(me?.alerts || []).map(a => (
        <Link key={a.kind} to={a.path || '/m/admin/parametres'} className="m-warn" style={{ display: 'block', textDecoration: 'none' }}>⚠️ {a.message}{a.path ? '' : ' (Paramètres)'}</Link>
      ))}
      <ClientSearch />
      <div className="m-big3">
        <button className="m-bigbtn" onClick={quick} disabled={busy}><span className="ic">🚗</span>{s?.trip ? 'Déplacement en cours' : 'Déplacement rapide'}</button>
        {/* 2026-12-11 (Philippe : « je fais beaucoup plus de téléphone que de reçus ») : Reçu est dans le menu ☰ */}
        <button className="m-bigbtn" onClick={() => nav('/m/telephone')}><span className="ic">☎️</span>Téléphone</button>
        <button className="m-bigbtn" onClick={() => nav('/m/tickets')}><span className="ic">🎫</span>Mes tickets</button>
      </div>
      <div className="m-card">
        <h2>Mes tickets ouverts</h2>
        {!tickets && <div className="m-muted">…</div>}
        {tickets && !tickets.length && <div className="m-muted">Aucun ticket ouvert assigné à toi.</div>}
        {(tickets || []).map(t => (
          <Link key={t.id} to={`/m/t/${t.id}`} className="m-row">
            <div className="m-grow"><div className="t">{t.title}</div><div className="s">{t.number} · {t.company}</div></div>
            {statusChip(t.status, t.status_label)}
          </Link>
        ))}
        {tickets && tickets.length >= 5 && <Link to="/m/tickets" className="m-btn sec small" style={{ marginTop: 8 }}>Tous mes tickets</Link>}
      </div>
    </div>
  )
}
