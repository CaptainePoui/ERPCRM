import { useState, useEffect } from 'react'
import EntityLink from '../components/EntityLink'
import { useNavigate, useSearchParams } from 'react-router-dom'
import api from '../services/api'
import { useLiveRefresh } from '../services/live'
import NewTicketModal from '../components/NewTicketModal'
import './Tickets.css'
import useTableSort from '../hooks/useTableSort'
import { SortTh } from '../components/SortableTable'
import DashStrip, { DashList, DashFilterBar } from '../components/DashStrip'
import { fullTitle, shortName } from '../utils/shortName'

const PRIORITY_LABELS = {
  faible:   { label: 'Faible',    color: '#6B7280' },
  normal:   { label: 'Normal',    color: 'var(--brand)' },
  urgent:   { label: 'Urgent',    color: '#D97706' },
  critique: { label: 'Critique',  color: '#DC2626' },
}

const STATUS_LABELS = {
  ouvert:              { label: 'Ouvert',                   color: 'var(--brand)' },
  en_cours:            { label: 'En cours',                 color: '#059669' },
  en_attente_client:   { label: "En attente d'une réponse",  color: '#7C3AED' },
  facture:             { label: 'Facturé',                  color: '#0891B2' },
  ferme:               { label: 'Fermé',                    color: '#6B7280' },
}

// TASK-057.1 : colonnes triables / filtrables (priorite triee par importance)
const PRIORITY_RANK = { faible: 0, normal: 1, urgent: 2, critique: 3 }
const COLUMNS = {
  number: { value: t => t.number, sort: t => Number(String(t.number || '').replace(/\D/g, '')) || 0 },   // Philippe 2026-11-20
  priority: { value: t => (PRIORITY_LABELS[t.priority] || PRIORITY_LABELS.normal).label, sort: t => PRIORITY_RANK[t.priority] ?? 1 },
  title: { value: t => t.title },
  company: { value: t => t.company_name },
  contact: { value: t => t.contact_name },
  assigned: { value: t => t.assigned_name },
  status: { value: t => (STATUS_LABELS[t.status] || STATUS_LABELS.ouvert).label },
  time: { value: t => t.total_minutes, type: 'number' },
  seen: { value: t => t.last_opened_at, type: 'date' },
}

// Chaque puce est un interrupteur (clic = ajoute/retire du groupe) -- plusieurs
// statuts actifs en meme temps combinent leurs tickets (TASK filtre combinable).
const STATUS_FILTERS = [['ouvert', 'Ouverts'], ['en_cours', 'En cours'], ['en_attente_client', "En attente d'une réponse"], ['facture', 'Facturés'], ['ferme', 'Fermés']]

// Groupe par defaut demande explicitement : "tous les tickets de ouvert, en
// cours, en attente" -- remplace l'ancien defaut a statut unique "ouvert".
const DEFAULT_STATUS_FILTERS = ['ouvert', 'en_cours', 'en_attente_client']

// Persiste le groupe de filtres choisi (localStorage) -- demande explicite : "je
// veux que quand je reviennne elle soit encore comme ca".
const FILTERS_STORAGE_KEY = 'tickets_status_filters'

function loadSavedStatusFilters() {
  try {
    const raw = localStorage.getItem(FILTERS_STORAGE_KEY)
    if (raw === null) return new Set(DEFAULT_STATUS_FILTERS)
    return new Set(JSON.parse(raw))
  } catch {
    return new Set(DEFAULT_STATUS_FILTERS)
  }
}

function fmtMins(min) {
  if (!min) return '—'
  const h = Math.floor(min / 60), m = min % 60
  return h > 0 ? `${h}h${m > 0 ? m + 'm' : ''}` : `${m}m`
}

function fmtOpened(iso) {
  if (!iso) return null
  const d = new Date(iso)
  return d.toLocaleDateString('fr-CA') + ' ' + d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

// TASK-059 : tableau de bord des tickets, au-dessus de la recherche ; chaque carte filtre la liste (onPick)
const OPEN_STATUSES = ['ouvert', 'en_cours', 'en_attente', 'en_attente_client']
const fmtHours = s => { const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60); return h ? `${h} h ${String(m).padStart(2, '0')}` : `${m} min` }
const monthStart = (back = 0) => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth() - back, 1) }
const DASH_MATCH = {
  open: t => OPEN_STATUSES.includes(t.status),
  unassigned: t => OPEN_STATUSES.includes(t.status) && !t.assigned_to_id,
  urgent: t => OPEN_STATUSES.includes(t.status) && ['urgent', 'critique'].includes(t.priority),
  stale: t => OPEN_STATUSES.includes(t.status) && (Date.now() - new Date(t.last_activity_at)) / 86400000 >= 7,
  opened_month: t => new Date(t.created_at) >= monthStart(),
  closed_month: t => t.closed_at && new Date(t.closed_at) >= monthStart(),
  to_bill: t => t.to_bill_seconds > 0,
}

function TicketsDashboard({ active, onPick }) {
  const [d, setD] = useState(null)
  const load = () => api.get('/v1/tickets/dashboard').then(r => setD(r.data)).catch(() => {})
  useEffect(() => { load() }, [])
  useLiveRefresh(['tickets', 'ticket_messages', 'ticket_time_periods', 'ticket_time_adjustments'], load)
  if (!d) return null
  const is = key => active?.key === key
  const pick = (key, label, extra) => onPick(is(key) ? null : { key, label, ...extra })
  const bs = d.by_status
  return <DashStrip storageKey="ticketsDashTab" tabs={[
    { key: 'resume', label: 'Résumé', cards: [
      { key: 'open', label: 'Ouverts', value: d.open, active: is('open'), onClick: () => pick('open', 'Tickets ouverts'),
        sub: `${bs.ouvert} nouveaux · ${bs.en_cours} en cours · ${bs.en_attente_client + bs.en_attente} en attente` },
      { key: 'unassigned', label: 'Non assignés', value: d.unassigned, tone: d.unassigned ? 'red' : undefined, active: is('unassigned'),
        onClick: () => pick('unassigned', 'Non assignés'), sub: 'personne dessus' },
      { key: 'stale', label: 'Sans nouvelles', value: d.stale, tone: d.stale ? 'red' : undefined, active: is('stale'),
        onClick: () => pick('stale', 'Sans nouvelles depuis 7 jours'), sub: 'aucun message depuis 7 jours' },
      { key: 'urgent', label: 'Urgents', value: d.urgent, tone: d.urgent ? 'red' : undefined, active: is('urgent'),
        onClick: () => pick('urgent', 'Urgents et critiques'), sub: `urgents et critiques${d.running ? ` · ${d.running} chrono en marche` : ''}` },
      { key: 'tech', label: 'Par technicien', children: <DashList rows={[
        ...d.by_tech.slice(0, 3).map(u => ({ key: u.user_id, name: u.user_id === d.me ? `${u.name} (moi)` : u.name, value: u.n,
          active: is(`tech:${u.user_id}`), onClick: () => pick(`tech:${u.user_id}`, u.name, { techId: u.user_id }) })),
      ]} /> },
    ] },
    { key: 'mois', label: 'Ce mois-ci', cards: [
      { key: 'opened_month', label: 'Ouverts ce mois-ci', value: d.opened_month, active: is('opened_month'),
        onClick: () => pick('opened_month', 'Ouverts ce mois-ci'), sub: `mois passé ${d.opened_prev}` },
      { key: 'closed_month', label: 'Fermés ce mois-ci', value: d.closed_month, tone: 'green', active: is('closed_month'),
        onClick: () => pick('closed_month', 'Fermés ce mois-ci'), sub: `mois passé ${d.closed_prev}` },
      { key: 'worked', label: 'Temps travaillé ce mois-ci', value: fmtHours(d.worked_month_s), sub: 'chronos de tous les tickets' },
      { key: 'to_bill', label: 'Temps à facturer', value: fmtHours(d.to_bill_s), active: is('to_bill'),
        onClick: () => pick('to_bill', 'Temps à facturer'), sub: `${d.to_bill_n} tickets facturables` },
    ] },
  ]} />
}

export default function Tickets() {
  const [tickets, setTickets] = useState([])
  const [loading, setLoading] = useState(true)
  const [params] = useSearchParams()
  const [statusFilters, setStatusFilters] = useState(() => params.get('statuts') ? new Set(params.get('statuts').split(',')) : loadSavedStatusFilters())
  useEffect(() => { if (params.get('statuts')) setStatusFilters(new Set(params.get('statuts').split(','))) }, [params])   // la cloche (TASK-047.6)
  const [search, setSearch] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [dash, setDash] = useState(null)        // TASK-059 : carte du tableau de bord choisie (remplace les puces de statut)
  const navigate = useNavigate()

  useEffect(() => { load() }, [])
  useLiveRefresh(['tickets', 'ticket_messages', 'ticket_time_periods'], () => load(true))   // TASK-058

  useEffect(() => {
    localStorage.setItem(FILTERS_STORAGE_KEY, JSON.stringify([...statusFilters]))
  }, [statusFilters])

  async function load(silent) {
    if (!silent) setLoading(true)
    const r = await api.get('/v1/tickets')
    setTickets(r.data)
    setLoading(false)
  }

  function toggleStatus(val) {
    setStatusFilters(prev => {
      const next = new Set(prev)
      if (next.has(val)) next.delete(val)
      else next.add(val)
      return next
    })
  }

  const dashMatch = t => !dash || (dash.techId ? OPEN_STATUSES.includes(t.status) && t.assigned_to_id === dash.techId : DASH_MATCH[dash.key](t))
  const filtered = tickets.filter(t =>
    (dash ? dashMatch(t) : (statusFilters.size === 0 || statusFilters.has(t.status)
      // TASK-006.69 (Philippe 2026-12-15) : « Fermés » montre aussi les facturés (fermés avec facture) ; la pastille
      // de la colonne État les distingue : « Facturé » (bleu) / « Fermé » (gris)
      || (t.status === 'facture' && statusFilters.has('ferme')))) &&
    (t.title.toLowerCase().includes(search.toLowerCase()) ||
     t.company_name.toLowerCase().includes(search.toLowerCase()) ||
     (t.contact_name || '').toLowerCase().includes(search.toLowerCase()))
  )
  const table = useTableSort(filtered, COLUMNS, 'tickets')

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Tickets</h1>
          <p className="page-sub">{tickets.length} ticket{tickets.length !== 1 ? 's' : ''}</p>
        </div>
        <button className="btn-primary" onClick={() => setShowNew(true)}>+ Nouveau ticket</button>
      </div>

      <TicketsDashboard active={dash} onPick={setDash} />
      <DashFilterBar dash={dash} count={filtered.length} noun="ticket" onClear={() => setDash(null)} />
      <div className="page-toolbar" style={{ gap: 10 }}>
        <input className="search-input" placeholder="Rechercher..." value={search} onChange={e => setSearch(e.target.value)} />
        <div className="filter-tabs" style={dash ? { opacity: .5 } : undefined}>
          <button
            className={`filter-tab${statusFilters.size === 0 ? ' active' : ''}`}
            onClick={() => { setDash(null); setStatusFilters(new Set()) }}
          >
            Tous
          </button>
          {STATUS_FILTERS.map(([val, label]) => (
            <button
              key={val}
              className={`filter-tab${statusFilters.has(val) ? ' active' : ''}`}
              onClick={() => { setDash(null); toggleStatus(val) }}
              title="Cliquer pour ajouter/retirer du groupe affiché"
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {loading ? <div className="loading">Chargement...</div> : (
        <div className="tkt-table-wrap">
          <table className="tkt-table">
            <thead>
              <tr>
                <SortTh t={table} k="number">N°</SortTh>
                <SortTh t={table} k="title">Titre</SortTh>
                <SortTh t={table} k="company">Compagnie</SortTh>
                <SortTh t={table} k="contact">Contact</SortTh>
                <SortTh t={table} k="assigned">Assigné</SortTh>
                <SortTh t={table} k="status">Statut</SortTh>
                <SortTh t={table} k="time" style={{ textAlign: 'right' }}>Temps</SortTh>
                <SortTh t={table} k="seen">Vu</SortTh>
                <SortTh t={table} k="priority">Priorité</SortTh>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {table.rows.map(t => {
                const p = PRIORITY_LABELS[t.priority] || PRIORITY_LABELS.normal
                const s = STATUS_LABELS[t.status] || STATUS_LABELS.ouvert
                return (
                  <tr key={t.id} className="tkt-row" onClick={() => navigate(`/tickets/${t.id}`)}>
                    <td style={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums', fontWeight: 600 }}>{t.number}</td>
                    <td className="tkt-title">{t.title}</td>
                    <td><EntityLink kind="company" id={t.company_id} title={fullTitle(t.company_name)}>{shortName(t.company_name)}</EntityLink></td>
                    <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{t.contact_name || '—'}</td>
                    <td style={{ color: 'var(--c-muted)' }}>{t.assigned_name || '—'}</td>
                    <td><span className="tkt-badge" style={{ background: s.color }}>{s.label}</span></td>
                    <td style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums', color: t.running ? '#059669' : undefined }} title={t.running ? 'Chrono en cours' : ''}>{t.running ? '⏱ ' : ''}{fmtMins(t.total_minutes)}</td>
                    <td style={{ fontSize: 12, color: 'var(--c-muted)' }} title={t.open_count > 1 ? `Ouvert ${t.open_count} fois` : ''}>
                      {t.last_opened_at ? `👁 ${fmtOpened(t.last_opened_at)}` : '—'}
                    </td>
                    <td><span className="tkt-badge" style={{ background: p.color }}>{p.label}</span></td>
                    <td className="inv-arrow">›</td>
                  </tr>
                )
              })}
              {table.rows.length === 0 && (
                <tr><td colSpan={10} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px' }}>Aucun ticket</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {showNew && <NewTicketModal onClose={() => setShowNew(false)} onCreated={t => { navigate(`/tickets/${t.id}`) }} />}
    </div>
  )
}

