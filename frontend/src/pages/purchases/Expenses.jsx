import { useState, useEffect } from 'react'
import { useSearchParams } from 'react-router-dom'
import useProgressiveList, { useReveal } from '../../hooks/useProgressiveList'
import api from '../../services/api'
import AutoRecurringToggle from '../../components/AutoRecurringToggle'
import { ReceiptDrop, openReceipt, LINE_CLASSES } from './Receipts'

// Trombone dessine (l'emoji 📎 s'affiche en « Clippy » avec des yeux sous Windows)
const Clip = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"
    style={{ verticalAlign: '-2px', marginRight: 4 }} aria-label="Reçu joint">
    <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
  </svg>
)
import {
  C, EMPTY, fmtMoney, fmtD, today, th, thR, td, tdR, headRow, rowStyle, Card, Modal, Field, Select, VendorPicker,
  CategorySelect, TaxTotals, Filters, TAX_CODES, TAX_MODES, FREQS, freqLabel, computeTaxes, useRefs, errText, DocumentsBox,
} from './common'
import { askConfirm, showAlert } from '../../components/Dialog'
import useTableSort from '../../hooks/useTableSort'
import { SortTh } from '../../components/SortableTable'
import DashStrip, { DashList, DashFilterBar, money, periodStart, inPeriod } from '../../components/DashStrip'
import { useLiveRefresh } from '../../services/live'

// TASK-057.1 : colonnes triables / filtrables
const EXPENSE_COLUMNS = {
  date: { value: e => e.expense_date, type: 'date' },
  category: { value: e => e.category_name },
  vendor: { value: e => e.vendor_name },
  description: { value: e => e.description },
  paid: { value: e => e.paid_through },
  amount: { value: e => e.total, type: 'number' },
}

const PAID_THROUGH = ["Compte de l'entreprise", 'Carte de crédit', "Remboursement d'employé", 'Petite caisse']

// Champs communs a une depense et a une depense periodique
function ExpenseFields({ f, set, refs, hidePaidBy }) {
  const t = computeTaxes([[parseFloat(f.amount) || 0, f.tax_code]], f.tax_mode)
  return (
    <>
      <div className="form-grid">
        <VendorPicker vendors={refs.vendors} value={f.vendor_id} onCreated={refs.reload}
          onChange={id => {
            const v = refs.vendors.find(x => x.id === id)
            set({ ...f, vendor_id: id, category_id: f.category_id || v?.default_category_id || null })
          }} />
        <Field label="Compte de dépense"><CategorySelect categories={refs.categories} value={f.category_id} onChange={v => set({ ...f, category_id: v })} /></Field>
      </div>
      <Field label="Description"><input value={f.description || ''} onChange={e => set({ ...f, description: e.target.value })} /></Field>
      <div className="form-grid">
        <Field label="Montant *"><input type="number" step="0.01" value={f.amount} onChange={e => set({ ...f, amount: e.target.value })} /></Field>
        <Field label="Le montant est"><Select value={f.tax_mode} onChange={v => set({ ...f, tax_mode: v })} options={TAX_MODES} /></Field>
        <Field label="Taxes"><Select value={f.tax_code} onChange={v => set({ ...f, tax_code: v })} options={TAX_CODES} /></Field>
        {!hidePaidBy && <Field label="Payé par">
          <input list="paid-through" value={f.paid_through || ''} onChange={e => set({ ...f, paid_through: e.target.value })} />
          <datalist id="paid-through">{PAID_THROUGH.map(p => <option key={p} value={p} />)}</datalist>
        </Field>}
      </div>
      <TaxTotals t={t} />
    </>
  )
}

const num = v => parseFloat(v)

// TASK-059 : tableau de bord des depenses (GET /v1/purchases/expenses/dashboard) ; chaque carte filtre la liste
function ExpensesDashboard({ active, onPick }) {
  const [d, setD] = useState(null)
  const load = () => api.get('/v1/purchases/expenses/dashboard').then(r => setD(r.data)).catch(() => {})
  useEffect(() => { load() }, [])
  useLiveRefresh(['expenses', 'expense_lines'], load)
  if (!d) return null
  const is = key => active?.key === key
  const pick = (key, label, extra) => onPick(is(key) ? null : { key, label, ...extra })
  const M = { from: periodStart.month() }
  return <DashStrip storageKey="expensesDashTab" tabs={[{ key: 'resume', label: 'Résumé', cards: [
    { key: 'mois', label: 'Dépensé ce mois-ci', value: money(d.month.amount), active: is('mois'), onClick: () => pick('mois', 'Ce mois-ci', M),
      sub: `${d.month.n} dépenses` },
    { key: 'prev', label: 'Mois passé', value: money(d.prev.amount), active: is('prev'), onClick: () => pick('prev', 'Mois passé', { from: periodStart.prev(), to: periodStart.month() }),
      sub: `${d.prev.n} dépenses` },
    { key: 'annee', label: 'Cette année', value: money(d.year.amount), active: is('annee'), onClick: () => pick('annee', 'Cette année', { from: periodStart.year() }),
      sub: `${d.year.n} dépenses` },
    { key: 'taxes', label: 'Taxes payées ce mois-ci', value: money(d.month.taxes), tone: 'green', sub: `TPS + TVQ · mois passé ${money(d.prev.taxes)}` },
    { key: 'cats', label: 'Comptes ce mois-ci', children: <DashList rows={d.by_category.map(c => ({
      key: c.category_id || 'x', name: `${c.name} (${c.n})`, value: money(c.amount), active: is(`c:${c.category_id}`),
      onClick: c.category_id ? () => pick(`c:${c.category_id}`, `${c.name} ce mois-ci`, { ...M, categoryId: c.category_id }) : undefined }))} /> },
  ] }]} />
}

export function PurchaseExpenses() {
  const refs = useRefs()
  const list = useProgressiveList('/v1/purchases/expenses')        // TASK-057 : 40 lignes avec la page, le reste en arriere-plan
  const rows = list.loading ? null : list.rows
  const setRows = list.setRows
  const [search, setSearch] = useState('')
  const [cat, setCat] = useState('')
  const [year, setYear] = useState('')
  const [dash, setDash] = useState(null)        // TASK-059
  const [edit, setEdit] = useState(null)
  const [error, setError] = useState('')
  const [docs, setDocs] = useState([])          // TASK-044.8 : documents de la depense ouverte
  const [pending, setPending] = useState([])    // fichiers glisses dans une nouvelle depense, ajoutes a l'enregistrement
  const load = list.reload
  const loadDocs = id => api.get(`/v1/purchases/expenses/${id}/documents`).then(r => setDocs(r.data))
  const [accounts, setAccounts] = useState([])   // TASK-044.10 : comptes (banque, carte) pour « Payé par »
  useEffect(() => { api.get('/v1/bank/accounts').then(r => setAccounts(r.data.filter(a => a.account_type !== 'petty_cash'))) }, [])
  const defaultCard = accounts.filter(a => a.account_type === 'credit_card').length === 1 ? accounts.find(a => a.account_type === 'credit_card') : null

  const years = [...new Set((rows || []).map(e => e.expense_date.slice(0, 4)))].sort().reverse()
  const q = search.trim().toLowerCase()
  const shown = (rows || [])
    .filter(e => !dash || (inPeriod(e.expense_date, dash) && (!dash.categoryId || e.category_id === dash.categoryId)))
    .filter(e => !cat || e.category_id === cat)
    .filter(e => !year || e.expense_date.startsWith(year))
    .filter(e => !q || [e.vendor_name, e.category_name, e.description, e.reference, e.paid_through, String(e.total)].some(x => (x || '').toLowerCase().includes(q)))
  const total = shown.reduce((s, e) => s + e.total, 0)

  function open(e) {
    setError(''); setPending([]); setDocs([])
    if (e?.id) loadDocs(e.id)
    setEdit(e ? { ...e } : { expense_date: today(), vendor_id: null, category_id: null, description: '', tax_mode: 'exclusive', tax_code: 'tps_tvq', amount: '',
      // TASK-044.10 : tout est paye par la carte, sauf exceptions (Philippe 2026-11-11)
      paid_through: defaultCard ? defaultCard.name : "Compte de l'entreprise", bank_account_id: defaultCard ? defaultCard.id : null, reference: '', notes: '' })
  }
  // ?open=<id> : ouvert depuis la fiche de la compagnie, onglet Transactions -> Comptes à payer (TASK-002.13)
  const [params, setParams] = useSearchParams()
  useEffect(() => {
    const id = params.get('open'), x = id && (rows || []).find(r => r.id === id)
    if (x) { open(x); setParams({}, { replace: true }) }
  }, [rows])
  async function save() {
    setError('')
    const body = { expense_date: edit.expense_date, vendor_id: edit.vendor_id, category_id: edit.category_id, description: edit.description || null,
      tax_mode: edit.tax_mode, tax_code: edit.tax_code, amount: num(edit.amount), paid_through: edit.paid_through || null,
      bank_account_id: edit.bank_account_id || null, reference: edit.reference || null, notes: edit.notes || null,
      lines: edit.lines?.length ? edit.lines.map(l => ({ line_class: l.line_class, description: l.description || null, amount: num(l.amount), tax_code: l.tax_code, category_id: l.category_id || null })) : null }
    if (!body.amount && !body.lines) { setError('Montant requis'); return }
    try {
      if (edit.id) await api.put(`/v1/purchases/expenses/${edit.id}`, body)
      else {
        const r = await api.post('/v1/purchases/expenses', body)
        if (pending.length) {
          const fd = new FormData()
          pending.forEach(f => fd.append('files', f))
          await api.post(`/v1/purchases/expenses/${r.data.id}/documents`, fd)
        }
      }
      setEdit(null); load()
    } catch (e) { setError(errText(e)) }
  }
  async function remove() {
    if (!await askConfirm('Supprimer cette dépense ?')) return
    await api.delete(`/v1/purchases/expenses/${edit.id}`)
    setEdit(null); load()
  }

  const table = useTableSort(shown, EXPENSE_COLUMNS, 'expenses')
  const revealed = useReveal(table.rows, 100, `${shown.length}|${table.resetKey}`)   // affichees au defilement, par 100
  return (
    <div className="page">
      <div className="page-header">
        <div><h1 className="page-title">Dépenses</h1><p className="page-sub">{shown.length} dépense{shown.length > 1 ? 's' : ''} · {fmtMoney(total)}</p></div>
        <button className="btn-primary" onClick={() => open(null)}>+ Nouvelle dépense</button>
      </div>
      <ExpensesDashboard active={dash} onPick={setDash} />
      <DashFilterBar dash={dash} count={shown.length} noun="dépense" onClear={() => setDash(null)} />
      <ReceiptDrop onExpenseCreated={load} />
      <div className="page-toolbar" style={{ gap: 10, flexWrap: 'wrap' }}>
        <input className="search-input" placeholder="Rechercher (fournisseur, description, montant)..." value={search} onChange={e => setSearch(e.target.value)} />
        <select value={cat} onChange={e => setCat(e.target.value)} style={{ maxWidth: 260 }}>
          <option value="">Tous les comptes de dépense</option>
          {refs.categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        <select value={year} onChange={e => setYear(e.target.value)}>
          <option value="">Toutes les années</option>
          {years.map(y => <option key={y} value={y}>{y}</option>)}
        </select>
      </div>
      <Card>
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', minWidth: 860, borderCollapse: 'collapse', fontSize: 13 }}>
            <thead><tr style={headRow}>
              <SortTh t={table} k="date" style={th}>Date</SortTh><SortTh t={table} k="category" style={th}>Compte de dépense</SortTh><SortTh t={table} k="vendor" style={th}>Fournisseur</SortTh><SortTh t={table} k="description" style={th}>Description</SortTh>
              <SortTh t={table} k="paid" style={th}>Payé par</SortTh><SortTh t={table} k="amount" style={thR}>Montant</SortTh>
            </tr></thead>
            <tbody>
              {rows === null && <tr><td colSpan={6} style={{ ...td, textAlign: 'center', color: C.muted }}>Chargement...</td></tr>}
              {revealed.shown.map(e => (
                <tr key={e.id} style={rowStyle} onClick={() => open(e)}>
                  <td style={{ ...td, whiteSpace: 'nowrap' }}>{fmtD(e.expense_date)}</td>
                  <td style={td}>{e.category_name || EMPTY}</td>
                  <td style={td}>{e.vendor_name || EMPTY}</td>
                  <td style={{ ...td, color: C.muted, maxWidth: 280 }}>{e.document_count ? <span title={`${e.document_count} document${e.document_count > 1 ? 's' : ''} attaché${e.document_count > 1 ? 's' : ''}`} style={{ whiteSpace: 'nowrap', marginRight: 6 }}><Clip /><sup style={{ fontWeight: 700, fontSize: 10, marginLeft: -3 }}>{e.document_count}</sup></span> : null}{e.description || EMPTY}{e.recurring_id ? ' ↺' : ''}{e.lines?.length > 1 ? ` (${e.lines.length} lignes)` : ''}</td>
                  <td style={{ ...td, fontSize: 12, color: C.muted }}>{e.paid_through || EMPTY}{e.card_to_repay > 0 ? <div style={{ color: C.red }}>à rembourser</div> : null}</td>
                  <td style={{ ...tdR, fontWeight: 600 }}>{fmtMoney(e.total)}</td>
                </tr>
              ))}
              {rows && !table.rows.length && <tr><td colSpan={6} style={{ ...td, textAlign: 'center', color: C.faint, padding: 24 }}>Aucune dépense.</td></tr>}
            </tbody>
          </table>
          {revealed.more && <div ref={revealed.sentinelRef} style={{ fontSize: 12, color: C.muted, padding: 8, textAlign: 'center' }}>…</div>}
          {!list.complete && <div style={{ fontSize: 12, color: C.muted, padding: 8, textAlign: 'center' }}>Chargement des autres dépenses…</div>}
        </div>
      </Card>

      {edit && (
        <Modal title={edit.id ? 'Dépense' : 'Nouvelle dépense'} width={640} actions={<>
          {edit.id && <button className="btn-danger" style={{ marginRight: 'auto' }} onClick={remove}>Supprimer</button>}
          <button className="btn-secondary" onClick={() => setEdit(null)}>Annuler</button>
          <button className="btn-primary" onClick={save}>Enregistrer</button>
        </>}>
          <div className="form-grid">
            <Field label="Date *"><input type="date" value={edit.expense_date} onChange={e => setEdit({ ...edit, expense_date: e.target.value })} /></Field>
            <Field label="Référence"><input value={edit.reference || ''} onChange={e => setEdit({ ...edit, reference: e.target.value })} /></Field>
          </div>
          {edit.lines?.length ? <ExpenseLinesFields f={edit} set={setEdit} refs={refs} /> : <ExpenseFields f={edit} set={setEdit} refs={refs} hidePaidBy />}
          <PaidBy f={edit} set={setEdit} accounts={accounts} />
          <DocumentsBox
            documents={edit.id ? docs : pending.map(f => ({ filename: f.name, size: f.size, source: 'pending' }))}
            onAdd={async files => {
              if (!edit.id) { setPending(p => [...p, ...files]); return }
              const fd = new FormData()
              files.forEach(f => fd.append('files', f))
              const r = await api.post(`/v1/purchases/expenses/${edit.id}/documents`, fd)
              setDocs(r.data); load()
            }}
            onOpen={d => openReceipt(d.id)}
            onRemove={async d => {
              if (!edit.id) { setPending(p => p.filter(f => f.name !== d.filename)); return }
              if (!await askConfirm(`Retirer le document « ${d.filename} » de cette dépense ?`)) return
              try { await api.delete(`/v1/purchases/expenses/${edit.id}/documents/${d.id}`); loadDocs(edit.id); load() } catch (e) { showAlert(errText(e)) }
            }}
            pendingNote={!edit.id && pending.length ? 'Ces documents seront ajoutés quand tu enregistreras la dépense.' : null} />
          <Field label="Notes"><textarea rows={2} value={edit.notes || ''} onChange={e => setEdit({ ...edit, notes: e.target.value })} /></Field>
          {error && <div style={{ color: C.red, fontSize: 13 }}>{error}</div>}
        </Modal>
      )}
    </div>
  )
}

// TASK-044.10 : « Payé par » = un compte (la carte de crédit, le compte de banque) ou un remboursement d'employé.
// Payée par la carte = à te rembourser tant qu'un remboursement de la carte ne la couvre pas.
function PaidBy({ f, set, accounts }) {
  const EMP = "Remboursement d'employé"
  const known = accounts.some(a => a.id === f.bank_account_id)
  const value = known ? `acc:${f.bank_account_id}` : f.paid_through === EMP ? 'emp' : f.paid_through ? 'other' : ''
  function change(v) {
    if (v.startsWith('acc:')) { const a = accounts.find(x => x.id === v.slice(4)); set({ ...f, bank_account_id: a.id, paid_through: a.name }) }
    else if (v === 'emp') set({ ...f, bank_account_id: null, paid_through: EMP })
  }
  const isCard = known && ['credit_card', 'reimbursement'].includes(accounts.find(a => a.id === f.bank_account_id)?.account_type)
  return (
    <Field label="Payé par">
      <select value={value} onChange={e => change(e.target.value)}>
        {!value && <option value="">—</option>}
        {accounts.map(a => <option key={a.id} value={`acc:${a.id}`}>{a.name}{a.account_type === 'credit_card' ? ' (carte de crédit)' : a.account_type === 'reimbursement' ? ' (payé de ma poche)' : ''}</option>)}
        <option value="emp">{EMP}</option>
        {value === 'other' && <option value="other">{f.paid_through}</option>}
      </select>
      {isCard && f.id && f.card_to_repay != null && (
        <div style={{ fontSize: 12, marginTop: 4, color: f.card_to_repay > 0 ? C.red : C.green }}>
          {f.card_to_repay > 0 ? `À te rembourser : ${fmtMoney(f.card_to_repay)}` : 'Remboursée (remboursement de la carte)'}
        </div>
      )}
    </Field>
  )
}

// Depense a plusieurs lignes (6 classes, nom de l'article en note) -- creee depuis un recu, modifiable
function ExpenseLinesFields({ f, set, refs }) {
  const setLine = (i, k, v) => set({ ...f, lines: f.lines.map((l, j) => j === i ? { ...l, [k]: v } : l) })
  return (
    <>
      <div className="form-grid">
        <VendorPicker vendors={refs.vendors} value={f.vendor_id} onCreated={refs.reload} onChange={id => set({ ...f, vendor_id: id })} />
        <Field label="Compte de dépense"><CategorySelect categories={refs.categories} value={f.category_id} onChange={v => set({ ...f, category_id: v })} /></Field>
      </div>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
        <thead><tr style={headRow}><th style={th}>Classe</th><th style={th}>Article (note)</th><th style={thR}>Montant</th><th style={th}>Taxes</th></tr></thead>
        <tbody>
          {f.lines.map((l, i) => (
            <tr key={i} style={{ borderBottom: `1px solid ${C.border}` }}>
              <td style={td}><select value={l.line_class} onChange={e => setLine(i, 'line_class', e.target.value)}>{LINE_CLASSES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></td>
              <td style={td}><input value={l.description || ''} style={{ width: '100%' }} onChange={e => setLine(i, 'description', e.target.value)} /></td>
              <td style={tdR}><input type="number" step="0.01" value={l.amount} style={{ width: 90, textAlign: 'right' }} onChange={e => setLine(i, 'amount', e.target.value)} /></td>
              <td style={td}><Select value={l.tax_code} onChange={v => setLine(i, 'tax_code', v)} options={TAX_CODES} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div style={{ fontSize: 13, textAlign: 'right' }}>Sous-total {fmtMoney(f.subtotal)} · TPS {fmtMoney(f.tps_amount)} · TVQ {fmtMoney(f.tvq_amount)} · <strong>Total {fmtMoney(f.total)}</strong>
        <div style={{ fontSize: 11, color: C.muted }}>Taxes lues sur le reçu ; recalculées seulement si vous changez un montant ou une taxe.</div></div>
    </>
  )
}

export function recurringState(r) {
  if (!r.is_active) return ['Inactive', C.faint]
  if (r.end_date && r.current_cycle_start > r.end_date) return ['Terminée', C.faint]
  return r.can_generate ? ['À enregistrer', '#D97706'] : ['Active', C.green]
}

// TASK-059 : tableau de bord des achats periodiques (depenses et factures fournisseurs periodiques), calcule sur la liste.
// Cout mensuel : montant ramene a un mois selon la frequence, actives seulement.
const PER_MONTH = { hebdomadaire: 52 / 12, mensuel: 1, bimestriel: 1 / 2, trimestriel: 1 / 3, biannuel: 1 / 6, annuel: 1 / 12 }
const in30 = () => { const d = new Date(); d.setDate(d.getDate() + 30); return d.toLocaleDateString('en-CA') }
const isLive = r => r.is_active && !(r.end_date && r.current_cycle_start > r.end_date)
export const RECUR_MATCH = {
  actives: isLive,
  dues: r => isLive(r) && r.can_generate,
  mois: r => isLive(r) && !r.can_generate && (r.next_date || r.current_cycle_start) <= in30(),
  arretees: r => !isLive(r),
}
export function RecurringPurchasesDashboard({ rows, active, onPick, noun, storageKey }) {
  const is = key => active?.key === key
  const pick = (key, label) => onPick(is(key) ? null : { key, label })
  const amt = r => Number(r.total ?? r.amount ?? 0)
  const of = k => rows.filter(RECUR_MATCH[k])
  const act = of('actives'), dues = of('dues'), mois = of('mois'), off = of('arretees')
  const sum = rs => rs.reduce((s, r) => s + amt(r), 0)
  const perMonth = act.reduce((s, r) => s + amt(r) * (PER_MONTH[r.frequency] || 1), 0)
  return <DashStrip storageKey={storageKey} tabs={[{ key: 'resume', label: 'Résumé', cards: [
    { key: 'actives', label: 'Coût par mois', value: money(perMonth), active: is('actives'), onClick: () => pick('actives', 'Actives'),
      sub: `${act.length} actives · ${money(perMonth * 12)} par année` },
    { key: 'dues', label: 'À enregistrer maintenant', value: money(sum(dues)), tone: dues.length ? 'red' : undefined, active: is('dues'),
      onClick: () => pick('dues', 'Cycle dû'), sub: `${dues.length} ${noun} dues` },
    { key: 'mois', label: 'Dans les 30 prochains jours', value: money(sum(mois)), active: is('mois'), onClick: () => pick('mois', 'Dans les 30 prochains jours'),
      sub: `${mois.length} ${noun}` },
    { key: 'arretees', label: 'Inactives ou terminées', value: off.length, active: is('arretees'), onClick: () => pick('arretees', 'Inactives ou terminées'), sub: 'ne reviennent plus' },
  ] }]} />
}

export function PurchaseRecurringExpenses() {
  const refs = useRefs()
  const [rows, setRows] = useState(null)
  const [edit, setEdit] = useState(null)
  const [error, setError] = useState('')
  const [dash, setDash] = useState(null)        // TASK-059
  const shownR = (rows || []).filter(r => !dash || RECUR_MATCH[dash.key](r))
  const load = () => api.get('/v1/purchases/recurring-expenses').then(r => setRows(r.data))
  useEffect(() => { load() }, [])

  async function generate(r, ev) {
    ev.stopPropagation()
    try { await api.post(`/v1/purchases/recurring-expenses/${r.id}/generate`); load() } catch (e) { showAlert(errText(e)) }
  }
  async function save() {
    setError('')
    const body = { name: edit.name, vendor_id: edit.vendor_id, category_id: edit.category_id, description: edit.description || null,
      tax_mode: edit.tax_mode, tax_code: edit.tax_code, amount: num(edit.amount), paid_through: edit.paid_through || null,
      frequency: edit.frequency, start_date: edit.start_date, end_date: edit.end_date || null, is_active: edit.is_active }
    if (!body.name?.trim() || !body.amount) { setError('Nom et montant requis'); return }
    try {
      if (edit.id) await api.put(`/v1/purchases/recurring-expenses/${edit.id}`, body)
      else await api.post('/v1/purchases/recurring-expenses', body)
      setEdit(null); load()
    } catch (e) { setError(errText(e)) }
  }
  async function remove() {
    if (!await askConfirm('Supprimer cette dépense périodique ? Les dépenses déjà enregistrées restent.')) return
    await api.delete(`/v1/purchases/recurring-expenses/${edit.id}`)
    setEdit(null); load()
  }

  return (
    <div className="page">
      <div className="page-header">
        <div><h1 className="page-title">Dépenses périodiques</h1><p className="page-sub">Une dépense qui revient (abonnement, assurance…) : « Enregistrer » crée la dépense du prochain cycle.</p></div>
        <button className="btn-primary" onClick={() => { setError(''); setEdit({ name: '', vendor_id: null, category_id: null, description: '', tax_mode: 'exclusive', tax_code: 'tps_tvq', amount: '', paid_through: "Compte de l'entreprise", frequency: 'mensuel', start_date: today(), end_date: '', is_active: true }) }}>+ Nouvelle dépense périodique</button>
      </div>
      <AutoRecurringToggle settingKey="recurring_auto_purchases" onText="Chaque cycle dû est créé tout seul (vérifié toutes les 30 minutes), le plus ancien d'abord." offText="Cliquez « Créer » / « Enregistrer » pour chaque cycle." />
      {rows && <RecurringPurchasesDashboard rows={rows} active={dash} onPick={setDash} noun="dépenses" storageKey="rexpDashTab" />}
      <DashFilterBar dash={dash} count={shownR.length} noun="périodique" onClear={() => setDash(null)} />
      <Card>
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', minWidth: 880, borderCollapse: 'collapse', fontSize: 13 }}>
            <thead><tr style={headRow}>
              <th style={th}>Début</th><th style={th}>Fin</th><th style={th}>Nom</th><th style={th}>Fournisseur</th><th style={th}>Fréquence</th>
              <th style={th}>Prochaine</th><th style={th}>Statut</th><th style={thR}>Montant</th><th style={th}></th>
            </tr></thead>
            <tbody>
              {rows === null && <tr><td colSpan={9} style={{ ...td, textAlign: 'center', color: C.muted }}>Chargement...</td></tr>}
              {shownR.map(r => {
                const [sl, sc] = recurringState(r)
                return (
                  <tr key={r.id} style={rowStyle} onClick={() => { setError(''); setEdit({ ...r, end_date: r.end_date || '' }) }}>
                    <td style={{ ...td, whiteSpace: 'nowrap' }}>{fmtD(r.start_date)}</td>
                    <td style={{ ...td, whiteSpace: 'nowrap' }}>{r.end_date ? fmtD(r.end_date) : 'Sans fin'}</td>
                    <td style={{ ...td, fontWeight: 600 }}>{r.name}</td>
                    <td style={td}>{r.vendor_name || EMPTY}</td>
                    <td style={td}>{freqLabel(r.frequency)}</td>
                    <td style={{ ...td, whiteSpace: 'nowrap' }}>{fmtD(r.next_date)}</td>
                    <td style={{ ...td, color: sc, fontWeight: 600, fontSize: 12 }}>{sl}</td>
                    <td style={{ ...tdR, fontWeight: 600 }}>{fmtMoney(r.total)}</td>
                    <td style={td}>{r.is_active && r.can_generate && <button className="btn-primary" style={{ padding: '3px 10px', fontSize: 12 }} onClick={ev => generate(r, ev)}>Enregistrer</button>}</td>
                  </tr>
                )
              })}
              {rows && !rows.length && <tr><td colSpan={9} style={{ ...td, textAlign: 'center', color: C.faint, padding: 24 }}>Aucune dépense périodique.</td></tr>}
            </tbody>
          </table>
        </div>
      </Card>

      {edit && (
        <Modal title={edit.id ? `Dépense périodique — ${edit.name}` : 'Nouvelle dépense périodique'} width={640} actions={<>
          {edit.id && <button className="btn-danger" style={{ marginRight: 'auto' }} onClick={remove}>Supprimer</button>}
          <button className="btn-secondary" onClick={() => setEdit(null)}>Annuler</button>
          <button className="btn-primary" onClick={save}>Enregistrer</button>
        </>}>
          <Field label="Nom *"><input value={edit.name} onChange={e => setEdit({ ...edit, name: e.target.value })} /></Field>
          <div className="form-grid">
            <Field label="Date de début *"><input type="date" value={edit.start_date} onChange={e => setEdit({ ...edit, start_date: e.target.value })} /></Field>
            <Field label="Date de fin (optionnelle)"><input type="date" value={edit.end_date || ''} onChange={e => setEdit({ ...edit, end_date: e.target.value })} /></Field>
            <Field label="Fréquence"><Select value={edit.frequency} onChange={v => setEdit({ ...edit, frequency: v })} options={FREQS} /></Field>
            <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 14, marginTop: 22 }}>
              <input type="checkbox" checked={edit.is_active} onChange={e => setEdit({ ...edit, is_active: e.target.checked })} /> Active
            </label>
          </div>
          <ExpenseFields f={edit} set={setEdit} refs={refs} />
          {error && <div style={{ color: C.red, fontSize: 13 }}>{error}</div>}
        </Modal>
      )}
    </div>
  )
}
