import { useState, useEffect, useRef, Fragment } from 'react'
import { CallButton } from '../components/Phone'
import { useBack } from '../components/navTrail'
import EntityLink, { InvoiceLinks } from '../components/EntityLink'
import { useParams, useNavigate, useSearchParams } from 'react-router-dom'
import api, { getToken } from '../services/api'
import { useLiveRefresh } from '../services/live'
const FIN_TABLES = ['invoices', 'client_payments', 'payment_allocations', 'credit_allocations', 'bills', 'vendor_payments', 'barter_exchanges', 'barter_deductions', 'devis']   // TASK-058
import { createChecked } from '../utils/duplicates'
import Autocomplete from '../components/Autocomplete'
import PaymentModal from '../components/PaymentModal'
import InvoiceDetail from './InvoiceDetail'
import EntenteView from './entente/EntenteView'
import NewTicketModal from '../components/NewTicketModal'
import NewInvoiceModal from '../components/NewInvoiceModal'
import NewTaskModal from '../components/NewTaskModal'
import QuickNewContact from '../components/QuickNewContact'
import JournalFeed from '../components/JournalFeed'
import PhoneOptionsEditor from '../components/PhoneOptionsEditor'
import TelephonyTab, { E911AddressesSection } from './telephony/TelephonyTab'
import BarterTab from './barter/BarterTab'
import useFeatures from '../hooks/useFeatures'
import useRowSelection from '../hooks/useRowSelection'
import BulkInvoiceBar from '../components/BulkInvoiceBar'
import { contrastText } from '../utils/color'
import StatusSelector from '../components/StatusSelector'
import './CompanyDetail.css'
import MailBrowser from '../components/MailBrowser'
import ConnectivityPanel from '../components/ConnectivityPanel'
import BranchSection, { ParentBadge } from '../components/BranchSection'
import { todayIso, parseDay } from '../utils/date'
import { askConfirm, showAlert } from '../components/Dialog'
import FormerInfoSection, { RenameCompanyModal } from '../components/FormerInfoSection'
import ConversationsSection from '../components/ConversationsSection'
import MergeModal from '../components/MergeModal'
import AssistTab from '../components/AssistTab'
import CompanyPayables, { usePayables } from './purchases/CompanyPayables'

// Ordre voulu par Philippe (2026-10-14 ; Conversations entre Inventaire et Photos le 2026-11-01) ; CDR est dans Téléphonie
// TASK-060 (2026-11-16) : Assistance (session ponctuelle par code) apres Inventaire
const TABS = ['Général', 'Tickets', 'Contacts', 'Courriels', 'Téléphonie', 'Transactions', 'Entente', 'Inventaire', 'Assistance', 'Conversations', 'Photos', 'Journal']
const TAB_SLUGS = ['general', 'tickets', 'contacts', 'courriels', 'telephonie', 'transactions', 'entente', 'inventaire', 'assistance', 'conversations', 'photos', 'journal']

// ── Inline field ──────────────────────────────────────────────────────────────
function InlineField({ label, value, display, onSave, type = 'text', options, multiline, call }) {
  const [active, setActive] = useState(false)
  const [val, setVal] = useState(value ?? '')
  const [saving, setSaving] = useState(false)
  const inputRef = useRef()

  useEffect(() => { setVal(value ?? '') }, [value])
  useEffect(() => { if (active && inputRef.current) inputRef.current.focus() }, [active])

  async function confirm() {
    setSaving(true)
    // TASK-003.10 : refusé (ex. courriel invalide, fenêtre déjà affichée) -> la saisie reste ouverte pour la corriger
    try { await onSave(val === '' ? null : val); setActive(false) } catch { /* reste en modification */ } finally { setSaving(false) }
  }
  function cancel() { setVal(value ?? ''); setActive(false) }

  const rendered = display ?? value
  return (
    <div className={`ifield${active ? ' ifield-active' : ''}`}>
      <div className="ifield-label">{label}</div>
      {active ? (
        <div className="ifield-edit">
          {options ? (
            <select ref={inputRef} value={val ?? ''} onChange={e => setVal(e.target.value)}>
              {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          ) : multiline ? (
            <textarea ref={inputRef} value={val ?? ''} onChange={e => setVal(e.target.value)} rows={3} />
          ) : (
            <input ref={inputRef} type={type} value={val ?? ''} onChange={e => setVal(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter' && !multiline) confirm(); if (e.key === 'Escape') cancel() }} />
          )}
          <button className="ifield-ok" onClick={confirm} disabled={saving} title="Confirmer">✓</button>
          <button className="ifield-x" onClick={cancel} title="Annuler">✕</button>
        </div>
      ) : (
        <div className="ifield-view" onClick={() => setActive(true)} title="Cliquer pour modifier">
          {rendered ? <span className="ifield-value">{rendered}</span> : <span className="ifield-empty">Non indiqué</span>}
          {call && value && <CallButton number={value} />}
          <span className="ifield-pencil">✎</span>
        </div>
      )}
    </div>
  )
}

// ── Vendor autocomplete field ─────────────────────────────────────────────────
function VendorField({ company, contacts, onSave }) {
  const [editing, setEditing] = useState(false)
  const items = contacts.map(c => ({ id: c.id, label: `${c.first_name} ${c.last_name}`.trim(), sub: c.email || '' }))
  const vendorName = company.vendor ? `${company.vendor.first_name} ${company.vendor.last_name}`.trim() : null

  if (!editing) {
    return (
      <div className="ifield">
        <div className="ifield-label">Vendeur</div>
        <div className="ifield-view" onClick={() => setEditing(true)}>
          {vendorName ? <span className="ifield-value">{vendorName}</span> : <span className="ifield-empty">Non indiqué</span>}
          <span className="ifield-pencil">✎</span>
        </div>
      </div>
    )
  }

  return (
    <div className="ifield ifield-active">
      <div className="ifield-label">Vendeur</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Autocomplete
          items={items}
          value={company.vendor ? { id: company.vendor.contact_id, label: vendorName } : null}
          onSelect={async contact => { if (contact) { await onSave(contact.id); setEditing(false) } }}
          placeholder="Rechercher un contact..."
          autoFocus
        />
        <div style={{ display: 'flex', gap: 8 }}>
          {company.vendor_id && (
            <button onClick={async () => { await onSave(null); setEditing(false) }}
              style={{ fontSize: 12, color: '#DC2626', background: 'none', border: '1px solid #FCA5A5', borderRadius: 5, cursor: 'pointer', padding: '3px 8px' }}>
              Retirer
            </button>
          )}
          <button className="ifield-x" onClick={() => setEditing(false)}>✕</button>
        </div>
      </div>
    </div>
  )
}

const RATE_INPUT = { width: 80, minWidth: 0, fontFamily: 'inherit', fontSize: 14, color: 'var(--c-text)', background: 'var(--c-surface)', border: '1.5px solid var(--c-border-strong)', borderRadius: 6, padding: '7px 8px' }
// ── Commission du vendeur pour ce client (TASK-007.3) ─────────────────────────
function VendorCommissionField({ company, onSave }) {
  const [rep, setRep] = useState(undefined)
  const [custom, setCustom] = useState('')
  const [msg, setMsg] = useState(null)
  useEffect(() => {
    setRep(undefined)
    if (company.vendor_id) api.get(`/v1/sales-reps/by-contact/${company.vendor_id}`).then(r => setRep(r.data)).catch(() => setRep(null))
  }, [company.vendor_id])
  useEffect(() => { setCustom(company.vendor_rate != null ? String(company.vendor_rate) : '') }, [company.vendor_rate])
  if (!company.vendor_id || rep === undefined) return null
  if (!rep) return <div style={{ fontSize: 12, color: 'var(--c-faint)', margin: '-4px 0 10px' }}>Ce contact n'a pas de commission (Employés › Vendeurs pour l'ajouter).</div>
  const base = company.vendor_support ? rep.rate : rep.referral_rate
  const saved = company.vendor_rate != null ? String(company.vendor_rate) : ''
  async function saveRate() {
    setMsg(null)
    try { await onSave('vendor_rate', custom === '' ? null : parseFloat(custom)); setMsg('Enregistré') }
    catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }
  return (
    <div className="ifield">
      <div className="ifield-label">Commission du vendeur</div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', fontSize: 13 }}>
        <select value={company.vendor_support ? 's' : 'r'} onChange={e => onSave('vendor_support', e.target.value === 's')} style={{ flex: '1 1 200px', minWidth: 0 }}>
          <option value="s">Avec support du vendeur ({rep.rate} %)</option>
          <option value="r">Sans support, référence ({rep.referral_rate} %)</option>
        </select>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flex: '1 1 200px', minWidth: 0 }}>
          <input type="number" step="0.1" min="0" max="100" value={custom} placeholder={String(base)} onChange={e => setCustom(e.target.value)}
            style={RATE_INPUT} title="Vide = taux du vendeur" />
          <span style={{ color: custom === '' ? 'var(--c-faint)' : '#B45309', whiteSpace: 'nowrap' }}>% {custom === '' ? '(taux du vendeur)' : 'personnalisé'}</span>
          {custom !== saved && <button className="ifield-ok" onClick={saveRate} title="Confirmer">✓</button>}
        </div>
        {msg && <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>{msg}</span>}
      </div>
    </div>
  )
}

// Ce que ses gens font (TASK-002.18, Philippe 2026-11-02 : « que les fonctions des contacts se voient dans l'entreprise,
// comme ça ça compléterait le profil, chaque contact ajouterait aux forces de l'entreprise sans doublon ») : lecture seule,
// une fois chacune, survol = qui ; elles se changent sur la fiche de chaque contact.
function CompanySpecialties({ companyId, onOpenContacts }) {
  const [rows, setRows] = useState(null)
  useEffect(() => { api.get(`/v1/companies/${companyId}/specialties`).then(r => setRows(r.data)).catch(() => setRows([])) }, [companyId])
  if (!rows) return null
  return (
    <div className="ifield-full">
      <div className="ifield-label">Spécialités de ses contacts</div>
      {rows.length === 0 ? <span style={{ color: 'var(--c-faint)', fontSize: 13 }}>Aucune (elles viennent des pastilles contact de ses contacts)</span> : (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {rows.map(s => (
            <span key={s.id} onClick={onOpenContacts} title={s.contacts.map(c => c.name).join(', ')}
              style={{ background: s.color || '#6B7280', color: contrastText(s.color || '#6B7280'), borderRadius: 12, padding: '2px 9px', fontSize: 11,
                       fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.3, cursor: 'pointer', whiteSpace: 'nowrap' }}>
              {s.name}{s.contacts.length > 1 ? ` · ${s.contacts.length}` : ''}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

// ── New company form (full form, used only for creation) ──────────────────────
const EMPTY = {
  name: '', legal_name: '', account_number: '', neq: '', website: '',
  industry: '', shareholder_type: '', employee_count: '', annual_revenue: '',
  notes_internal: '', internal_manager_id: '',
  currency: 'CAD', exchange_rate: 1,
  is_taxable: true, tax_country: 'CA', tax_province: 'QC',
  tps_rate: 5.0, tvq_rate: 9.975,
  status_ids: [],
}

function NewCompanyForm({ managers, statuses, onCreated }) {
  const [form, setForm] = useState(EMPTY)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const navigate = useNavigate()

  function f(k, v) { setForm(p => ({ ...p, [k]: v })) }
  function toggleStatus(sid) {
    setForm(p => ({
      ...p,
      status_ids: p.status_ids.includes(sid) ? p.status_ids.filter(x => x !== sid) : [...p.status_ids, sid]
    }))
  }

  async function save() {
    if (!form.name.trim()) { setError('Le nom est requis'); return }
    setSaving(true); setError('')
    try {
      const payload = {
        ...form,
        employee_count: form.employee_count === '' ? null : Number(form.employee_count),
        annual_revenue: form.annual_revenue === '' ? null : Number(form.annual_revenue),
        internal_manager_id: form.internal_manager_id || null,
        exchange_rate: Number(form.exchange_rate),
        tps_rate: Number(form.tps_rate),
        tvq_rate: Number(form.tvq_rate),
      }
      const res = await createChecked('/v1/companies', payload)   // deja dans ERPCRM ? (TASK-003.3)
      if (res) navigate(res.go || `/companies/${res.created.id}`, { replace: true })
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur')
    } finally { setSaving(false) }
  }

  const combinedTax = (Number(form.tps_rate) + Number(form.tvq_rate)).toFixed(3)

  return (
    <div className="new-form">
      {error && <div className="form-error">{error}</div>}
      <div className="form-grid">
        <div className="form-group full">
          <label>Pastilles</label>
          <div className="status-selector">
            {statuses.map(s => (
              <button key={s.id} type="button"
                className={`status-option${form.status_ids.includes(s.id) ? ' selected' : ''}`}
                style={{ '--sc': s.color, '--sc-text': contrastText(s.color) }}
                onClick={() => toggleStatus(s.id)}>
                {s.name}
              </button>
            ))}
          </div>
        </div>
        <div className="form-group"><label>Nom *</label><input value={form.name} onChange={e => f('name', e.target.value)} /></div>
        <div className="form-group"><label>Nom légal</label><input value={form.legal_name} onChange={e => f('legal_name', e.target.value)} /></div>
        <div className="form-group"><label>No compte (tenant)</label><input value={form.account_number} onChange={e => f('account_number', e.target.value)} placeholder="ex: t1001" /></div>
        <div className="form-group"><label>NEQ</label><input value={form.neq} onChange={e => f('neq', e.target.value)} /></div>
        <div className="form-group">
          <label>Gestionnaire</label>
          <select value={form.internal_manager_id} onChange={e => f('internal_manager_id', e.target.value)}>
            <option value="">— Aucun —</option>
            {managers.map(m => <option key={m.id} value={m.id}>{m.full_name}</option>)}
          </select>
        </div>
        <div className="form-group"><label>Secteur</label><input value={form.industry} onChange={e => f('industry', e.target.value)} /></div>
        <div className="form-group"><label>Type d'actionnariat</label><input value={form.shareholder_type} onChange={e => f('shareholder_type', e.target.value)} /></div>
        <div className="form-group"><label>Employés</label><input type="number" value={form.employee_count} onChange={e => f('employee_count', e.target.value)} /></div>
        <div className="form-group"><label>Chiffre d'affaires ($)</label><input type="number" value={form.annual_revenue} onChange={e => f('annual_revenue', e.target.value)} /></div>
        <div className="form-group"><label>Site web</label><input value={form.website} onChange={e => f('website', e.target.value)} /></div>
        <div className="form-group full"><label>Notes internes</label><textarea rows={3} value={form.notes_internal} onChange={e => f('notes_internal', e.target.value)} /></div>
        <div className="form-section-title full">Profil fiscal</div>
        <div className="form-group">
          <label>Devise</label>
          <select value={form.currency} onChange={e => f('currency', e.target.value)}>
            <option value="CAD">CAD — Dollar canadien</option>
            <option value="USD">USD — Dollar américain</option>
          </select>
        </div>
        <div className="form-group"><label>Taux de change</label><input type="number" step="0.0001" value={form.exchange_rate} onChange={e => f('exchange_rate', e.target.value)} /></div>
        <div className="form-group">
          <label>Pays fiscal</label>
          <select value={form.tax_country} onChange={e => f('tax_country', e.target.value)}>
            <option value="CA">Canada</option><option value="US">États-Unis</option>
          </select>
        </div>
        <div className="form-group">
          <label>Province fiscale</label>
          <select value={form.tax_province} onChange={e => f('tax_province', e.target.value)}>
            <option value="QC">Québec</option><option value="ON">Ontario</option>
            <option value="BC">Colombie-Britannique</option><option value="AB">Alberta</option>
          </select>
        </div>
        <div className="form-group"><label>TPS (%)</label><input type="number" step="0.001" value={form.tps_rate} onChange={e => f('tps_rate', e.target.value)} /></div>
        <div className="form-group"><label>TVQ (%)</label><input type="number" step="0.001" value={form.tvq_rate} onChange={e => f('tvq_rate', e.target.value)} /></div>
        <div className="form-group">
          <label>Client taxable</label>
          <select value={form.is_taxable ? 'true' : 'false'} onChange={e => f('is_taxable', e.target.value === 'true')}>
            <option value="true">Oui</option><option value="false">Non</option>
          </select>
        </div>
        <div className="form-group"><label>Taux combiné</label><div className="computed-field">{combinedTax} %</div></div>
      </div>
      <div className="new-form-actions">
        <button className="btn-secondary" onClick={() => navigate('/companies')}>Annuler</button>
        <button className="btn-primary" onClick={save} disabled={saving}>{saving ? 'Création...' : 'Créer la compagnie'}</button>
      </div>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────
// ── Vue financiere et transactions (TASK-002.2) ──────────────────────────────
// Montants calcules par GET /companies/{id}/finance : regle = paiements confirmes + avoirs appliques.
function money(v) {
  return Number(v || 0).toLocaleString('fr-CA', { style: 'currency', currency: 'CAD' })
}
function fmtD(d) {
  return d ? new Date(d + 'T00:00:00').toLocaleDateString('fr-CA') : '—'
}

function FinanceOverview({ companyId, onOpen, ledgers = ['receivables'], onOpenPayables }) {
  const [f, setF] = useState(null)
  const [ap, setAp] = useState(null)      // comptes à payer (TASK-002.13 étape 2), seulement pour un fournisseur
  const receivable = ledgers.includes('receivables'), payable = ledgers.includes('payables')
  const loadF = () => api.get(`/v1/companies/${companyId}/finance`).then(r => setF(r.data.summary))
  useEffect(() => { loadF() }, [companyId])
  useLiveRefresh(FIN_TABLES, loadF)            // TASK-058
  useEffect(() => { if (payable) api.get(`/v1/companies/${companyId}/payables`, { params: { summary_only: true } }).then(r => setAp(r.data.summary)).catch(() => setAp(null)) }, [companyId, payable])
  if (!f) return null
  const card = (label, value, sub, opts = {}) => (
    <div className={`cd-fin-card${opts.onClick ? ' clickable' : ''}`} onClick={opts.onClick}
      style={opts.alert ? { borderColor: '#FCA5A5', background: 'var(--c-tint-red)' } : undefined}>
      <div className="cd-fin-label">{label}</div>
      <div className="cd-fin-value" style={opts.color ? { color: opts.color } : undefined}>{value}</div>
      {sub && <div className="cd-fin-sub">{sub}</div>}
    </div>
  )
  const apCard = payable && ap && card('À payer', money(ap.balance_due),
    ap.overdue > 0 ? `dont ${money(ap.overdue)} en retard (${ap.overdue_count})` : (ap.balance_due > 0 ? 'Voir les comptes à payer' : 'Rien à payer'),
    { color: ap.overdue > 0 ? '#DC2626' : (ap.balance_due > 0 ? 'var(--c-text)' : '#059669'), alert: ap.overdue > 0, onClick: onOpenPayables })
  if (!receivable) return apCard ? <div className="cd-fin-row">{apCard}</div> : null
  return (
    <div className="cd-fin-row">
      {apCard}
      {card('Solde dû', money(f.balance_due), f.balance_due > 0 ? 'Voir les factures ouvertes' : 'Rien à recevoir',
        { color: f.balance_due > 0 ? 'var(--c-text)' : '#059669', onClick: () => onOpen('ouvertes') })}
      {f.overdue > 0 && card('En retard', money(f.overdue),
        `${f.overdue_count} facture${f.overdue_count > 1 ? 's' : ''} · la plus vieille : ${f.oldest_overdue_days} j`,
        { color: '#DC2626', alert: true, onClick: () => onOpen('retard') })}
      {f.credits_available > 0 && card('Avoirs disponibles', money(f.credits_available), 'À appliquer sur ses factures',
        { color: '#D97706', onClick: () => onOpen('avoirs') })}
      {f.payment_credit > 0 && card('Crédit du client', money(f.payment_credit), 'Reçu en trop : paiera sa prochaine facture',
        { color: '#D97706' })}
      {/* « Facturé / Payé de l'exercice » retiré de la fiche (Philippe, 2026-10-21 : « ça c'est des infos pour fiscalité ») */}
      {card('Dernier paiement', f.last_payment ? money(f.last_payment.amount) : '—',
        f.last_payment ? `${fmtD(f.last_payment.date)} · ${f.last_payment.method}` : 'Aucun paiement')}
    </div>
  )
}

function CompanyDetailsSection({ c, saveField }) {
  const fields = [c.neq, c.industry, c.shareholder_type, c.employee_count, c.annual_revenue, c.website]
  const filled = fields.filter(v => v !== null && v !== undefined && v !== '').length
  const [open, setOpen] = useState(false)
  return (
    <div style={{ marginTop: 24 }}>
      <div className="ifield-section-title" style={{ cursor: 'pointer', userSelect: 'none' }} onClick={() => setOpen(!open)}>
        {open ? '▾' : '▸'} Détails de l'entreprise <span style={{ textTransform: 'none', fontWeight: 400 }}>({filled}/{fields.length} remplis)</span>
      </div>
      {open && (
        <div className="ifields-grid">
          <InlineField label="NEQ" value={c.neq} onSave={v => saveField('neq', v)} />
          <InlineField label="Secteur d'activité" value={c.industry} onSave={v => saveField('industry', v)} />
          <InlineField label="Type d'actionnariat" value={c.shareholder_type} onSave={v => saveField('shareholder_type', v)} />
          <InlineField label="Nombre d'employés" value={c.employee_count != null ? String(c.employee_count) : ''} type="number" onSave={v => saveField('employee_count', v ? Number(v) : null)} />
          <InlineField label="Chiffre d'affaires ($)" value={c.annual_revenue != null ? String(c.annual_revenue) : ''} type="number" onSave={v => saveField('annual_revenue', v ? Number(v) : null)} />
          <InlineField label="Site web" value={c.website} onSave={v => saveField('website', v)} />
        </div>
      )}
    </div>
  )
}

// Statut de paiement lisible : on voit d'un coup d'oeil ce qui est paye ou non
function payState(t) {
  if (t.status === 'brouillon') return { label: 'Brouillon', color: '#6B7280' }
  if (t.offered) return { label: 'Offerte', color: '#8B5CF6' }      // TASK-005.22
  if (t.status === 'annulee') return { label: 'Annulée', color: '#9CA3AF' }
  if (t.kind === 'credit') return t.remaining > 0.005 ? { label: 'Avoir ouvert', color: '#D97706' } : { label: 'Avoir appliqué', color: '#059669' }
  if (t.remaining <= 0.005) return { label: t.credited >= t.total - 0.005 ? 'Créditée' : 'Payée', color: '#059669' }
  if (t.troc) return { label: 'Troc', color: '#A855F7' }          // TASK-005.41 : dette en troc, jamais en retard
  if (t.overdue) return { label: t.paid > 0 ? 'En retard (partielle)' : 'En retard', color: '#DC2626' }
  if (t.paid > 0) return { label: 'Partiellement payée', color: '#D97706' }
  return { label: 'Non payée', color: 'var(--brand)' }
}

const TX_FILTERS = [['', 'Tout'], ['ouvertes', 'Non payées'], ['payees', 'Payées'], ['retard', 'En retard'], ['avoirs', 'Avoirs'], ['paiements', 'Paiements']]

// Entente du client (TASK-005.26, remplace « Échanges ») : sans frais de retard, ses factures periodiques et leur pause ;
// les anciens echanges (troc) restent consultables
function EntenteTab({ company, onRefresh, showBarter, onOpenInvoice }) {
  const [showOld, setShowOld] = useState(false)
  const old = showBarter ? (
    <div>
      <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setShowOld(o => !o)}>{showOld ? '▾' : '▸'} Anciens échanges (troc)</button>
      {showOld && <div style={{ marginTop: 10 }}><BarterTab companyId={company.id} companyName={company.name} /></div>}
    </div>) : null
  return <EntenteView company={company} onRefresh={onRefresh} onOpenInvoice={onOpenInvoice} oldExchanges={old} />
}

// Paiements recus du client (TASK-002.9) : date, montant, factures payees, depot BNC, cheques -- clic = fiche du paiement
function ClientPaymentsList({ companyId, onOpen }) {
  const [rows, setRows] = useState(null)
  useEffect(() => { api.get('/v1/payments', { params: { company_id: companyId } }).then(r => setRows(r.data)) }, [companyId])
  if (!rows) return <div className="loading">Chargement...</div>
  const SRC = { zoho_import: 'Paiement antérieur', portal: 'Déclaré au portail', manual: 'Encaissé à la main', bank_import: 'Banque', gateway: 'Paiement en ligne', interac_email: 'Courriel Interac', barter: 'Troc' }
  return (
    <table className="cd-tx-table">
      <thead><tr><th>Date</th><th>Paie</th><th>Mode</th><th>Origine</th><th>Chèque</th><th style={{ textAlign: 'right' }}>Montant</th></tr></thead>
      <tbody>
        {rows.map(p => (
          <tr key={p.id} className="cd-tx-row" onClick={() => onOpen(p.id)} style={p.status === 'confirmed' ? undefined : { color: 'var(--c-faint)' }}>
            <td style={{ whiteSpace: 'nowrap' }}>{fmtD(p.received_at)}</td>
            <td style={{ fontWeight: 600 }}>{p.lost_invoice ? `Facture perdue (ancien logiciel)${p.lost_invoice_number ? ` #${p.lost_invoice_number}` : ''}` : <InvoiceLinks invoices={p.invoices} empty="Aucune facture" />}</td>
            <td>{p.method_name}</td>
            <td style={{ fontSize: 12, color: 'var(--c-muted)' }}>{SRC[p.source] || p.source}{p.bank_matched ? ' · vu en banque' : ''}{p.status !== 'confirmed' ? ` · ${p.status}` : ''}</td>
            <td>{p.document_count > 0 ? <span className="cd-tx-badge" style={{ color: '#2563EB', borderColor: '#2563EB' }}>{p.document_count > 1 ? `${p.document_count} pièces` : 'Chèque'}</span> : ''}</td>
            <td style={{ textAlign: 'right', whiteSpace: 'nowrap', fontWeight: 600 }}>{money(p.amount)}</td>
          </tr>
        ))}
        {rows.length === 0 && <tr><td colSpan={6} className="empty-tab">Aucun paiement</td></tr>}
      </tbody>
    </table>
  )
}

// État de compte (TASK-005.31) : période des paiements, aperçu PDF, envoi au courriel de facturation. Fermé par ses boutons.
function StatementModal({ companyId, onClose }) {
  const today = new Date().toISOString().slice(0, 10)
  const ago = new Date(Date.now() - 90 * 86400000).toISOString().slice(0, 10)
  const [start, setStart] = useState(ago)
  const [end, setEnd] = useState(today)
  const [data, setData] = useState(null)
  const [to, setTo] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  useEffect(() => {
    api.get(`/v1/companies/${companyId}/statement`, { params: { start, end } }).then(r => { setData(r.data); setTo(t => t || r.data.company.billing_email || '') })
  }, [companyId, start, end])
  useEffect(() => { if (!to) api.get(`/v1/companies/${companyId}/email-recipients`).then(r => setTo(t => t || r.data[0]?.email || '')).catch(() => {}) }, [companyId])
  async function preview() {
    const r = await api.get(`/v1/companies/${companyId}/statement/pdf`, { params: { start, end }, responseType: 'blob' })
    window.open(URL.createObjectURL(r.data), '_blank')
  }
  async function send() {
    setBusy(true); setMsg('')
    try { const r = await api.post(`/v1/companies/${companyId}/statement/send`, { to, start, end }); setMsg(`Envoyé à ${r.data.sent.join(', ')}`) }
    catch (e) { setMsg(e.response?.data?.detail || 'Envoi impossible') } finally { setBusy(false) }
  }
  const money = v => (v ?? 0).toLocaleString('fr-CA', { style: 'currency', currency: 'CAD' })
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ maxWidth: 620 }} onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">État de compte</h3>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, marginBottom: 10 }}>
          Paiements reçus du <input type="date" value={start} onChange={e => setStart(e.target.value)} /> au <input type="date" value={end} onChange={e => setEnd(e.target.value)} />
        </div>
        {data ? (
          <div style={{ fontSize: 14, marginBottom: 10 }}>
            <div>{data.invoices.length} facture{data.invoices.length > 1 ? 's' : ''} à payer : <b>{money(data.owed)}</b>{data.credits > 0 ? ` · avoirs ${money(data.credits)}` : ''} · <b>solde {money(data.balance)}</b></div>
            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 12, color: 'var(--c-muted)', marginTop: 4 }}>
              {Object.entries(data.aging_labels).map(([k, l]) => <span key={k}>{l} : {money(data.aging[k])}</span>)}
            </div>
            <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 4 }}>{data.payments.length} paiement{data.payments.length > 1 ? 's' : ''} reçu{data.payments.length > 1 ? 's' : ''} dans la période</div>
          </div>
        ) : <div className="loading">Chargement…</div>}
        <div className="form-group">
          <label className="ifield-label">Envoyer à</label>
          <input value={to} onChange={e => setTo(e.target.value)} placeholder="courriel de facturation du client" style={{ width: '100%' }} />
        </div>
        {msg && <div style={{ fontSize: 13, marginTop: 6, color: msg.startsWith('Envoyé') ? 'var(--c-on-green)' : '#DC2626' }}>{msg}</div>}
        <StatementOpens companyId={companyId} />
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Fermer</button>
          <button className="btn-secondary" onClick={preview} disabled={!data}>Voir le PDF</button>
          <button className="btn-primary" onClick={send} disabled={busy || !to.trim() || !data}>{busy ? '…' : 'Envoyer'}</button>
        </div>
      </div>
    </div>
  )
}

// États de compte envoyés : ouverts par le client ? (pixel invisible, 2026-12-04)
function StatementOpens({ companyId }) {
  const [opens, setOpens] = useState(null)
  useEffect(() => { api.get(`/v1/track/statement/${companyId}/opens`).then(r => setOpens(r.data)).catch(() => {}) }, [companyId])
  if (!opens || !opens.length) return null
  return <div style={{ fontSize: 12, marginTop: 6, color: '#059669' }} title={opens.map(o => new Date(o.opened_at).toLocaleString('fr-CA')).join('\n')}>
    👁 États de compte ouverts {opens.length} fois · dernière fois le {new Date(opens[0].opened_at).toLocaleString('fr-CA')}</div>
}

function TransactionsTab({ companyId, companyName, filter, setFilter, onOpenInvoice, onOpenPayment }) {
  const navigate = useNavigate()
  const [statement, setStatement] = useState(false)
  const [rows, setRows] = useState(null)
  const reload = () => api.get(`/v1/companies/${companyId}/finance`).then(r => setRows(r.data.transactions))
  useEffect(() => { reload() }, [companyId])
  useLiveRefresh(FIN_TABLES, reload)           // TASK-058
  const live = t => t.status !== 'brouillon' && t.status !== 'annulee'
  // Avoir entièrement appliqué aux factures de la liste : montré sur la ligne de sa facture, pas sur une ligne à part
  // (2026-10-26, Philippe : « j'aimerais voir le crédit sur la même ligne que la facture ») -- sauf dans « Avoirs »
  const ids = new Set((rows || []).map(t => t.id))
  const folded = t => t.kind === 'credit' && t.remaining <= 0.005 && t.applied_to?.length > 0 && t.applied_to.every(a => ids.has(a.id))
  const shown = (rows || []).filter(t => {
    if (filter !== 'avoirs' && folded(t)) return false
    if (filter === 'ouvertes') return t.kind === 'invoice' && live(t) && t.remaining > 0.005
    if (filter === 'payees') return (t.kind === 'invoice' || t.kind === 'lost') && live(t) && t.remaining <= 0.005
    if (filter === 'retard') return t.overdue
    if (filter === 'avoirs') return t.kind === 'credit'
    return true
  })
  // Selection multiple (TASK-046) : case, Ctrl+clic, Maj+clic -> barre d'actions en bas
  const sel = useRowSelection(shown)
  if (filter === 'paiements') return (
    <div>
      <div className="filter-tabs" style={{ marginBottom: 12 }}>
        {TX_FILTERS.map(([v, l]) => <button key={v} className={`filter-tab${filter === v ? ' active' : ''}`} onClick={() => setFilter(v)}>{l}</button>)}
      </div>
      <ClientPaymentsList companyId={companyId} onOpen={onOpenPayment} />
    </div>
  )
  if (!rows) return <div className="loading">Chargement...</div>
  const picked = sel.visible.filter(t => t.kind !== 'lost').map(t => ({ ...t, company_id: companyId, company_name: companyName, is_credit: t.kind === 'credit' }))
  // Totaux sur les factures seulement : un avoir applique est deja compte dans le « Payé » de sa facture
  const invs = shown.filter(t => live(t) && t.kind === 'invoice')
  const sum = k => invs.reduce((s, t) => s + t[k], 0)
  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 12 }}>
        <div className="filter-tabs">
          {TX_FILTERS.map(([v, l]) => (
            <button key={v} className={`filter-tab${filter === v ? ' active' : ''}`} onClick={() => setFilter(v)}>{l}</button>
          ))}
        </div>
        <button className="btn-secondary" onClick={() => setStatement(true)} title="Tout ce que le client doit : factures ouvertes, vieillissement, paiements, solde — PDF ou courriel">État de compte</button>
      </div>
      {statement && <StatementModal companyId={companyId} onClose={() => setStatement(false)} />}
      <div style={{ overflowX: 'auto' }}>
        <table className="cd-tx-table">
          <thead>
            <tr>
              <th style={{ width: 28 }}><input type="checkbox" checked={sel.allChecked} onChange={sel.toggleAll} title="Tout sélectionner" /></th>
              <th>Date</th><th>Numéro</th><th>Paiement</th><th>Échéance</th>
              <th style={{ textAlign: 'right' }}>Total</th>
              <th style={{ textAlign: 'right' }}>Payé / appliqué</th>
              <th style={{ textAlign: 'right' }}>Reste</th>
            </tr>
          </thead>
          <tbody>
            {shown.map(t => {
              const st = payState(t)
              return (
                <tr key={t.id} onClick={e => t.kind === 'lost' ? onOpenPayment(t.id) : sel.rowClick(e, t.id, () => onOpenInvoice(t.id))} onMouseDown={sel.noTextSelect}
                  className="cd-tx-row" style={sel.selected.has(t.id) ? { background: 'var(--c-tint-blue)' } : undefined}>
                  <td onClick={e => e.stopPropagation()}>{t.kind !== 'lost' && <input type="checkbox" checked={sel.selected.has(t.id)} onChange={e => sel.toggle(t.id, e.nativeEvent)} />}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>{fmtD(t.issue_date)}</td>
                  <td style={{ whiteSpace: 'nowrap', fontWeight: 600 }}>
                    {t.kind === 'credit' && <span className="cd-tx-credit">Avoir</span>}
                    {t.kind === 'lost' ? <span title="Facture de l'ancien logiciel dont le document n'a pas été conservé">{t.number ? `#${t.number} ` : ''}<span style={{ fontWeight: 500, color: 'var(--c-muted)' }}>Facture perdue (ancien logiciel)</span>{t.document_count > 0 && <span style={{ fontWeight: 400, fontSize: 11, color: 'var(--c-faint)' }}> · chèque</span>}</span> : t.number}
                    {t.site_label && <div style={{ fontSize: 11, color: 'var(--c-faint)', fontWeight: 400 }}>{t.site_label}</div>}
                    {(t.credits || []).map(c => (
                      <div key={c.id} style={{ fontSize: 12, fontWeight: 500, color: 'var(--c-muted)' }}>
                        <span className="cd-tx-credit">Avoir</span>
                        <span style={{ color: 'var(--brand)', cursor: 'pointer' }} onClick={e => { e.stopPropagation(); onOpenInvoice(c.id) }}>{c.number}</span> −{money(c.amount)}
                      </div>
                    ))}
                    {filter === 'avoirs' && (t.applied_to || []).map(a => (
                      <div key={a.id} style={{ fontSize: 12, fontWeight: 500, color: 'var(--c-muted)' }}>
                        appliqué à <span style={{ color: 'var(--brand)', cursor: 'pointer' }} onClick={e => { e.stopPropagation(); onOpenInvoice(a.id) }}>{a.number}</span> ({money(a.amount)})
                      </div>
                    ))}
                  </td>
                  <td>
                    <span className="cd-tx-badge" style={{ color: st.color, borderColor: st.color }}>{st.label}</span>
                    {t.credited > 0 && t.credited < t.total - 0.005 && <div style={{ fontSize: 11, color: 'var(--c-faint)' }}>dont avoir {money(t.credited)}</div>}
                  </td>
                  <td style={{ whiteSpace: 'nowrap', color: t.overdue ? '#DC2626' : undefined }}>{t.kind === 'credit' ? '—' : fmtD(t.due_date)}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>{money(t.total)}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap', color: 'var(--c-muted)' }}>{money(t.paid)}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap', fontWeight: 600, color: t.remaining > 0.005 ? (t.overdue ? '#DC2626' : 'var(--c-text)') : 'var(--c-faint)' }}>{money(t.remaining)}</td>
                </tr>
              )
            })}
            {shown.length === 0 && <tr><td colSpan={8} className="empty-tab">Aucune transaction</td></tr>}
          </tbody>
          {shown.length > 0 && (
            <tfoot>
              <tr>
                <td colSpan={5}>Total des {invs.length} facture{invs.length > 1 ? 's' : ''} (avoirs compris dans « Payé », brouillons et annulées exclus)</td>
                <td style={{ textAlign: 'right' }}>{money(sum('total'))}</td>
                <td style={{ textAlign: 'right' }}>{money(sum('paid'))}</td>
                <td style={{ textAlign: 'right' }}>{money(sum('remaining'))}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      <BulkInvoiceBar items={picked} onClear={sel.clear} onDone={reload} />
    </div>
  )
}

// Client et fournisseur à la fois (TASK-002.13 étape 2) : les deux comptes, et le solde net -- affichage seulement, la
// compensation viendra à part (jamais sur les taxes)
function LedgerBar({ companyId, ledger, setLedger }) {
  const [ar, setAr] = useState(null)
  const { data: ap } = usePayables(companyId, true)
  useEffect(() => { api.get(`/v1/companies/${companyId}/finance`).then(r => setAr(r.data.summary)).catch(() => setAr(null)) }, [companyId])
  const net = ar && ap ? ar.balance_due - ap.summary.balance_due : null
  const btn = (v, label, amount) => (
    <button className={`filter-tab${ledger === v ? ' active' : ''}`} onClick={() => setLedger(v)} style={{ fontSize: 14, padding: '6px 14px' }}>
      {label}{amount != null && <span style={{ marginLeft: 8, fontWeight: 700 }}>{money(amount)}</span>}
    </button>
  )
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', marginBottom: 14, paddingBottom: 12, borderBottom: '1px solid var(--c-surface-3)' }}>
      <div className="filter-tabs">
        {btn('receivables', 'Comptes à recevoir', ar?.balance_due)}
        {btn('payables', 'Comptes à payer', ap?.summary.balance_due)}
      </div>
      {net != null && (
        <div style={{ fontSize: 14 }} title="Ce qu'il te doit moins ce que tu lui dois (affichage seulement : rien n'est compensé)">
          Solde net : <b style={{ color: Math.abs(net) < 0.005 ? 'var(--c-faint)' : net > 0 ? '#059669' : '#DC2626' }}>{money(Math.abs(net))}</b>{' '}
          <span style={{ color: 'var(--c-muted)' }}>{Math.abs(net) < 0.005 ? '(quitte)' : net > 0 ? 'en ta faveur' : 'en sa faveur'}</span>
        </div>
      )}
    </div>
  )
}

export default function CompanyDetail({ isNew }) {
  const { id } = useParams()
  const navigate = useNavigate()
  const goBack = useBack('/companies')
  const [searchParams, setSearchParams] = useSearchParams()
  const tabParam = searchParams.get('tab')
  const initialTab = Math.max(0, TAB_SLUGS.indexOf(tabParam === 'cdr' ? 'telephonie' : tabParam === 'echanges' ? 'entente' : tabParam))   // anciens liens ?tab=cdr
  const [tab, setTabState] = useState(initialTab)
  function setTab(i) {
    setTabState(i)
    setSearchParams(prev => { const next = new URLSearchParams(prev); next.set('tab', TAB_SLUGS[i]); next.delete('facture'); next.delete('sub'); return next }, { replace: true })   // sous-onglet propre à chaque onglet
  }
  // TASK-002.13 : onglets selon les pastilles (+ ceux qui ont des données), calculés par le serveur ; tous en attendant
  const [tabInfo, setTabInfo] = useState(null)
  const loadTabs = () => api.get(`/v1/companies/${id}/tabs`).then(r => setTabInfo(r.data)).catch(() => setTabInfo(null))
  const shownSlugs = tabInfo ? tabInfo.tabs : TAB_SLUGS
  // Transactions : « Comptes à recevoir » et/ou « Comptes à payer » selon la fiche (?compte=payer)
  const ledgers = tabInfo?.ledgers || ['receivables']
  const ledger = (searchParams.get('compte') === 'payer' || !ledgers.includes('receivables')) && ledgers.includes('payables') ? 'payables' : 'receivables'
  const setLedger = v => setSearchParams(prev => { const next = new URLSearchParams(prev); next.set('tab', 'transactions'); next.delete('facture')
    if (v === 'payables') next.set('compte', 'payer'); else next.delete('compte'); return next }, { replace: true })
  const slug = shownSlugs.includes(TAB_SLUGS[tab]) ? TAB_SLUGS[tab] : 'general'   // onglet caché (ancien lien) -> Général
  const features = useFeatures()   // Echanges (troc) : onglet cache si l'option est decochee (Administration → Integrations)
  const [txFilter, setTxFilter] = useState('')   // filtre de l'onglet Transactions (ouvert depuis la vue d'ensemble)
  // TASK-002.9 : facture et paiement ouverts DANS la fiche (?facture= / ?paiement=) -- on reste dans le client
  const openInvoiceId = searchParams.get('facture')
  const openPaymentId = searchParams.get('paiement')
  const setParam = (key, value) => setSearchParams(prev => {
    const next = new URLSearchParams(prev)
    next.set('tab', 'transactions')
    if (value) next.set(key, value); else next.delete(key)
    return next
  })
  const [company, setCompany] = useState(null)
  const [loading, setLoading] = useState(!isNew)
  const [statuses, setStatuses] = useState([])
  const [functions, setFunctions] = useState([])
  const [managers, setManagers] = useState([])
  const [showTicket, setShowTicket] = useState(false)
  const [showInvoice, setShowInvoice] = useState(false)
  const [showTask, setShowTask] = useState(false)
  const [showMerge, setShowMerge] = useState(false)      // fusionner avec une autre fiche (TASK-003.4)
  const [twins, setTwins] = useState([])                  // fiches semblables : le bouton Fusionner n'apparaît que s'il y en a
  const [allContacts, setAllContacts] = useState([])

  // La fiche d'abord (Général s'affiche dès qu'elle arrive), les listes de choix ensuite, en arrière-plan
  // (Philippe, 2026-11-01 : « ça prend 3 secondes ouvrir une compagnie… load juste le Général et le reste en arrière-plan »)
  useEffect(() => {
    const extras = () => {
      api.get('/v1/ref/statuses', { params: { for: 'companies' } }).then(r => setStatuses(r.data))   // TASK-002.14
      api.get('/v1/ref/functions').then(r => setFunctions(r.data))
      api.get('/v1/ref/users/managers').then(r => setManagers(r.data))
      api.get('/v1/contacts').then(r => setAllContacts(r.data))
      if (id && !isNew) api.get(`/v1/companies/${id}/merge-suggestions`).then(r => setTwins(r.data)).catch(() => setTwins([]))
    }
    if (isNew) { extras(); return }
    loadTabs()
    load().finally(extras)
  }, [id, isNew])
  // TASK-058 : fiche changee sur le serveur (Zeko, courriel, autre poste) -> relue sans « Chargement… » (onglet garde)
  useLiveRefresh(isNew ? [] : ['companies', 'entities', 'addresses', 'communication_channels', 'contact_companies', 'entity_statuses', 'contacts'],
    () => { load(true); loadTabs() })

  async function load(silent) {
    if (!silent) setLoading(true)
    const r = await api.get(`/v1/companies/${id}`)
    setCompany(r.data)
    setLoading(false)
  }

  async function saveField(fieldName, value) {
    await api.put(`/v1/companies/${id}`, { [fieldName]: value })
    setCompany(prev => ({ ...prev, [fieldName]: value }))
  }

  async function saveVendor(contactId) {
    await api.put(`/v1/companies/${id}`, { vendor_id: contactId })
    await load()
  }

  const [renaming, setRenaming] = useState(null)   // TASK-002.8 : nouveau nom en attente (changement de nom ou correction ?)
  const [confirmSipv, setConfirmSipv] = useState(null) // null | true | false — valeur ciblee en attente de confirmation
  const [sipvError, setSipvError] = useState('')
  // TASK-021/S032 : facturation récurrente obligatoire à l'activation -- date
  // du jour par défaut (modifiable), fréquence mensuelle par défaut.
  const [billingStartDate, setBillingStartDate] = useState(() => todayIso())
  const [billingFrequency, setBillingFrequency] = useState('mensuel')

  async function toggleSipvTenant() {
    if (confirmSipv === null) return
    setSipvError('')
    try {
      const r = await api.post(`/v1/companies/${id}/sipv-tenant`, {
        enabled: confirmSipv,
        billing_start_date: confirmSipv ? billingStartDate : undefined,
        billing_frequency: confirmSipv ? billingFrequency : undefined,
      })
      setCompany(r.data)
      setConfirmSipv(null)
    } catch (e) {
      setSipvError(e.response?.data?.detail || 'Erreur de communication avec SIPV')
    }
  }

  if (loading) return <div className="detail-loading">Chargement...</div>

  const c = company

  return (
    <div className="detail-page">
      <div className="detail-header">
        <div className="detail-breadcrumb">
          <button className="back-btn" onClick={goBack}>← Retour</button>
          {!isNew && <><span className="breadcrumb-sep">›</span><span className="breadcrumb-name">{c?.name || ''}</span>{c && <ParentBadge companyId={id} />}{c?.is_owner && <span title="Compagnie du propriétaire : jamais facturée ; ses coordonnées sont celles des PDF (Administration → Entreprise)" style={{ marginLeft: 10, fontSize: 11, fontWeight: 800, letterSpacing: '0.05em', textTransform: 'uppercase', background: 'var(--brand-bg)', color: 'var(--brand)', borderRadius: 20, padding: '3px 10px' }}>Propriétaire</span>}</>}
          {isNew && <><span className="breadcrumb-sep">›</span><span className="breadcrumb-name">Nouvelle compagnie</span></>}
        </div>
        {!isNew && c && (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn-secondary" onClick={() => setShowTicket(true)}>+ Ticket</button>
            {!c.is_owner && <button className="btn-secondary" onClick={() => setShowInvoice(true)}>+ Facture</button>}
            <button className="btn-secondary" onClick={() => setShowTask(true)}>+ Tâche</button>
            {twins.length > 0 && <button className="btn-secondary" title={`Semblable : ${twins.map(t => t.nom).join(', ')}`} onClick={() => setShowMerge(true)}>Fusionner ({twins.length === 1 ? 'semblable' : `${twins.length} semblables`})</button>}
          </div>
        )}
      </div>
      {showMerge && c && <MergeModal kind="company" id={id} name={c.name} onClose={() => setShowMerge(false)}
        onDone={keep => { setShowMerge(false); setTwins([]); if (keep === id) load(); else navigate(`/companies/${keep}`) }} />}
      {renaming && c && <RenameCompanyModal company={c} newName={renaming} onClose={() => setRenaming(null)} onDone={() => { setRenaming(null); load() }} />}
      {showTicket && c && (
        <NewTicketModal
          prefillCompany={{ id: c.id, label: c.name }}
          onClose={() => setShowTicket(false)}
          onCreated={t => navigate(`/tickets/${t.id}`)}
        />
      )}
      {showInvoice && c && (
        <NewInvoiceModal
          prefillCompany={{ id: c.id, label: c.name }}
          onClose={() => setShowInvoice(false)}
        />
      )}
      {showTask && c && (
        <NewTaskModal
          prefillCompany={{ id: c.id, label: c.name }}
          onClose={() => setShowTask(false)}
          onCreated={() => setShowTask(false)}
        />
      )}

      {confirmSipv !== null && c && (
        <div className="modal-overlay">
          <div className="modal-box" style={{ width: 460 }} onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">
              {confirmSipv ? 'Créer/activer le tenant SIPV ?' : 'Désactiver le tenant SIPV ?'}
            </h3>
            {confirmSipv ? (
              <p>
                Ceci va créer (ou réactiver) un vrai tenant téléphonique dans SIPV pour
                <strong> {c.name}</strong> {c.account_number
                  ? <>(compte <code>{c.account_number}</code>)</>
                  : <>(un numéro de compte sera assigné automatiquement)</>}.
                Assure-toi que cette compagnie a vraiment besoin de service téléphonique
                avant de continuer — ne coche pas ça par erreur.
              </p>
            ) : null}
            {confirmSipv ? (
              <>
                <div className="form-group">
                  <label>Date de départ de la facturation</label>
                  <input type="date" value={billingStartDate} onChange={e => setBillingStartDate(e.target.value)} />
                </div>
                <div className="form-group">
                  <label>Fréquence</label>
                  <select value={billingFrequency} onChange={e => setBillingFrequency(e.target.value)}>
                    <option value="mensuel">Mensuelle</option>
                    <option value="bimestriel">Bimestrielle (2 mois)</option>
                    <option value="trimestriel">Trimestrielle (3 mois)</option>
                    <option value="biannuel">Biannuelle (6 mois)</option>
                    <option value="annuel">Annuelle</option>
                  </select>
                </div>
                <p style={{ fontSize: 12, color: 'var(--c-muted)' }}>
                  La facturation récurrente est automatique et obligatoire — chaque poste/DID
                  ajouté ou retiré dans SIPV met à jour cette récurrence, avec prorata au retrait.
                </p>
              </>
            ) : (
              <p>
                Ceci va désactiver le tenant téléphonique de <strong>{c.name}</strong> côté
                SIPV. Les postes existants ne pourront plus s'enregistrer tant que ce n'est
                pas réactivé. Le tenant n'est pas supprimé — réversible en recochant.
              </p>
            )}
            {sipvError && <div className="adm-form-error">{sipvError}</div>}
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => { setConfirmSipv(null); setSipvError('') }}>Annuler</button>
              <button className="btn-primary" onClick={toggleSipvTenant}>
                {confirmSipv ? 'Activer' : 'Désactiver'}
              </button>
            </div>
          </div>
        </div>
      )}

      {!isNew && (
        <div className="detail-tabs">
          {TABS.map((t, i) => ((TAB_SLUGS[i] === 'echanges' && !features.barter) || !shownSlugs.includes(TAB_SLUGS[i])) ? null : (
            <button key={t} className={`tab-btn${slug === TAB_SLUGS[i] ? ' active' : ''}`} onClick={() => setTab(i)}>{t}</button>
          ))}
        </div>
      )}

      <div className="detail-body">
        {isNew ? (
          <NewCompanyForm managers={managers} statuses={statuses} />
        ) : (
          <>
            {slug === 'general' && (
              <div>
                <FinanceOverview companyId={id} ledgers={ledgers} onOpen={f => { setTxFilter(f); setLedger('receivables'); setTabState(TAB_SLUGS.indexOf('transactions')) }}
                  onOpenPayables={() => { setLedger('payables'); setTabState(TAB_SLUGS.indexOf('transactions')) }} />
                <div className="cd-general-cols">
                  <div>
                    <div className="ifield-section-title">Identification</div>
                    <div className="ifields-grid cd-one-col">
                      <div className="ifield-full">
                        <div className="ifield-label">Pastilles</div>
                        <StatusSelector entityId={id} statuses={c.statuses} allStatuses={statuses}
                          apiPath="/v1/companies" onChange={list => { setCompany(x => ({ ...x, statuses: list })); loadTabs() }} />
                      </div>
                      <CompanySpecialties companyId={id} onOpenContacts={() => setTab(TAB_SLUGS.indexOf('contacts'))} />
                      <InlineField label="Nom de compagnie" value={c.name} onSave={v => { if ((v || '').trim() && v.trim() !== c.name) setRenaming(v.trim()) }} />
                      <InlineField label="Téléphone bureau" value={c.office_phone} onSave={v => saveField('office_phone', v)} call />
                      <InlineField label="Courriel de facturation" value={c.billing_email} onSave={v => saveField('billing_email', (v || '').trim() || null)} />
                      <InlineField label="No compte (tenant SIPV)" value={c.account_number} onSave={v => saveField('account_number', v)} />
                      <div className="ifield">
                        <div className="ifield-label">Tenant téléphonique SIPV</div>
                        <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
                          <input
                            type="checkbox"
                            checked={c.sipv_enabled}
                            onChange={e => setConfirmSipv(e.target.checked)}
                          />
                          {c.sipv_enabled
                            ? <span style={{ color: '#059669', fontWeight: 600 }}>Actif</span>
                            : <span style={{ color: 'var(--c-faint)' }}>Inactif</span>}
                        </label>
                      </div>
                      <InlineField label="Gestionnaire interne"
                        value={c.internal_manager_id || ''}
                        display={c.internal_manager?.full_name || null}
                        options={[{ value: '', label: '— Aucun —' }, ...managers.map(m => ({ value: m.id, label: m.full_name }))]}
                        onSave={v => saveField('internal_manager_id', v || null)} />
                      <VendorField company={c} contacts={allContacts} onSave={saveVendor} />
                      <VendorCommissionField company={c} onSave={saveField} />
                      <InlineField label="Notes internes" value={c.notes_internal} multiline onSave={v => saveField('notes_internal', v)} />
                    </div>
                    <div className="ifield-section-title" style={{ marginTop: 24 }}>Taxes</div>
                    <div className="tax-checks">
                      <label className="tax-check">
                        <input type="checkbox" checked={c.is_taxable} onChange={e => saveField('is_taxable', e.target.checked)} />
                        <span>TPS <em>5% — Canada</em></span>
                      </label>
                      <label className="tax-check">
                        <input type="checkbox" checked={c.tvq_applicable} onChange={e => saveField('tvq_applicable', e.target.checked)} />
                        <span>TVQ <em>9,975% — Québec</em></span>
                      </label>
                    </div>
                  </div>
                  <div>
                    <div className="ifield-section-title">Adresses</div>
                    <AddressesSection entityId={id} company={c} onRefresh={load} />
                    <div className="ifield-section-title" style={{ marginTop: 24 }}>Coordonnées</div>
                    <CommunicationsSection entityId={id} company={c} onRefresh={load} />
                    <div className="ifield-section-title" style={{ marginTop: 24 }}>Anciens noms et coordonnées</div>
                    <FormerInfoSection entityId={id} refreshKey={c.name} />
                  </div>
                </div>
                <CompanyDetailsSection c={c} saveField={saveField} />
                <BranchSection companyId={id} />
                <E911AddressesSection companyId={id} sipvEnabled={c.sipv_enabled} />
                <div className="record-meta">
                  Créé le {new Date(c.created_at).toLocaleString('fr-CA')}
                  {c.updated_at !== c.created_at && <> · Modifié le {new Date(c.updated_at).toLocaleString('fr-CA')}</>}
                </div>
              </div>
            )}

            {slug === 'transactions' && (openInvoiceId
              ? <InvoiceDetail key={openInvoiceId} invoiceId={openInvoiceId} embedded onBack={() => setParam('facture', null)} onOpenInvoice={i => setParam('facture', i)} />
              : <>
                  {ledgers.length > 1 && <LedgerBar companyId={id} ledger={ledger} setLedger={setLedger} />}
                  {ledger === 'payables' ? <CompanyPayables companyId={id} />
                    : <TransactionsTab companyId={id} companyName={c.name} filter={txFilter} setFilter={setTxFilter}
                        onOpenInvoice={i => setParam('facture', i)} onOpenPayment={p => setParam('paiement', p)} />}
                </>)}
            {openPaymentId && <PaymentModal paymentId={openPaymentId} onClose={() => setParam('paiement', null)} />}
            {slug === 'entente' && <EntenteTab company={c} onRefresh={load} showBarter={features.barter} onOpenInvoice={i => { setTabState(TAB_SLUGS.indexOf('transactions')); setParam('facture', i) }} />}
            {slug === 'contacts' && <ContactsTab companyId={id} companyName={c.name} contacts={c.contacts} functions={functions} onRefresh={load} sipvEnabled={c.sipv_enabled} />}
            {slug === 'courriels' && <MailBrowser filter={{ company_id: id }} height="calc(100vh - 260px)" />}
            {slug === 'tickets' && <TicketsTab companyId={id} />}
            {slug === 'conversations' && <ConversationsSection companyId={id} />}
            {slug === 'inventaire' && <InventaireTab companyId={id} />}
            {slug === 'assistance' && <AssistTab companyId={id} companyName={c.name} />}
            {slug === 'telephonie' && <TelephonyTab companyId={id} companyName={c.name} sipvEnabled={c.sipv_enabled} initialSubTab={tabParam === 'cdr' ? 'cdr' : undefined} />}
            {slug === 'photos' && <PhotosTab companyId={id} />}
            {slug === 'journal' && <JournalFeed entityId={id} />}
          </>
        )}
      </div>
    </div>
  )
}

// ── Addresses ─────────────────────────────────────────────────────────────────
function AddressesSection({ entityId, company, onRefresh }) {
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ address_type: 'billing', street_1: '', street_2: '', city: '', province: 'QC', postal_code: '', country: 'CA', is_primary: false })
  const [saving, setSaving] = useState(false)
  const addresses = company?.addresses?.filter(a => a.is_active) || []
  const TYPE_LABELS = { billing: 'Facturation', service: 'Service / Livraison', mailing: 'Courrier', '911': '911' }

  async function save() {
    setSaving(true)
    try {
      await api.post(`/v1/companies/${entityId}/addresses`, form)
      await onRefresh()
      setAdding(false)
      setForm({ address_type: 'billing', street_1: '', street_2: '', city: '', province: 'QC', postal_code: '', country: 'CA', is_primary: false })
    } finally { setSaving(false) }
  }

  return (
    <div>
      {addresses.length === 0 && !adding && <div className="empty-tab">Aucune adresse enregistrée.</div>}
      {addresses.map(a => (
        <div key={a.id} className="addr-card">
          <div className="addr-type">{TYPE_LABELS[a.address_type] || a.address_type}</div>
          <div className="addr-line">{a.street_1}</div>
          {a.street_2 && <div className="addr-line">{a.street_2}</div>}
          <div className="addr-line">{a.city}, {a.province}  {a.postal_code}</div>
          <div className="addr-line">{a.country === 'CA' ? 'Canada' : a.country}</div>
        </div>
      ))}
      {!adding && <button className="btn-secondary" onClick={() => setAdding(true)}>+ Ajouter une adresse</button>}
      {adding && (
        <div className="inline-form">
          <select value={form.address_type} onChange={e => setForm(p => ({ ...p, address_type: e.target.value }))}>
            <option value="billing">Facturation</option>
            <option value="service">Service / Livraison</option>
            <option value="mailing">Courrier</option>
            <option value="911">911</option>
          </select>
          <input placeholder="Numéro et rue *" value={form.street_1} onChange={e => setForm(p => ({ ...p, street_1: e.target.value }))} />
          {/* à part : jamais envoyé à la carte de l'app (la recherche ne trouve plus rien avec), montré sur l'écran de navigation (TASK-064.6) */}
          <input placeholder="Suite / bureau / local" value={form.street_2} onChange={e => setForm(p => ({ ...p, street_2: e.target.value }))} />
          <div style={{ display: 'flex', gap: 8 }}>
            <input placeholder="Ville *" value={form.city} onChange={e => setForm(p => ({ ...p, city: e.target.value }))} style={{ flex: 2 }} />
            <input placeholder="Province" value={form.province} onChange={e => setForm(p => ({ ...p, province: e.target.value }))} style={{ flex: 1 }} />
            <input placeholder="Code postal" value={form.postal_code} onChange={e => setForm(p => ({ ...p, postal_code: e.target.value }))} style={{ flex: 1 }} />
          </div>
          <div className="inline-form-actions">
            <button className="btn-secondary" onClick={() => setAdding(false)}>Annuler</button>
            <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : 'Ajouter'}</button>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Communications ────────────────────────────────────────────────────────────
function CommunicationsSection({ entityId, company, onRefresh }) {
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ channel_type: 'phone', value: '', label: '', is_primary: false })
  const [saving, setSaving] = useState(false)
  const comms = company?.communications?.filter(c => c.is_active) || []
  const TYPE_LABELS = { email: 'Courriel', phone: 'Téléphone', mobile: 'Mobile', fax: 'Télécopieur' }

  async function save() {
    setSaving(true)
    try {
      await api.post(`/v1/companies/${entityId}/communications`, form)
      await onRefresh()
      setAdding(false)
      setForm({ channel_type: 'phone', value: '', label: '', is_primary: false })
    } finally { setSaving(false) }
  }

  async function remove(commId) {
    if (!await askConfirm('Retirer cette coordonnée ?')) return
    await api.delete(`/v1/companies/${entityId}/communications/${commId}`)
    await onRefresh()
  }

  async function setOfficePhone(commId) {
    await api.post(`/v1/companies/${entityId}/communications/${commId}/set-office-phone`)
    await onRefresh()
  }

  return (
    <div>
      {comms.length === 0 && !adding && <div className="empty-tab">Aucune coordonnée enregistrée.</div>}
      {comms.map(c => (
        <div key={c.id} className="comm-row">
          <span className="comm-type-badge">{TYPE_LABELS[c.channel_type] || c.channel_type}</span>
          <span className="comm-value">{c.value}</span>
          {c.label && <span className="comm-label">{c.label}</span>}
          {c.is_primary && <span className="primary-badge">Principal</span>}
          {c.channel_type === 'phone' && !c.is_primary && (
            <button
              onClick={() => setOfficePhone(c.id)}
              style={{ fontSize: 11, color: 'var(--brand)', background: 'none', border: '1px solid var(--c-border-strong)', borderRadius: 5, padding: '2px 8px', cursor: 'pointer' }}
            >
              Définir comme principal
            </button>
          )}
          <button
            onClick={() => remove(c.id)}
            style={{ fontSize: 11, color: '#DC2626', background: 'none', border: '1px solid #FCA5A5', borderRadius: 5, padding: '2px 8px', cursor: 'pointer' }}
          >
            Retirer
          </button>
        </div>
      ))}
      {!adding && <button className="btn-secondary" onClick={() => setAdding(true)}>+ Ajouter</button>}
      {adding && (
        <div className="inline-form">
          <select value={form.channel_type} onChange={e => setForm(p => ({ ...p, channel_type: e.target.value }))}>
            <option value="phone">Téléphone</option>
            <option value="mobile">Mobile</option>
            <option value="email">Courriel</option>
            <option value="fax">Télécopieur</option>
          </select>
          <input placeholder="Valeur *" value={form.value} onChange={e => setForm(p => ({ ...p, value: e.target.value }))} />
          <input placeholder="Étiquette ex: Bureau principal" value={form.label} onChange={e => setForm(p => ({ ...p, label: e.target.value }))} />
          <label className="checkbox-label">
            <input type="checkbox" checked={form.is_primary} onChange={e => setForm(p => ({ ...p, is_primary: e.target.checked }))} />
            Numéro principal
          </label>
          <div className="inline-form-actions">
            <button className="btn-secondary" onClick={() => setAdding(false)}>Annuler</button>
            <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : 'Ajouter'}</button>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Contacts ──────────────────────────────────────────────────────────────────
function ContactsTab({ companyId, companyName, contacts, functions, onRefresh, sipvEnabled }) {
  const [linking, setLinking] = useState(false)
  const [creatingNew, setCreatingNew] = useState(false)
  const [allContacts, setAllContacts] = useState([])
  const [form, setForm] = useState({ contact_id: '', email: '', function_ids: [], is_primary: false })
  const [saving, setSaving] = useState(false)
  const [editingEmail, setEditingEmail] = useState(null) // contact_id being edited
  const [emailDraft, setEmailDraft] = useState('')
  const [extByContactId, setExtByContactId] = useState({})
  const navigate = useNavigate()

  useEffect(() => {
    if (linking) api.get('/v1/contacts').then(r => setAllContacts(r.data))
  }, [linking])

  // Statut d'enregistrement SIP par contact (meme dot que ContactDetail.jsx) --
  // un seul appel groupe (deja durci TASK-023.33) au lieu d'un appel par poste.
  useEffect(() => {
    if (!sipvEnabled) return
    function loadExts() {
      api.get(`/v1/companies/${companyId}/sip-extensions`).then(r => {
        const map = {}
        for (const ext of r.data) {
          if (ext.erpcrm_contact_id) map[ext.erpcrm_contact_id] = ext
        }
        setExtByContactId(map)
      })
    }
    loadExts()
    const timer = setInterval(loadExts, 5000)
    return () => clearInterval(timer)
  }, [companyId, sipvEnabled])

  function afterContactCreated(contact) {
    setAllContacts(prev => [...prev, contact])
    setForm(p => ({ ...p, contact_id: contact.id }))
    setCreatingNew(false)
    setLinking(true)
  }

  async function link() {
    if (!form.contact_id) return
    setSaving(true)
    try {
      await api.post(`/v1/companies/${companyId}/contacts`, {
        contact_id: form.contact_id,
        email: form.email || null,
        function_ids: form.function_ids,
        is_primary: form.is_primary,
      })
      await onRefresh()
      setLinking(false)
      setForm({ contact_id: '', email: '', function_ids: [], is_primary: false })
    } catch (e) { showAlert(e.response?.data?.detail || 'Erreur') } finally { setSaving(false) }
  }

  async function unlink(contactId) {
    if (!await askConfirm('Retirer ce contact de la compagnie ?')) return
    await api.delete(`/v1/companies/${companyId}/contacts/${contactId}`)
    await onRefresh()
  }

  async function saveEmail(contactId) {
    await api.patch(`/v1/companies/${companyId}/contacts/${contactId}`, { email: emailDraft || null })
    setEditingEmail(null)
    await onRefresh()
  }

  return (
    <div>
      {contacts.length === 0 && !linking && <div className="empty-tab">Aucun contact lié.</div>}
      {contacts.map(c => (
        <div key={c.contact_company_id} className="contact-card">
          <div className="contact-card-info">
            <button className="contact-name-link" onClick={() => navigate(`/contacts/${c.contact_id}?fromCompanyId=${companyId}&fromCompanyName=${encodeURIComponent(companyName || '')}&fromTab=contacts`)}>
              {c.first_name} {c.last_name}
            </button>
            {extByContactId[c.contact_id] && (
              <span title={extByContactId[c.contact_id].registered ? 'En ligne (enregistré)' : 'Hors ligne'} style={{
                display: 'inline-flex', alignItems: 'center', gap: 4, marginLeft: 6, fontSize: 12,
              }}>
                <span style={{
                  display: 'inline-block', width: 8, height: 8, borderRadius: '50%',
                  background: extByContactId[c.contact_id].registered ? '#22C55E' : '#EF4444',
                }} />
                {extByContactId[c.contact_id].call_state === 'active' && <span title="Appel en cours" style={{ color: '#DC2626' }}>📞</span>}
                {extByContactId[c.contact_id].call_state === 'ringing' && <span title="Sonne" style={{ color: '#D97706' }}>🔔</span>}
              </span>
            )}
            {c.is_primary && <span className="primary-badge">Principal</span>}
            {c.functions.length > 0 && <div className="contact-fns">{c.functions.join(' · ')}</div>}
            <div className="contact-email-row">
              {editingEmail === c.contact_id ? (
                <>
                  <input
                    type="email"
                    value={emailDraft}
                    onChange={e => setEmailDraft(e.target.value)}
                    placeholder="courriel@entreprise.com"
                    style={{ fontSize: 13, padding: '3px 7px', border: '1px solid var(--c-border-strong)', borderRadius: 5, width: 230 }}
                    onKeyDown={e => { if (e.key === 'Enter') saveEmail(c.contact_id); if (e.key === 'Escape') setEditingEmail(null) }}
                    autoFocus
                  />
                  <button className="ifield-ok" onClick={() => saveEmail(c.contact_id)} title="Confirmer" style={{ fontSize: 12 }}>✓</button>
                  <button className="ifield-x" onClick={() => setEditingEmail(null)} title="Annuler" style={{ fontSize: 12 }}>✕</button>
                </>
              ) : c.email ? (
                <span
                  className="contact-email-val"
                  onClick={() => { setEditingEmail(c.contact_id); setEmailDraft(c.email || '') }}
                  title="Cliquer pour modifier le courriel professionnel"
                >
                  <span style={{ color: 'var(--c-muted)', fontSize: 12 }}>✉ </span>{c.email}
                  <span className="ifield-pencil" style={{ fontSize: 11 }}>✎</span>
                </span>
              ) : null /* TASK-003.5 : plus de "Ajouter courriel" sur la carte, on l'ajoute dans la fiche contact */}
            </div>
            {c.communications.map(ch => (
              <div key={ch.id} className="contact-comm">{ch.channel_type}: {ch.value}</div>
            ))}
          </div>
          <button className="unlink-btn" onClick={() => unlink(c.contact_id)}>Retirer</button>
        </div>
      ))}
      {!linking && !creatingNew && (
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn-secondary" onClick={() => setLinking(true)}>+ Lier un contact existant</button>
          <button className="btn-primary" onClick={() => setCreatingNew(true)}>+ Créer un nouveau contact</button>
        </div>
      )}
      {creatingNew && (
        <QuickNewContact initialName="" companyId={companyId} onCreated={afterContactCreated} onClose={() => setCreatingNew(false)} />
      )}
      {linking && (
        <div className="inline-form">
          <select value={form.contact_id} onChange={e => setForm(p => ({ ...p, contact_id: e.target.value }))}>
            <option value="">— Sélectionner un contact —</option>
            {allContacts.map(c => <option key={c.id} value={c.id}>{c.first_name} {c.last_name}</option>)}
          </select>
          <input
            type="email"
            placeholder="Courriel professionnel (optionnel)"
            value={form.email}
            onChange={e => setForm(p => ({ ...p, email: e.target.value }))}
          />
          <div className="form-group">
            <label>Fonctions (Ctrl/Cmd+clic pour en choisir plusieurs)</label>
            <select
              multiple
              size={6}
              value={form.function_ids}
              onChange={e => setForm(p => ({ ...p, function_ids: Array.from(e.target.selectedOptions, o => o.value) }))}
            >
              {functions.map(fn => <option key={fn.id} value={fn.id}>{fn.name}</option>)}
            </select>
          </div>
          <label className="checkbox-label">
            <input type="checkbox" checked={form.is_primary} onChange={e => setForm(p => ({ ...p, is_primary: e.target.checked }))} />
            Contact principal
          </label>
          <div className="inline-form-actions">
            <button className="btn-secondary" onClick={() => setLinking(false)}>Annuler</button>
            <button className="btn-primary" onClick={link} disabled={saving || !form.contact_id}>{saving ? '...' : 'Enregistrer'}</button>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Tickets Tab (remplace Maintenance -- filtre tous les tickets de la compagnie,
// peu importe le contact qui les a ouverts, plus recent en premier) ──────────
const TKT_PRIORITY_LABELS = {
  faible:   { label: 'Faible',    color: '#6B7280' },
  normal:   { label: 'Normal',    color: 'var(--brand)' },
  urgent:   { label: 'Urgent',    color: '#D97706' },
  critique: { label: 'Critique',  color: '#DC2626' },
}

const TKT_STATUS_LABELS = {
  ouvert:              { label: 'Ouvert',       color: 'var(--brand)' },
  en_cours:            { label: 'En cours',     color: '#059669' },
  en_attente:          { label: 'En attente',   color: '#D97706' },
  fermer_a_facturer:   { label: 'À facturer',   color: '#7C3AED' },
  facture:             { label: 'Facturé',      color: '#0891B2' },
  ferme:               { label: 'Fermé',        color: '#6B7280' },
  annule:              { label: 'Annulé',       color: '#9CA3AF' },
}

function TicketsTab({ companyId }) {
  const [tickets, setTickets] = useState([])
  const [loading, setLoading] = useState(true)
  const navigate = useNavigate()

  const loadT = () => api.get(`/v1/tickets?company_id=${companyId}`).then(r => setTickets(r.data)).finally(() => setLoading(false))
  useEffect(() => { setLoading(true); loadT() }, [companyId])
  useLiveRefresh(['tickets', 'ticket_messages', 'ticket_time_periods'], loadT)   // TASK-058

  if (loading) return <div className="loading">Chargement...</div>

  return (
    <div>
      {tickets.length === 0 ? <div className="empty-tab">Aucun ticket pour cette compagnie.</div> : (
        <table className="data-table">
          <thead>
            <tr>
              {['Titre', 'Contact', 'Assigné', 'Priorité', 'Statut', 'Créé le'].map((h, i) => (
                <th key={i}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tickets.map(t => {
              const pr = TKT_PRIORITY_LABELS[t.priority] || TKT_PRIORITY_LABELS.normal
              const st = TKT_STATUS_LABELS[t.status] || TKT_STATUS_LABELS.ouvert
              return (
                <tr key={t.id} style={{ cursor: 'pointer' }} onClick={() => navigate(`/tickets/${t.id}`)}>
                  <td style={{ fontWeight: 600 }}>{t.title}</td>
                  <td>{t.contact_name || '—'}</td>
                  <td>{t.assigned_name || '—'}</td>
                  <td><span style={{ background: pr.color, color: contrastText(pr.color), fontSize: 11, fontWeight: 700, borderRadius: 10, padding: '2px 8px' }}>{pr.label}</span></td>
                  <td><span style={{ background: st.color, color: contrastText(st.color), fontSize: 11, fontWeight: 700, borderRadius: 10, padding: '2px 8px' }}>{st.label}</span></td>
                  <td>{new Date(t.created_at).toLocaleDateString('fr-CA')}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </div>
  )
}

// ── Maintenance Tab (plus utilise dans les onglets -- remplace par Tickets ci-dessus,
// garde ici car non demande a supprimer) ──────────────────────────────────────
const TYPE_LABELS_MAP = {
  anydesk: 'AnyDesk', vpn_l2tp: 'VPN L2TP', vpn_openvpn: 'VPN OpenVPN',
  rdp: 'Bureau à distance', ssh: 'SSH', web: 'Interface web', autre: 'Autre',
}

function MaintenanceTab({ companyId }) {
  const [accesses, setAccesses] = useState([])
  const [loading, setLoading] = useState(true)
  const [showNew, setShowNew] = useState(false)
  const [revealed, setRevealed] = useState({})

  useEffect(() => {
    api.get(`/v1/maintenance/company/${companyId}`).then(r => setAccesses(r.data)).finally(() => setLoading(false))
  }, [companyId])

  async function reveal(id) {
    if (revealed[id]) { setRevealed(p => { const n = { ...p }; delete n[id]; return n }); return }
    const r = await api.get(`/v1/maintenance/${id}/reveal`)
    setRevealed(p => ({ ...p, [id]: r.data.password || '' }))
  }

  async function remove(id) {
    if (!await askConfirm('Supprimer cet accès ?')) return
    await api.delete(`/v1/maintenance/${id}`)
    setAccesses(p => p.filter(a => a.id !== id))
  }

  if (loading) return <div className="loading">Chargement...</div>

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <button className="btn-primary" onClick={() => setShowNew(true)}>+ Ajouter un accès</button>
      </div>
      {accesses.length === 0 && <div className="empty-tab">Aucun accès enregistré.</div>}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {accesses.map(a => (
          <div key={a.id} className="maint-card">
            <div className="maint-header">
              <span className="maint-type">{TYPE_LABELS_MAP[a.access_type] || a.access_type}</span>
              <span className="maint-name">{a.name}</span>
              <button className="inv-del-btn" onClick={() => remove(a.id)} style={{ marginLeft: 'auto' }}>✕</button>
            </div>
            <div className="maint-fields">
              {a.host && <div className="maint-row"><span>Hôte / ID</span><code>{a.host}</code></div>}
              {a.username && <div className="maint-row"><span>Utilisateur</span><code>{a.username}</code></div>}
              {a.has_password && (
                <div className="maint-row">
                  <span>Mot de passe</span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    {revealed[a.id] !== undefined
                      ? <code style={{ userSelect: 'all' }}>{revealed[a.id] || '(vide)'}</code>
                      : <code>••••••••</code>}
                    <button className="btn-secondary" onClick={() => reveal(a.id)} style={{ fontSize: 11, padding: '3px 8px' }}>
                      {revealed[a.id] !== undefined ? 'Masquer' : 'Révéler'}
                    </button>
                  </div>
                </div>
              )}
              {a.notes && <div className="maint-row maint-notes"><span>Notes</span><span>{a.notes}</span></div>}
            </div>
          </div>
        ))}
      </div>

      {showNew && (
        <NewAccessModal companyId={companyId} onClose={() => setShowNew(false)}
          onCreated={a => { setAccesses(p => [...p, a]); setShowNew(false) }} />
      )}
    </div>
  )
}

function NewAccessModal({ companyId, onClose, onCreated }) {
  const [form, setForm] = useState({ access_type: 'anydesk', name: '', host: '', username: '', password: '', notes: '' })
  const [saving, setSaving] = useState(false)
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  async function save() {
    if (!form.name.trim()) return
    setSaving(true)
    try {
      const payload = { ...form, host: form.host || null, username: form.username || null, password: form.password || null, notes: form.notes || null }
      const r = await api.post(`/v1/maintenance/company/${companyId}`, payload)
      onCreated(r.data)
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Nouvel accès</h3>
        <div className="form-group">
          <label>Type</label>
          <select value={form.access_type} onChange={e => f('access_type', e.target.value)} autoFocus>
            {Object.entries(TYPE_LABELS_MAP).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        <div className="form-group"><label>Nom / Étiquette *</label><input value={form.name} onChange={e => f('name', e.target.value)} placeholder="Ex: Serveur principal" /></div>
        <div className="form-group"><label>Hôte / ID</label><input value={form.host} onChange={e => f('host', e.target.value)} placeholder="Ex: 123456789 ou 192.168.1.10" /></div>
        <div className="form-group"><label>Utilisateur</label><input value={form.username} onChange={e => f('username', e.target.value)} /></div>
        <div className="form-group"><label>Mot de passe</label><input type="password" value={form.password} onChange={e => f('password', e.target.value)} /></div>
        <div className="form-group"><label>Notes</label><textarea value={form.notes} onChange={e => f('notes', e.target.value)} rows={2} /></div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving || !form.name.trim()}>{saving ? '...' : 'Enregistrer'}</button>
        </div>
      </div>
    </div>
  )
}

// ── Inventaire Tab ────────────────────────────────────────────────────────────
const EQ_CATS = ['ordinateur','serveur','imprimante','telephone','switch','routeur','autre']
const EQ_LABELS = { ordinateur:'Ordinateur', serveur:'Serveur', imprimante:'Imprimante', telephone:'Téléphone', switch:'Switch', routeur:'Routeur', autre:'Autre' }
const EQ_STATUS = { actif:{label:'Actif',color:'#059669'}, inactif:{label:'Inactif',color:'#6B7280'}, hors_service:{label:'Hors service',color:'#DC2626'} }

function InventaireTab({ companyId }) {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [showNew, setShowNew] = useState(false)

  useEffect(() => {
    api.get(`/v1/equipment/company/${companyId}`).then(r => setItems(r.data)).finally(() => setLoading(false))
  }, [companyId])

  async function remove(id) {
    if (!await askConfirm('Supprimer cet équipement ?')) return
    await api.delete(`/v1/equipment/${id}`)
    setItems(p => p.filter(e => e.id !== id))
  }

  if (loading) return <div className="loading">Chargement...</div>

  return (
    <div>
      <ConnectivityPanel companyId={companyId} />
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <button className="btn-primary" onClick={() => setShowNew(true)}>+ Ajouter un équipement</button>
      </div>
      {items.length === 0 && <div className="empty-tab">Aucun équipement enregistré.</div>}
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead>
          <tr style={{ background: 'var(--c-surface-2)' }}>
            {['Catégorie','Nom','Marque / Modèle','SN / Asset','IP / MAC','Statut',''].map(h => (
              <th key={h} style={{ textAlign: 'left', padding: '9px 12px', borderBottom: '1px solid var(--c-border)', fontSize: 12, fontWeight: 700, color: 'var(--c-muted)', textTransform: 'uppercase' }}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {items.map(e => {
            const st = EQ_STATUS[e.status] || EQ_STATUS.actif
            return (
              <tr key={e.id} style={{ borderBottom: '1px solid var(--c-surface-3)' }}>
                <td style={{ padding: '10px 12px' }}><span style={{ background: 'var(--brand-bg)', color: 'var(--brand)', fontSize: 11, fontWeight: 700, borderRadius: 10, padding: '2px 7px', textTransform: 'uppercase' }}>{EQ_LABELS[e.category] || e.category}</span></td>
                <td style={{ padding: '10px 12px', fontWeight: 600 }}>{e.name}</td>
                <td style={{ padding: '10px 12px', color: 'var(--c-muted)' }}>{[e.brand, e.model].filter(Boolean).join(' ') || '—'}</td>
                <td style={{ padding: '10px 12px', fontFamily: 'monospace', fontSize: 12 }}>{e.serial_number || e.asset_tag || '—'}</td>
                <td style={{ padding: '10px 12px', fontFamily: 'monospace', fontSize: 12, color: 'var(--c-muted)' }}>{e.ip_address || e.mac_address || '—'}</td>
                <td style={{ padding: '10px 12px' }}><span style={{ background: st.color, color: '#fff', padding: '2px 8px', borderRadius: 10, fontSize: 11, fontWeight: 700 }}>{st.label}</span></td>
                <td style={{ padding: '10px 12px' }}><button className="inv-del-btn" onClick={() => remove(e.id)}>✕</button></td>
              </tr>
            )
          })}
        </tbody>
      </table>

      {showNew && (
        <NewEquipmentModal companyId={companyId} onClose={() => setShowNew(false)}
          onCreated={e => { setItems(p => [...p, e]); setShowNew(false) }} />
      )}
    </div>
  )
}

function NewEquipmentModal({ companyId, onClose, onCreated }) {
  const [form, setForm] = useState({ category: 'ordinateur', name: '', brand: '', model: '', serial_number: '', asset_tag: '', mac_address: '', ip_address: '', status: 'actif', notes: '' })
  const [saving, setSaving] = useState(false)
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))
  const nullIfEmpty = v => v.trim() || null

  async function save() {
    if (!form.name.trim()) return
    setSaving(true)
    try {
      const r = await api.post(`/v1/equipment/company/${companyId}`, {
        ...form, brand: nullIfEmpty(form.brand), model: nullIfEmpty(form.model),
        serial_number: nullIfEmpty(form.serial_number), asset_tag: nullIfEmpty(form.asset_tag),
        mac_address: nullIfEmpty(form.mac_address), ip_address: nullIfEmpty(form.ip_address),
        notes: nullIfEmpty(form.notes),
      })
      onCreated(r.data)
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 480 }} onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Nouvel équipement</h3>
        <div className="form-group">
          <label>Catégorie</label>
          <select value={form.category} onChange={e => f('category', e.target.value)} autoFocus>
            {EQ_CATS.map(c => <option key={c} value={c}>{EQ_LABELS[c]}</option>)}
          </select>
        </div>
        <div className="form-group"><label>Nom *</label><input value={form.name} onChange={e => f('name', e.target.value)} /></div>
        <div style={{ display: 'flex', gap: 10 }}>
          <div className="form-group" style={{ flex: 1 }}><label>Marque</label><input value={form.brand} onChange={e => f('brand', e.target.value)} /></div>
          <div className="form-group" style={{ flex: 1 }}><label>Modèle</label><input value={form.model} onChange={e => f('model', e.target.value)} /></div>
        </div>
        <div style={{ display: 'flex', gap: 10 }}>
          <div className="form-group" style={{ flex: 1 }}><label>No série</label><input value={form.serial_number} onChange={e => f('serial_number', e.target.value)} /></div>
          <div className="form-group" style={{ flex: 1 }}><label>Asset tag</label><input value={form.asset_tag} onChange={e => f('asset_tag', e.target.value)} /></div>
        </div>
        <div style={{ display: 'flex', gap: 10 }}>
          <div className="form-group" style={{ flex: 1 }}><label>IP</label><input value={form.ip_address} onChange={e => f('ip_address', e.target.value)} /></div>
          <div className="form-group" style={{ flex: 1 }}><label>MAC</label><input value={form.mac_address} onChange={e => f('mac_address', e.target.value)} /></div>
        </div>
        <div className="form-group">
          <label>Statut</label>
          <select value={form.status} onChange={e => f('status', e.target.value)}>
            <option value="actif">Actif</option>
            <option value="inactif">Inactif</option>
            <option value="hors_service">Hors service</option>
          </select>
        </div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving || !form.name.trim()}>{saving ? '...' : 'Enregistrer'}</button>
        </div>
      </div>
    </div>
  )
}


// ── Tâches Tab ────────────────────────────────────────────────────────────────
const PRIORITY_COLORS = { basse: 'var(--c-muted)', normale: 'var(--brand)', haute: '#D97706', urgente: '#DC2626' }
const PRIORITY_LABELS = { basse: 'Basse', normale: 'Normale', haute: 'Haute', urgente: 'Urgente' }
const STATUS_LABELS_T = { en_cours: 'En cours', attente_info_client: 'Attente client', attente_info_sip: 'Attente SIP', complete: 'Complété', annule: 'Annulé' }
const STATUS_COLORS_T = { en_cours: 'var(--brand)', attente_info_client: '#D97706', attente_info_sip: '#7C3AED', complete: '#16A34A', annule: 'var(--c-faint)' }

// ── Photos d'installation (TASK-024) ────────────────────────────────────────────
function PhotosTab({ companyId }) {
  const [photos, setPhotos] = useState([])
  const [loading, setLoading] = useState(true)
  const [uploading, setUploading] = useState(false)
  const fileInput = useRef(null)

  const [docs, setDocs] = useState([])           // documents classés par Zéko (TASK-006.9)
  const load = () => Promise.all([api.get(`/v1/companies/${companyId}/photos`), api.get(`/v1/zeko/drops/company/${companyId}`).catch(() => ({ data: [] }))])
    .then(([r, d]) => { setPhotos(r.data); setDocs(d.data); setLoading(false) })
  useEffect(() => { load() }, [companyId])
  useLiveRefresh(['installation_photos', 'zeko_drops'], load)   // TASK-058 : photo ou document classe par Zeko

  async function openDoc(d) {
    const r = await api.get(`/v1/zeko/drops/${d.id}/file`, { responseType: 'blob' })
    window.open(URL.createObjectURL(r.data), '_blank')
  }
  async function removeDoc(d) {
    if (!await askConfirm(`Retirer « ${d.titre || d.filename} » de cette fiche ?`)) return
    await api.delete(`/v1/zeko/drops/${d.id}/classement`)
    load()
  }

  async function upload(file, ask = true) {
    const caption = ask ? (prompt('Légende (optionnel) :') || '') : ''
    setUploading(true)
    try {
      const fd = new FormData()
      fd.append('file', file)
      if (caption) fd.append('caption', caption)
      await api.post(`/v1/companies/${companyId}/photos`, fd, { headers: { 'Content-Type': 'multipart/form-data' } })
      await load()
    } finally {
      setUploading(false)
    }
  }

  // Ctrl+V d'une capture d'écran dans l'onglet (Philippe 2026-11-02) : ajoutée tout de suite, sans légende à taper.
  // Pas quand on écrit dans un champ (ex. la conversation avec Zéko garde son propre collage).
  useEffect(() => {
    const onPaste = e => {
      const t = e.target
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return
      const files = [...(e.clipboardData?.items || [])].filter(i => i.kind === 'file' && i.type.startsWith('image/')).map(i => i.getAsFile()).filter(Boolean)
      if (!files.length) return
      e.preventDefault()
      files.reduce((p, f) => p.then(() => upload(new File([f], `capture-${Date.now()}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type }), false)), Promise.resolve())
    }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [companyId])

  async function remove(photoId) {
    if (!await askConfirm('Retirer cette photo ?')) return
    try { await api.delete(`/v1/companies/${companyId}/photos/${photoId}`) } catch { /* la raison s'affiche en haut (services/api.js) */ }
    load()
  }

  if (loading) return <div className="empty-tab">Chargement...</div>

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <input ref={fileInput} type="file" accept="image/*" style={{ display: 'none' }}
          onChange={e => e.target.files[0] && upload(e.target.files[0])} />
        <button className="btn-secondary" disabled={uploading} onClick={() => fileInput.current.click()}>
          {uploading ? 'Envoi...' : '+ Ajouter une photo'}
        </button>
        <span style={{ marginLeft: 12, fontSize: 12, color: 'var(--c-faint)' }}>ou Ctrl+V pour coller une capture d'écran</span>
      </div>
      {docs.length > 0 && <>
        <div className="ifield-section-title" style={{ marginBottom: 8 }}>Documents classés par Zéko</div>
        <div style={{ border: '1px solid var(--c-border)', borderRadius: 8, marginBottom: 20 }}>
          {docs.map((d, i) => (
            <div key={d.id} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '8px 12px', borderTop: i ? '1px solid var(--c-border)' : 'none' }}>
              <span>📄</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600, fontSize: 14, cursor: 'pointer', color: 'var(--brand)' }} onClick={() => openDoc(d)}>{d.titre || d.filename}</div>
                <div style={{ fontSize: 12, color: 'var(--c-faint)' }}>{d.filename}{d.contact ? ` · ${d.contact}` : ''} · {new Date(d.created_at).toLocaleDateString('fr-CA')}</div>
              </div>
              <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => openDoc(d)}>Ouvrir</button>
              <button onClick={() => removeDoc(d)} style={{ color: '#DC2626', background: 'none', border: 'none', cursor: 'pointer', fontSize: 12 }}>Retirer</button>
            </div>
          ))}
        </div>
        <div className="ifield-section-title" style={{ marginBottom: 8 }}>Photos d'installation</div>
      </>}
      {photos.length === 0 && <div className="empty-tab">Aucune photo d'installation.</div>}
      {photos.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: 16 }}>
          {photos.map(p => (
            <div key={p.id} style={{ border: '1px solid var(--c-border)', borderRadius: 8, overflow: 'hidden', background: 'var(--c-surface)' }}>
              <a href={`${api.defaults.baseURL}${p.url}`} target="_blank" rel="noreferrer">
                <img src={`${api.defaults.baseURL}${p.url}`} alt={p.caption || 'Photo installation'}
                  style={{ width: '100%', height: 160, objectFit: 'cover', display: 'block' }} />
              </a>
              <div style={{ padding: '8px 10px' }}>
                <div style={{ fontSize: 13, color: 'var(--c-text-2)' }}>{p.caption || <span style={{ color: 'var(--c-faint)' }}>Sans légende</span>}</div>
                {p.ticket_id && <a href={`/tickets/${p.ticket_id}`} title="Image gardée pour ce ticket : elle se retire depuis le ticket"
                  style={{ display: 'inline-block', fontSize: 11, fontWeight: 600, marginTop: 4, padding: '1px 8px', borderRadius: 10, background: 'var(--c-tint-blue)', color: 'var(--c-on-blue)', textDecoration: 'none' }}>Ticket {p.ticket_number}</a>}
                <div style={{ fontSize: 11, color: 'var(--c-faint)', marginTop: 4, display: 'flex', justifyContent: 'space-between' }}>
                  <span>{p.uploaded_by || '—'} · {new Date(p.created_at).toLocaleDateString('fr-CA')}</span>
                  <button onClick={() => remove(p.id)} style={{ color: '#DC2626', background: 'none', border: 'none', cursor: 'pointer', fontSize: 11 }}>Retirer</button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// Plus affiché dans la fiche (2026-10-14) : les tâches iront dans les tickets ; gardé pour ce travail
function TachesTab({ companyId, companyName, onShowTask }) {
  const [tasks, setTasks] = useState([])
  const [loading, setLoading] = useState(true)
  const [showCompleted, setShowCompleted] = useState(false)

  const loadTasks = () => api.get(`/v1/tasks?company_id=${companyId}`).then(r => { setTasks(r.data); setLoading(false) })
  useEffect(() => { loadTasks() }, [companyId])
  useLiveRefresh(['tasks', 'task_reminders', 'task_checklist_items'], loadTasks)   // TASK-058

  async function toggleComplete(task) {
    if (task.completed) {
      const r = await api.put(`/v1/tasks/${task.id}`, { completed: false, status: 'en_cours' })
      setTasks(prev => prev.map(t => t.id === r.data.id ? r.data : t))
    } else {
      const r = await api.post(`/v1/tasks/${task.id}/complete`)
      setTasks(prev => prev.map(t => t.id === r.data.id ? r.data : t))
    }
  }

  const filtered = tasks.filter(t => showCompleted || !t.completed)

  if (loading) return <div className="empty-tab">Chargement...</div>

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, color: 'var(--c-muted)', cursor: 'pointer' }}>
          <input type="checkbox" checked={showCompleted} onChange={e => setShowCompleted(e.target.checked)} style={{ accentColor: 'var(--brand)' }} />
          Afficher complétées
        </label>
        <button className="btn-secondary" onClick={onShowTask} style={{ fontSize: 13 }}>+ Nouvelle tâche</button>
      </div>
      {filtered.length === 0 ? (
        <div className="empty-tab">Aucune tâche en cours pour ce client.</div>
      ) : (
        filtered.map(t => {
          const overdue = t.due_date && !t.completed && parseDay(t.due_date) < new Date(new Date().toDateString())
          return (
            <div key={t.id} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, padding: '12px 14px', borderRadius: 8, border: '1px solid var(--c-border)', marginBottom: 8, background: t.completed ? 'var(--c-surface-2)' : 'var(--c-surface)' }}>
              <input type="checkbox" checked={t.completed} onChange={() => toggleComplete(t)} style={{ width: 15, height: 15, accentColor: 'var(--brand)', marginTop: 2, cursor: 'pointer', flexShrink: 0 }} />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ fontSize: 14, fontWeight: 600, color: t.completed ? 'var(--c-faint)' : 'var(--c-text)', textDecoration: t.completed ? 'line-through' : 'none' }}>{t.title}</span>
                  <span style={{ fontSize: 11, fontWeight: 600, color: PRIORITY_COLORS[t.priority], background: 'var(--c-surface-3)', padding: '1px 6px', borderRadius: 8 }}>{PRIORITY_LABELS[t.priority]}</span>
                  <span style={{ fontSize: 11, fontWeight: 600, color: STATUS_COLORS_T[t.status], background: 'var(--c-surface-3)', padding: '1px 6px', borderRadius: 8 }}>{STATUS_LABELS_T[t.status]}</span>
                </div>
                {t.description && <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 3 }}>{t.description}</div>}
                <div style={{ fontSize: 12, color: overdue ? '#DC2626' : 'var(--c-faint)', marginTop: 4, display: 'flex', gap: 12 }}>
                  {t.due_date && <span>{overdue ? '⚠ ' : ''}Prévu : {new Date(t.due_date + 'T12:00:00').toLocaleDateString('fr-CA')}{t.due_time ? ` ${t.due_time}` : ''}</span>}
                  {t.assigned_name && <span>👤 {t.assigned_name}</span>}
                  {t.contact_name && <span>· <EntityLink kind="contact" id={t.contact_id}>{t.contact_name}</EntityLink></span>}
                  {t.ticket_title && <span>🎫 {t.ticket_title}</span>}
                </div>
                {t.subtasks?.length > 0 && (
                  <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 4 }}>
                    Checklist : {t.subtasks.filter(s => s.completed).length}/{t.subtasks.length}
                    {' '}{'▓'.repeat(t.subtasks.filter(s => s.completed).length)}{'░'.repeat(t.subtasks.length - t.subtasks.filter(s => s.completed).length)}
                  </div>
                )}
              </div>
            </div>
          )
        })
      )}
    </div>
  )
}
