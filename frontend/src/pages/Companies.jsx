import { useState, useEffect, useRef } from 'react'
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

// TASK-002.21 (Philippe 2026-11-14) : onglets Tout / Clients / Fournisseurs, et « + » pour ajouter en onglet les autres
// pastilles voulues (choix garde dans ce navigateur). Remplace l'ancien menu « Toutes les pastilles ».
const DEFAULT_TABS = ['client', 'fournisseur']          // noms des pastilles des onglets de depart
const LABEL = { client: 'Clients', fournisseur: 'Fournisseurs' }
const load = (k, d) => { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d } catch { return d } }
const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* navigation privee */ } }

function TabsMenu({ statuses, tabIds, onChange }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  useEffect(() => {       // petit menu sans saisie : se ferme au clic a cote
    if (!open) return
    const h = e => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', h); return () => document.removeEventListener('mousedown', h)
  }, [open])
  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button type="button" className="filter-tab" title="Choisir les pastilles affichées en onglets" onClick={() => setOpen(!open)}>+ Pastilles ▾</button>
      {open && <div style={{ position: 'absolute', top: '110%', left: 0, zIndex: 20, minWidth: 220, background: 'var(--c-surface)', border: '1px solid var(--c-border)',
                             borderRadius: 8, boxShadow: '0 6px 18px rgba(0,0,0,.18)', padding: 6 }}>
        <div style={{ fontSize: 11, color: 'var(--c-muted)', padding: '2px 6px 6px' }}>Onglets affichés</div>
        {statuses.map(st => (
          <label key={st.id} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '4px 6px', fontSize: 13, cursor: 'pointer', borderRadius: 4 }}>
            <input type="checkbox" checked={tabIds.includes(st.id)}
              onChange={e => onChange(e.target.checked ? [...tabIds, st.id] : tabIds.filter(x => x !== st.id))} />
            <span style={{ width: 10, height: 10, borderRadius: '50%', background: st.color, flex: 'none' }} />
            {LABEL[st.name] || st.name}
          </label>))}
      </div>}
    </div>
  )
}

export default function Companies() {
  const list = useProgressiveList('/v1/companies')       // TASK-057 : 40 lignes avec la page, le reste en arriere-plan
  const { rows: companies, loading, complete } = list
  const [search, setSearch] = useState('')
  const [pastille, setPastille] = useState(() => load('companiesTab', ''))      // '' = Tout, sinon l'id de la pastille
  const [tabIds, setTabIds] = useState(() => load('companiesTabIds', null))     // null = onglets de depart
  const [statuses, setStatuses] = useState([])
  const navigate = useNavigate()

  useEffect(() => {
    api.get('/v1/ref/statuses', { params: { for: 'companies' } }).then(r => setStatuses(r.data))   // TASK-002.14
  }, [])
  const ids = tabIds ?? statuses.filter(st => DEFAULT_TABS.includes(st.name)).map(st => st.id)
  const tabs = ids.map(id => statuses.find(st => st.id === id)).filter(Boolean)
  function pickTab(id) { setPastille(id); save('companiesTab', id) }
  function changeTabs(next) {
    setTabIds(next); save('companiesTabIds', next)
    if (pastille && !next.includes(pastille)) pickTab('')
  }
  const count = id => companies.filter(c => c.statuses.some(st => st.id === id)).length
  const shownTab = tabs.some(st => st.id === pastille) ? pastille : ''      // onglet retire ou pastille desactivee : Tout

  const filtered = companies.filter(c =>
    (c.name.toLowerCase().includes(search.toLowerCase()) ||
    (c.city || '').toLowerCase().includes(search.toLowerCase())) &&
    (!shownTab || c.statuses.some(s => s.id === shownTab))
  )
  const table = useTableSort(filtered, COLUMNS, 'companies')
  const revealed = useReveal(table.rows, 100, `${search}|${shownTab}|${table.resetKey}`)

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
        <div className="filter-tabs" style={{ display: 'flex', gap: 4, flexWrap: 'wrap', alignItems: 'center' }}>
          <button type="button" className={`filter-tab${!shownTab ? ' active' : ''}`} onClick={() => pickTab('')}>Tout ({companies.length})</button>
          {tabs.map(st => (
            <button key={st.id} type="button" className={`filter-tab${shownTab === st.id ? ' active' : ''}`} onClick={() => pickTab(st.id)}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <span style={{ width: 8, height: 8, borderRadius: '50%', background: st.color }} />{LABEL[st.name] || st.name} ({count(st.id)})
            </button>))}
          <TabsMenu statuses={statuses} tabIds={ids} onChange={changeTabs} />
        </div>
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
