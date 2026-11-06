import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import useProgressiveList, { useReveal } from '../hooks/useProgressiveList'
import { contrastText } from '../utils/color'
import useTableSort from '../hooks/useTableSort'
import { SortTh } from '../components/SortableTable'

// TASK-057.1 : colonnes triables / filtrables
const COLUMNS = {
  name: { value: c => c.name },
  pastilles: { value: c => c.statuses.map(s => s.name).join(' ') },
  city: { value: c => c.city },
  manager: { value: c => c.internal_manager?.full_name },
  account: { value: c => c.account_number },
}
import './Companies.css'

export default function Companies() {
  const list = useProgressiveList('/v1/companies')       // TASK-057 : 40 lignes avec la page, le reste en arriere-plan
  const { rows: companies, loading, complete } = list
  const [search, setSearch] = useState('')
  const [pastille, setPastille] = useState('')
  const [statuses, setStatuses] = useState([])
  const navigate = useNavigate()

  useEffect(() => {
    api.get('/v1/ref/statuses', { params: { for: 'companies' } }).then(r => setStatuses(r.data))   // TASK-002.14
  }, [])

  const filtered = companies.filter(c =>
    (c.name.toLowerCase().includes(search.toLowerCase()) ||
    (c.city || '').toLowerCase().includes(search.toLowerCase())) &&
    (!pastille || c.statuses.some(s => s.id === pastille))
  )
  const table = useTableSort(filtered, COLUMNS, 'companies')
  const revealed = useReveal(table.rows, 100, `${search}|${pastille}|${table.resetKey}`)

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Compagnies</h1>
          <p className="page-sub">{companies.length}{complete ? '' : '…'} compagnie{companies.length !== 1 ? 's' : ''}</p>
        </div>
        <button className="btn-primary" onClick={() => navigate('/companies/new')}>
          + Nouvelle compagnie
        </button>
      </div>

      <div className="page-toolbar" style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        <input
          className="search-input"
          placeholder="Rechercher par nom ou ville..."
          value={search}
          onChange={e => setSearch(e.target.value)}
        />
        <select value={pastille} onChange={e => setPastille(e.target.value)} title="Filtrer par pastille"
          style={{ padding: '8px 10px', border: '1.5px solid var(--c-border-strong)', borderRadius: 8, fontSize: 14, background: 'var(--c-surface)' }}>
          <option value="">Toutes les pastilles</option>
          {statuses.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </div>

      {loading ? (
        <div className="loading">Chargement...</div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <SortTh t={table} k="name">Compagnie</SortTh>
                <SortTh t={table} k="pastilles">Pastilles</SortTh>
                <SortTh t={table} k="city">Ville</SortTh>
                <SortTh t={table} k="manager">Gestionnaire</SortTh>
                <SortTh t={table} k="account">Compte</SortTh>
              </tr>
            </thead>
            <tbody>
              {table.rows.length === 0 ? (
                <tr><td colSpan={5} className="empty-row">Aucune compagnie trouvée</td></tr>
              ) : revealed.shown.map(c => (
                <tr key={c.id} className="clickable-row" onClick={() => navigate(`/companies/${c.id}`)}>
                  <td>
                    <div className="company-name">{c.name}</div>
                    {c.legal_name && c.legal_name !== c.name && (
                      <div className="company-legal">{c.legal_name}</div>
                    )}
                  </td>
                  <td>
                    <div className="status-chips">
                      {c.statuses.map(s => (
                        <span key={s.id} className="status-chip" style={{ background: s.color, color: contrastText(s.color), borderColor: s.color }}>
                          {s.name}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td>{c.city || '—'}</td>
                  <td>{c.internal_manager?.full_name || '—'}</td>
                  <td><span className="account-tag">{c.account_number || '—'}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
          {revealed.more && <div ref={revealed.sentinelRef} style={{ padding: 10, textAlign: 'center', fontSize: 12, color: 'var(--c-faint)' }}>…</div>}
        </div>
      )}
    </div>
  )
}
