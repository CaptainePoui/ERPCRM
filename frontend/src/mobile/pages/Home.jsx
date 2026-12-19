import { Link, useNavigate } from 'react-router-dom'
import { ClientSearch } from './Clients'
import { canSms, dateTime } from '../common'
import { RecentTexts } from './Texts'

export default function Home({ me, s }) {
  const nav = useNavigate()
  async function quick() {
    // 2026-12-16 (Philippe : « la même option que quand je choisis le GPS… déplacement sans destination ») : rien ne
    // démarre ici ; la page Navigation offre « Choisir une destination » ou « Déplacement sans destination »
    nav('/m/nav')
  }
  return (
    <div>
      {me?.offline && <div className="m-warn">Hors ligne : les données affichées peuvent être anciennes. Déplacements et reçus sont gardés sur le téléphone.</div>}
      {(me?.stale_trips || []).length > 0 && (
        <div className="m-warn">Un déplacement est ouvert depuis plus de 12 h (démarré le {dateTime(me.stale_trips[0].started_at)}).
          Arrête-le et corrige les km si tu as oublié de l'arrêter.</div>
      )}
      {(me?.alerts || []).map(a => (
        a.path ? <Link key={a.kind} to={a.path} className="m-warn" style={{ display: 'block', textDecoration: 'none' }}>⚠️ {a.message}</Link>
          : <div key={a.kind} className="m-warn">⚠️ {a.message} (ERPCRM › Employés › Réglages de l'app)</div>
      ))}
      <ClientSearch />
      <div className="m-big3">
        <button className="m-bigbtn" onClick={quick}><span className="ic">🚗</span>{s?.trip ? 'Déplacement en cours' : 'Déplacement rapide'}</button>
        {/* 2026-12-11 (Philippe : « je fais beaucoup plus de téléphone que de reçus ») : Reçu est dans le menu ☰ */}
        <button className="m-bigbtn" onClick={() => nav('/m/telephone')}><span className="ic">☎️</span>Téléphone</button>
        <button className="m-bigbtn" onClick={() => nav('/m/tickets')}><span className="ic">🎫</span>Mes tickets</button>
      </div>
      {/* TASK-064.2 (Philippe 2026-12-17) : plus de « Mes tickets ouverts » ici (seulement dans Tickets) ; les textos à la place */}
      {canSms() && <RecentTexts />}
    </div>
  )
}
