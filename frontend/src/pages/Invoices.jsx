import { useState, useEffect } from 'react'
import EntityLink from '../components/EntityLink'
import useRowSelection from '../hooks/useRowSelection'
import useProgressiveList, { useReveal } from '../hooks/useProgressiveList'
import useTableSort from '../hooks/useTableSort'
import { SortTh } from '../components/SortableTable'
import BulkInvoiceBar from '../components/BulkInvoiceBar'
import { useNavigate, useSearchParams } from 'react-router-dom'
import api from '../services/api'
import InvoicesDashboard from '../components/InvoicesDashboard'
import CreditsDashboard from '../components/CreditsDashboard'
import NewInvoiceModal from '../components/NewInvoiceModal'
import './Invoices.css'

const STATUS_LABELS = {
  brouillon:  { label: 'Brouillon',  color: '#6B7280' },
  envoyee:    { label: 'Émise',      color: 'var(--brand)' },
  payee:      { label: 'Payée',      color: '#059669' },
  partiellement_payee: { label: 'Partielle', color: '#D97706' },
  en_retard:  { label: 'En retard',  color: '#DC2626' },
  annulee:    { label: 'Annulée',    color: '#9CA3AF' },
}

// TASK-005.32 (Philippe 2026-11-05) : « Émise » = finie et créée, pas encore envoyée (tag « Non transmise ») ;
// « Envoyée » = partie par courriel (le tag s'en va) ; envoyée par Zoho : tag « Facture envoyée par Zoho » pendant la transition
// (« Par Zoho » se lisait « payée par Zoho » à côté de « Payée », Philippe 2026-11-05).
const SENT = { label: 'Envoyée', color: 'var(--brand)' }
const isSent = inv => !inv.credit_of_id && inv.status === 'envoyee' && ['courriel', 'zoho', 'autre_crm'].includes(inv.transmission_status)
// Philippe 2026-11-05 : facture payée réglée par un avoir -> « Créditée » (tout par avoir) ou « Payée/Créditée » (paiement + avoir)
const CREDITED = { label: 'Créditée', color: '#059669' }
const PAID_CREDITED = { label: 'Payée/Créditée', color: '#059669' }
const creditedLabel = inv => (!inv.credit_of_id && inv.status === 'payee' && inv.credited > 0
  ? (inv.credited >= inv.total - 0.005 ? CREDITED : PAID_CREDITED) : null)

// Avoirs (TASK-005.10) : Ouvert = reste un montant a appliquer, Crédité = entierement applique
const CREDIT_STATUS_LABELS = {
  ...STATUS_LABELS,
  envoyee: { label: 'Ouvert', color: 'var(--brand)' },
  payee:   { label: 'Crédité', color: '#059669' },   // Philippe 2026-11-05 : « Crédité », pas « Fermé »
}
// TASK-005.41 (Philippe 2026-12-16) : une facture ouverte en troc (sa case, ou la pastille « troc » de la compagnie) n'est
// jamais « En retard » : pastille « Troc »
const TROC = { label: 'Troc', color: '#A855F7' }
const isTrocOpen = inv => inv.troc && !inv.credit_of_id && ['envoyee', 'en_retard', 'partiellement_payee'].includes(inv.status)
const statusOf = inv => isTrocOpen(inv) ? TROC : inv.offered_at ? { label: 'Offerte', color: '#8B5CF6' } : isSent(inv) ? SENT : creditedLabel(inv) || ((inv.credit_of_id ? CREDIT_STATUS_LABELS : STATUS_LABELS)[inv.status] || STATUS_LABELS.brouillon)
// TASK-057.1 : colonnes triables / filtrables
const COLUMNS = {
  date: { value: i => i.issue_date, type: 'date' },
  number: { value: i => i.number },
  company: { value: i => i.company_name },
  status: { value: i => statusOf(i).label },
  due: { value: i => i.due_date, type: 'date' },
  total: { value: i => i.total, type: 'number' },
  seen: { value: i => i.last_opened_at, type: 'date' },
}
const CREDIT_FILTERS = [['', 'Tous'], ['brouillon', 'Brouillon'], ['envoyee', 'Ouvert'], ['payee', 'Crédité']]

const FILTERS = [
  ['', 'Toutes'],
  ['brouillon', 'Brouillon'],
  ['envoyee', 'Émises'],
  ['payee', 'Payée'],
  ['partiellement_payee', 'Partielle'],
  ['en_retard', 'En retard'],
  ['non_transmise', 'Non transmises'],
]

// creditsOnly : menu Ventes > Factures d'avoir (avoirs seulement)
export default function Invoices({ creditsOnly = false }) {
  const [params] = useSearchParams()
  const [filter, setFilter] = useState(params.get('status') || '')
  useEffect(() => { if (params.get('status')) setFilter(params.get('status')) }, [params])   // la cloche : ?status=en_retard (TASK-047.6)
  const [search, setSearch] = useState('')
  const [dash, setDash] = useState(null)        // TASK-059 : carte du tableau de bord choisie (filtre de la liste)
  const [showNew, setShowNew] = useState(false)
  const [marking, setMarking] = useState(false)
  const navigate = useNavigate()

  // TASK-057 : 40 lignes avec la page, le reste en arriere-plan ; Ventes > Avoirs ne demande que les avoirs
  // « Non transmises » : emises mais pas encore envoyees au client (ex. creees par la facturation periodique automatique)
  const list = useProgressiveList('/v1/invoices', { ...(filter && filter !== 'non_transmise' ? { status: filter } : {}), ...(creditsOnly ? { credits_only: true } : { invoices_only: true }) })
  const { loading, complete, reload: load } = list
  const invoices = filter === 'non_transmise'
    ? list.rows.filter(i => i.transmission_status === 'non_transmise' && !['brouillon', 'annulee'].includes(i.status))
    : filter === 'en_retard' ? list.rows.filter(i => !i.troc)        // TASK-005.41 : le troc n'est jamais en retard
    : list.rows

  async function markOverdue() {
    setMarking(true)
    try {
      const r = await api.post('/v1/invoices/mark-overdue')
      if (r.data.updated > 0) await load()
    } finally { setMarking(false) }
  }

  // TASK-059 : filtre d'une carte du tableau de bord (factures dues, en retard, à venir, âge du retard, client)
  const todayIso = new Date().toLocaleDateString('fr-CA')
  const daysLate = i => Math.round((new Date(todayIso) - new Date(i.due_date)) / 86400000)
  const isOpen = i => !i.credit_of_id && ['envoyee', 'en_retard', 'partiellement_payee'].includes(i.status) && i.total - (i.paid || 0) > 0.004
  const AGE = { '1_30': [1, 30], '31_60': [31, 60], '61_90': [61, 90], '90p': [91, 1e9] }
  const dashMatch = i => {
    if (!dash) return true
    if (creditsOnly) {          // avoirs : periode, client, pas encore appliques (TASK-059)
      if (['brouillon', 'annulee'].includes(i.status)) return false
      if (dash.open) return i.status !== 'payee'
      return (!dash.from || i.issue_date >= dash.from) && (!dash.to || i.issue_date < dash.to) && (!dash.companyId || i.company_id === dash.companyId)
    }
    if (!isOpen(i)) return false
    // TASK-059.1 : une facture a regler en troc n'est ni en retard ni a venir (comptee a part, comme sur la carte)
    if (dash.key?.startsWith('troc')) return !!i.troc && (!dash.companyId || i.company_id === dash.companyId)   // TASK-005.41 : case « Troc »
    if ((dash.key === 'retard' || dash.key === 'avenir' || dash.age) && i.troc) return false
    if (dash.key === 'retard') return daysLate(i) > 0
    if (dash.key === 'avenir') return daysLate(i) <= 0
    if (dash.age) { const [a, b] = AGE[dash.age]; const n = daysLate(i); return n >= a && n <= b }
    if (dash.companyId) return i.company_id === dash.companyId
    return true
  }
  function pickDash(p) {
    if (p?.status) { setDash(null); setFilter(filter === p.status ? '' : p.status); return }
    setDash(p); if (p) setFilter('')
  }
  const dashActive = dash || (filter === 'brouillon' ? { key: 'brouillon' } : filter === 'non_transmise' ? { key: 'non_transmise' } : null)
  const filtered = invoices.filter(i => creditsOnly ? !!i.credit_of_id : true).filter(dashMatch).filter(i =>
    i.company_name.toLowerCase().includes(search.toLowerCase()) ||
    i.number.toLowerCase().includes(search.toLowerCase())
  )
  const table = useTableSort(filtered, COLUMNS, creditsOnly ? 'credits' : 'invoices')
  // Selection multiple (TASK-046) : case, Ctrl+clic, Maj+clic -> barre d'actions en bas
  const sel = useRowSelection(table.rows)
  const { shown, more, sentinelRef } = useReveal(table.rows, 100, `${filter}|${search}|${dash?.key || ""}|${table.resetKey}`)
  const picked = sel.visible.map(i => ({ ...i, paid: i.paid || 0, is_credit: !!i.credit_of_id, late_fee: !!i.late_fee_for_id,
    remaining: i.credit_of_id || ['brouillon', 'annulee'].includes(i.status) ? 0 : Math.max(0, Math.round((i.total - (i.paid || 0)) * 100) / 100) }))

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

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{creditsOnly ? "Factures d'avoir" : 'Factures'}</h1>
          <p className="page-sub">{creditsOnly ? `${invoices.filter(i => i.credit_of_id).length}${complete ? '' : '…'} avoir(s) — créer un avoir depuis la facture visée (« Créer un avoir »), puis l'appliquer` : `${invoices.length}${complete ? '' : '…'} facture${invoices.length !== 1 ? 's' : ''}`}</p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn-secondary" onClick={markOverdue} disabled={marking} style={{ fontSize: 13 }}>{marking ? '...' : 'Marquer en retard'}</button>
          <button className="btn-primary" onClick={() => setShowNew(true)}>+ Nouvelle facture</button>
        </div>
      </div>

      {creditsOnly ? <CreditsDashboard active={dash} onPick={pickDash} /> : <InvoicesDashboard active={dashActive} onPick={pickDash} />}
      {dash && <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, marginBottom: 8 }}>
        <span style={{ padding: '2px 10px', borderRadius: 12, background: 'var(--c-tint-blue, rgba(37,99,235,.12))', color: 'var(--c-text)' }}>
          Tableau de bord : <strong>{dash.label}</strong> · {filtered.length} facture{filtered.length > 1 ? 's' : ''}{complete ? '' : '…'}</span>
        <button type="button" className="btn-secondary" style={{ fontSize: 12, padding: '2px 10px' }} onClick={() => setDash(null)}>✕ Retirer le filtre</button>
      </div>}

      <div className="page-toolbar" style={{ gap: 10 }}>
        <input className="search-input" placeholder="Rechercher..." value={search} onChange={e => setSearch(e.target.value)} />
        <div className="filter-tabs">
          {(creditsOnly ? CREDIT_FILTERS : FILTERS).map(([val, label]) => (
            <button key={val} className={`filter-tab${filter === val ? ' active' : ''}`} onClick={() => { setDash(null); setFilter(val) }}>{label}</button>
          ))}
        </div>
      </div>

      {loading ? <div className="loading">Chargement...</div> : (
        <div className="inv-table-wrap">
          <table className="inv-table">
            <thead>
              <tr>
                <th style={{ width: 28 }}><input type="checkbox" checked={sel.allChecked} onChange={sel.toggleAll} title="Tout sélectionner" /></th>
                <SortTh t={table} k="date">Date</SortTh>
                <SortTh t={table} k="number">Numéro</SortTh>
                <SortTh t={table} k="company">Compagnie</SortTh>
                <SortTh t={table} k="status">Statut</SortTh>
                <SortTh t={table} k="due">Échéance</SortTh>
                <SortTh t={table} k="total" style={{ textAlign: 'right' }}>Total</SortTh>
                <SortTh t={table} k="seen">Vu</SortTh>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {shown.map(inv => {
                const s = statusOf(inv)
                return (
                  <tr key={inv.id} className="inv-row" onClick={e => sel.rowClick(e, inv.id, () => navigate(`/invoices/${inv.id}`))}
                    onMouseDown={sel.noTextSelect} style={sel.selected.has(inv.id) ? { background: 'var(--c-tint-blue)' } : undefined}>
                    <td onClick={e => e.stopPropagation()}><input type="checkbox" checked={sel.selected.has(inv.id)} onChange={e => sel.toggle(inv.id, e.nativeEvent)} /></td>
                    <td style={{ whiteSpace: 'nowrap' }}>{fmtDate(inv.issue_date)}</td>
                    <td className="inv-number" style={{ whiteSpace: 'nowrap' }}>{inv.number}{inv.is_recurring ? ' ↺' : ''}</td>
                    <td><EntityLink kind="company" id={inv.company_id}>{inv.company_name}</EntityLink>
                      {inv.credits?.map(c => <span key={c.id} style={{ marginLeft: 10, fontSize: 13, color: 'var(--c-muted)', whiteSpace: 'nowrap' }}>[Avoir] <EntityLink kind="credit" id={c.id}>{c.number}</EntityLink></span>)}
                      {inv.site_label_snapshot && <div style={{ fontSize: 11, color: 'var(--c-faint)' }}>{inv.site_label_snapshot}</div>}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <span className="inv-badge" style={{ background: s.color }}>{s.label}</span>
                      {inv.transmission_status === 'non_transmise' && inv.status !== 'brouillon' && (
                        <span title="Le PDF n'a pas été transmis au client" style={{ marginLeft: 6, fontSize: 11, fontWeight: 600, color: 'var(--c-on-amber)', border: '1px solid #FCD34D', background: 'var(--c-tint-amber)', borderRadius: 10, padding: '1px 7px' }}>Non transmise</span>
                      )}
                      {inv.transmission_status === 'zoho' && (
                        <span title="Envoyée au client par Zoho (copie du courriel reçue)" style={{ marginLeft: 6, fontSize: 11, fontWeight: 600, color: 'var(--c-muted)', border: '1px solid var(--c-border)', borderRadius: 10, padding: '1px 7px' }}>{inv.credit_of_id ? 'Avoir envoyé par Zoho' : 'Facture envoyée par Zoho'}</span>
                      )}
                      {inv.transmission_status === 'donnee' && (
                        <span title="Avoir d'une facture donnée : pas envoyé au client (il reçoit la facture étampée PAYÉ)" style={{ marginLeft: 6, fontSize: 11, fontWeight: 600, color: 'var(--c-muted)', border: '1px solid var(--c-border)', borderRadius: 10, padding: '1px 7px' }}>Facture donnée</span>
                      )}
                      {inv.transmission_status === 'autre_crm' && (
                        <span title="Envoyée au client par l'ancien logiciel, avant Zoho" style={{ marginLeft: 6, fontSize: 11, fontWeight: 600, color: 'var(--c-muted)', border: '1px solid var(--c-border)', borderRadius: 10, padding: '1px 7px' }}>Autre CRM</span>
                      )}
                    </td>
                    <td className={inv.status === 'en_retard' && !inv.troc ? 'overdue' : ''} style={{ whiteSpace: 'nowrap' }}>{fmtDate(inv.due_date)}</td>
                    <td style={{ textAlign: 'right', fontWeight: 600 }}>{fmt(inv.total)}</td>
                    <td style={{ fontSize: 12, color: 'var(--c-muted)' }} title={inv.open_count > 1 ? `Ouvert ${inv.open_count} fois` : ''}>
                      {inv.last_opened_at ? `👁 ${fmtOpened(inv.last_opened_at)}` : '—'}
                    </td>
                    <td className="inv-arrow">›</td>
                  </tr>
                )
              })}
              {table.rows.length === 0 && (
                <tr><td colSpan={9} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px' }}>Aucune facture</td></tr>
              )}
            </tbody>
          </table>
          {more && <div ref={sentinelRef} style={{ padding: 10, textAlign: 'center', fontSize: 12, color: 'var(--c-faint)' }}>…</div>}
          {!complete && <div style={{ padding: 10, textAlign: 'center', fontSize: 12, color: 'var(--c-faint)' }}>Chargement des autres factures…</div>}
        </div>
      )}

      <BulkInvoiceBar items={picked} onClear={sel.clear} onDone={load} />
      {showNew && <NewInvoiceModal onClose={() => setShowNew(false)} />}
    </div>
  )
}

