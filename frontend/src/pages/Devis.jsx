import { useState, useEffect } from 'react'
import EntityLink from '../components/EntityLink'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import NewDevisModal from '../components/NewDevisModal'
import './Invoices.css'
import useTableSort from '../hooks/useTableSort'
import { SortTh } from '../components/SortableTable'
import DashStrip, { DashFilterBar, money } from '../components/DashStrip'
import { useLiveRefresh } from '../services/live'
import { todayIso } from '../utils/date'

const STATUS_LABELS = {
  brouillon: { label: 'Brouillon', color: '#6B7280' },
  envoye:    { label: 'Envoyé',    color: 'var(--brand)' },
  accepte:   { label: 'Accepté',   color: '#059669' },
  refuse:    { label: 'Refusé',    color: '#DC2626' },
  expire:    { label: 'Expiré',    color: '#9CA3AF' },
}

// TASK-057.1 : colonnes triables / filtrables
const COLUMNS = {
  number: { value: d => d.number },
  company: { value: d => d.company_name },
  status: { value: d => (STATUS_LABELS[d.status] || STATUS_LABELS.brouillon).label },
  date: { value: d => d.issue_date, type: 'date' },
  valid: { value: d => d.valid_until, type: 'date' },
  total: { value: d => d.total, type: 'number' },
  seen: { value: d => d.last_opened_at, type: 'date' },
}

const FILTERS = [
  ['', 'Tous'],
  ['brouillon', 'Brouillon'],
  ['envoye', 'Envoyé'],
  ['accepte', 'Accepté'],
  ['refuse', 'Refusé'],
  ['expire', 'Expiré'],
]

// TASK-059 : tableau de bord des devis (calcule sur la liste complete) ; chaque carte filtre la liste.
// « Expiré » n'est pas mis automatiquement : un devis envoye dont la date de validite est passee compte comme expire.
const in7 = () => { const d = new Date(); d.setDate(d.getDate() + 7); return d.toLocaleDateString('en-CA') }
const DEVIS_MATCH = {
  attente: d => d.status === 'envoye' && d.valid_until >= todayIso(),
  pas_vus: d => d.status === 'envoye' && d.valid_until >= todayIso() && !d.last_opened_at,
  bientot: d => d.status === 'envoye' && d.valid_until >= todayIso() && d.valid_until <= in7(),
  expires: d => d.status === 'expire' || (d.status === 'envoye' && d.valid_until < todayIso()),
  a_facturer: d => d.status === 'accepte' && !d.invoice_id,
  mois: d => d.status !== 'brouillon' && d.issue_date >= todayIso().slice(0, 8) + '01',
}

function DevisDashboard({ list, active, onPick }) {
  const is = key => active?.key === key
  const pick = (key, label) => onPick(is(key) ? null : { key, label })
  const sum = f => { const r = list.filter(f); return [r.length, r.reduce((s, d) => s + Number(d.total || 0), 0)] }
  const [nA, tA] = sum(DEVIS_MATCH.attente), [nV] = sum(DEVIS_MATCH.pas_vus), [nB, tB] = sum(DEVIS_MATCH.bientot)
  const [nE, tE] = sum(DEVIS_MATCH.expires), [nF, tF] = sum(DEVIS_MATCH.a_facturer), [nM, tM] = sum(DEVIS_MATCH.mois)
  const acc = list.filter(d => d.status === 'accepte').length, ref = list.filter(d => d.status === 'refuse').length
  const answered = acc + ref + nE
  const drafts = list.filter(d => d.status === 'brouillon').length
  return <DashStrip storageKey="devisDashTab" tabs={[
    { key: 'resume', label: 'Résumé', cards: [
      { key: 'attente', label: 'En attente de réponse', value: money(tA), active: is('attente'), onClick: () => pick('attente', 'En attente de réponse'),
        sub: `${nA} devis envoyés${nV ? ` · ${nV} pas encore ouverts` : ''}` },
      { key: 'bientot', label: 'Expirent dans 7 jours', value: money(tB), tone: nB ? 'red' : undefined, active: is('bientot'), onClick: () => pick('bientot', 'Expirent dans 7 jours'),
        sub: `${nB} devis à relancer` },
      { key: 'expires', label: 'Expirés sans réponse', value: money(tE), active: is('expires'), onClick: () => pick('expires', 'Expirés'), sub: `${nE} devis` },
      { key: 'a_facturer', label: 'Acceptés à facturer', value: money(tF), tone: nF ? 'green' : undefined, active: is('a_facturer'),
        onClick: () => pick('a_facturer', 'Acceptés, pas encore facturés'), sub: `${nF} devis` },
    ] },
    { key: 'resultats', label: 'Résultats', cards: [
      { key: 'mois', label: 'Envoyés ce mois-ci', value: money(tM), active: is('mois'), onClick: () => pick('mois', 'Envoyés ce mois-ci'), sub: `${nM} devis` },
      { key: 'taux', label: "Taux d'acceptation", value: answered ? `${Math.round(acc * 100 / answered)} %` : '—', tone: 'green',
        sub: `${acc} acceptés · ${ref} refusés · ${nE} expirés` },
      { key: 'brouillon', label: 'Brouillons', value: drafts, active: is('brouillon'), onClick: () => onPick({ status: 'brouillon' }), sub: 'pas encore envoyés' },
    ] },
  ]} />
}

export default function Devis() {
  const [devisList, setDevisList] = useState([])
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState('')
  const [search, setSearch] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [dash, setDash] = useState(null)        // TASK-059 : carte du tableau de bord choisie
  const navigate = useNavigate()

  useEffect(() => { load() }, [])
  useLiveRefresh(['devis', 'devis_lines'], () => load(true))   // TASK-058

  async function load(silent) {        // TASK-059 : liste complete (le tableau de bord compte tout), filtre de statut fait ici
    if (!silent) setLoading(true)
    const r = await api.get('/v1/devis')
    setDevisList(r.data)
    setLoading(false)
  }
  function pickDash(p) {
    if (p?.status) { setDash(null); setFilter(filter === p.status ? '' : p.status); return }
    setDash(p); if (p) setFilter('')
  }

  const filtered = devisList.filter(d => dash ? DEVIS_MATCH[dash.key](d) : (!filter || d.status === filter)).filter(d =>
    d.company_name.toLowerCase().includes(search.toLowerCase()) ||
    d.number.toLowerCase().includes(search.toLowerCase())
  )

  function fmt(val) {
    return new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(val)
  }

  function fmtDate(d) {
    return new Date(d + 'T00:00:00').toLocaleDateString('fr-CA')
  }

  function fmtOpened(iso) {
    if (!iso) return null
    const d = new Date(iso)
    return d.toLocaleDateString('fr-CA') + ' ' + d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  }

  const table = useTableSort(filtered, COLUMNS, 'devis')

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Devis</h1>
          <p className="page-sub">{devisList.length} devis</p>
        </div>
        <button className="btn-primary" onClick={() => setShowNew(true)}>+ Nouveau devis</button>
      </div>

      <DevisDashboard list={devisList} active={dash || (filter === 'brouillon' ? { key: 'brouillon' } : null)} onPick={pickDash} />
      <DashFilterBar dash={dash} count={filtered.length} noun="devis" onClear={() => setDash(null)} />
      <div className="page-toolbar" style={{ gap: 10 }}>
        <input className="search-input" placeholder="Rechercher..." value={search} onChange={e => setSearch(e.target.value)} />
        <div className="filter-tabs">
          {FILTERS.map(([val, label]) => (
            <button key={val} className={`filter-tab${!dash && filter === val ? ' active' : ''}`} onClick={() => { setDash(null); setFilter(val) }}>{label}</button>
          ))}
        </div>
      </div>

      {loading ? <div className="loading">Chargement...</div> : (
        <div className="inv-table-wrap">
          <table className="inv-table">
            <thead>
              <tr>
                <SortTh t={table} k="number">Numéro</SortTh>
                <SortTh t={table} k="company">Compagnie</SortTh>
                <SortTh t={table} k="status">Statut</SortTh>
                <SortTh t={table} k="date">Date</SortTh>
                <SortTh t={table} k="valid">Valide jusqu'au</SortTh>
                <SortTh t={table} k="total" style={{ textAlign: 'right' }}>Total</SortTh>
                <SortTh t={table} k="seen">Vu</SortTh>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {table.rows.map(d => {
                const s = STATUS_LABELS[d.status] || STATUS_LABELS.brouillon
                return (
                  <tr key={d.id} className="inv-row" onClick={() => navigate(`/devis/${d.id}`)}>
                    <td className="inv-number">{d.number}{d.invoice_id ? ' ✓' : ''}</td>
                    <td><EntityLink kind="company" id={d.company_id}>{d.company_name}</EntityLink></td>
                    <td><span className="inv-badge" style={{ background: s.color }}>{s.label}</span></td>
                    <td>{fmtDate(d.issue_date)}</td>
                    <td>{fmtDate(d.valid_until)}</td>
                    <td style={{ textAlign: 'right', fontWeight: 600 }}>{fmt(d.total)}</td>
                    <td style={{ fontSize: 12, color: 'var(--c-muted)' }} title={d.open_count > 1 ? `Ouvert ${d.open_count} fois` : ''}>
                      {d.last_opened_at ? `👁 ${fmtOpened(d.last_opened_at)}` : '—'}
                    </td>
                    <td className="inv-arrow">›</td>
                  </tr>
                )
              })}
              {table.rows.length === 0 && (
                <tr><td colSpan={8} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px' }}>Aucun devis</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {showNew && <NewDevisModal onClose={() => setShowNew(false)} />}
    </div>
  )
}
