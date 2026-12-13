import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Loading, PRIORITY, statusChip, useLoad } from '../common'

const STATUSES = [['ouverts', 'Ouverts'], ['ouvert', 'Ouvert'], ['en_cours', 'En cours'], ['en_attente', 'En attente'],
  ['en_attente_client', 'Attente client'], ['ferme', 'Fermés'], ['tous', 'Tous']]

export default function Tickets({ user }) {
  const [tab, setTab] = useState(() => sessionStorage.getItem('m_tk_tab') || 'mine')
  const [status, setStatus] = useState('ouverts')
  const [sort, setSort] = useState('date')
  const { data, error } = useLoad(`/tickets?tab=${tab}&status=${status}&sort=${sort}`)
  const pick = t => { setTab(t); try { sessionStorage.setItem('m_tk_tab', t) } catch { /* privé */ } }
  return (
    <div>
      <div className="m-tabs">
        <button className={`m-tab ${tab === 'mine' ? 'on' : ''}`} onClick={() => pick('mine')}>Mes tickets</button>
        <button className={`m-tab ${tab === 'unassigned' ? 'on' : ''}`} onClick={() => pick('unassigned')}>Non assignés</button>
        {user?.is_admin && <button className={`m-tab ${tab === 'all' ? 'on' : ''}`} onClick={() => pick('all')}>Tous</button>}
      </div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
        <label className="m-field" style={{ flex: 1, margin: 0 }}><span>Statut</span>
          <select value={status} onChange={e => setStatus(e.target.value)}>{STATUSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="m-field" style={{ flex: 1, margin: 0 }}><span>Tri</span>
          <select value={sort} onChange={e => setSort(e.target.value)}><option value="date">Date</option><option value="priority">Priorité</option></select></label>
      </div>
      {!data ? <Loading error={error} /> : (
        <div className="m-card">
          {!data.length && <div className="m-muted">Aucun ticket</div>}
          {data.map(t => (
            <Link key={t.id} to={`/m/t/${t.id}`} className="m-row">
              <div className="m-grow">
                <div className="t">{t.title}</div>
                <div className="s">{t.number} · {t.company}{t.assignees.length ? ` · ${t.assignees.join(', ')}` : ''}</div>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-end' }}>
                {statusChip(t.status, t.status_label)}
                {t.priority !== 'normal' && <span className={`m-chip ${PRIORITY[t.priority]?.[1] || ''}`}>{PRIORITY[t.priority]?.[0] || t.priority}</span>}
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}
