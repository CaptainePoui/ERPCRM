import { useState, useEffect, useRef } from 'react'
import TestResult, { mailFailText } from '../components/TestResult'
import api from '../services/api'
import Autocomplete from '../components/Autocomplete'
import SignatureEditor from '../components/SignatureEditor'
import SalesRepsPanel from '../components/SalesRepsPanel'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { askConfirm } from '../components/Dialog'
import VoiceSection from '../components/VoiceSection'
import EmployeePrivileges from '../components/EmployeePrivileges'
import { can } from '../utils/privileges'
import EmployeeAccess, { ROLES } from '../components/EmployeeAccess'   // accès au gestionnaire ERPCRM (ex-Admin › Utilisateurs)
import { EmployeeDetails } from './EmployeePage'
import MobileAppSettings from '../components/MobileAppSettings'

const MONTHS = ['Jan','Fév','Mar','Avr','Mai','Jun','Jul','Aoû','Sep','Oct','Nov','Déc']
function fmt(n) { return new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(n) }

// Onglets (TASK-007.2, 2026-10-22) : Employes, Vendeurs (chacun son module de commission) ; Privileges (TASK-007.4,
// 2026-10-25) : compte de connexion, profil et exceptions de chacun. Chaque onglet n'apparait qu'avec son privilege.
const TABS = [['employes', 'Employés', () => can('employes')], ['vendeurs', 'Vendeurs', () => can('commissions')],
  ['privileges', 'Privilèges', () => can('administration', 'modifier')],
  ['app', "⚙️ Réglages de l'app", () => can('administration', 'modifier')]]   // TASK-064.1 : ex-« Paramètres » de l'app du cellulaire

// embedded : affiché dans Administration › Employés (Philippe 2026-12-10 : une seule place pour l'employé) ; l'onglet de
// la page est alors gardé dans ?emp= pour ne pas se mêler à l'onglet d'Administration (?tab=).
export default function Employees({ embedded = false }) {
  const [params, setParams] = useSearchParams()
  const key = embedded ? 'emp' : 'tab'
  const tabs = TABS.filter(([, , ok]) => ok())
  const tab = (tabs.find(([k]) => k === params.get(key)) || tabs[0] || [])[0]
  const pick = k => setParams(p => { const n = new URLSearchParams(p); if (k === 'employes') n.delete(key); else n.set(key, k); return n }, { replace: true })
  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', marginBottom: 20 }}>
        {!embedded && <h2 style={{ fontSize: 22, fontWeight: 700, margin: 0 }}>👷 Employés</h2>}
        <div className="filter-tabs" style={{ marginBottom: 0 }}>
          {tabs.map(([k, l]) => (
            <button key={k} className={`filter-tab${tab === k ? ' active' : ''}`} onClick={() => pick(k)}>{l}</button>
          ))}
        </div>
      </div>
      {tab === 'employes' && <EmployeesTab />}
      {tab === 'vendeurs' && <SalesRepsPanel />}
      {tab === 'privileges' && <EmployeePrivileges />}
      {tab === 'app' && <MobileAppSettings />}
    </div>
  )
}

function EmployeesTab() {
  const [employees, setEmployees] = useState([])
  const [payments, setPayments] = useState([])
  const [contacts, setContacts] = useState([])
  const [showAdd, setShowAdd] = useState(false)
  const [showPay, setShowPay] = useState(null) // employee contact_id
  const [payForm, setPayForm] = useState({ amount: '', period_year: new Date().getFullYear(), period_month: new Date().getMonth() + 1, notes: '' })
  const [markingPaid, setMarkingPaid] = useState(null) // payment id
  const [interacRef, setInteracRef] = useState({})
  const [dash, setDash] = useState({})               // tableau de bord de chaque employé (TASK-007.6)
  const nav = useNavigate()
  const [openId, setOpenId] = useState(null)         // employé ouvert sous sa bannière (clic sur la bande)
  const [users, setUsers] = useState([])             // comptes de connexion (ex-Admin › Utilisateurs)
  const [voipServers, setVoipServers] = useState([])
  const admin = can('administration', 'modifier')
  const today = new Date()

  useEffect(() => { load() }, [])
  async function loadUsers() {
    if (!admin) return
    api.get('/v1/admin/users').then(r => setUsers(r.data)).catch(() => {})
  }
  useEffect(() => {
    api.get('/v1/employees/dashboard').then(r => setDash(Object.fromEntries(r.data.map(x => [x.contact_id, x])))).catch(() => {})
    loadUsers()
    if (admin) api.get('/v1/settings/voip-servers').then(r => setVoipServers(r.data.servers.filter(x => x.provider === 'ucm'))).catch(() => {})
  }, [])
  const linked = new Set(employees.map(e => e.user_id).filter(Boolean))
  const freeUsers = users.filter(u => !linked.has(u.id))

  async function load() {
    const [e, p, c] = await Promise.all([
      api.get('/v1/employees'),
      can('salaires') ? api.get('/v1/employees/payments') : { data: [] },      // paies : privilege Salaires
      can('clients') ? api.get('/v1/contacts') : { data: [] },
    ])
    setEmployees(e.data)
    setPayments(p.data)
    setContacts(c.data)
  }

  const contactItems = contacts
    .filter(c => !employees.find(e => e.contact_id === c.id))
    .map(c => ({ id: c.id, label: `${c.first_name} ${c.last_name}`.trim(), sub: c.email || '' }))

  async function addEmployee(contact) {
    if (!contact) return
    await api.post('/v1/employees', { contact_id: contact.id })
    setShowAdd(false)
    load()
  }

  async function markPaid(payment) {
    setMarkingPaid(payment.id)
    try {
      await api.post(`/v1/employees/payments/${payment.id}/pay`, {
        interac_confirmation: interacRef[payment.id] || null
      })
      load()
    } finally { setMarkingPaid(null) }
  }

  async function createPayment() {
    if (!showPay || !payForm.amount) return
    await api.post('/v1/employees/payments', {
      employee_id: showPay,
      period_year: payForm.period_year,
      period_month: payForm.period_month,
      amount: parseFloat(payForm.amount),
      notes: payForm.notes || null,
    })
    setShowPay(null)
    setPayForm({ amount: '', period_year: today.getFullYear(), period_month: today.getMonth() + 1, notes: '' })
    load()
  }

  const pending = payments.filter(p => p.status === 'a_payer')
  const paid = payments.filter(p => p.status === 'paye')

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 16 }}>
        <button className="btn-primary" onClick={() => setShowAdd(true)}>+ Ajouter un employé</button>
      </div>

      {/* ── Cartes des employés (TASK-007.6) : petit tableau de bord + « Modifier » qui ouvre sa page ── */}
      {employees.length === 0 && <div style={{ padding: 32, textAlign: 'center', color: 'var(--c-faint)', background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, marginBottom: 24 }}>Aucun employé.</div>}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginBottom: 24 }}>
        {employees.map(e => <EmployeeCard key={e.contact_id} e={e} acc={users.find(u => u.id === e.user_id)} d={dash[e.contact_id]} admin={admin}
          open={openId === e.contact_id} onChanged={() => { load(); loadUsers() }} onEdit={() => setOpenId(openId === e.contact_id ? null : e.contact_id)} />)}
      </div>

      {/* Accès ERPCRM reliés à aucun employé : visibles ici pour ne rien perdre (ex-Admin › Utilisateurs) */}
      {admin && freeUsers.length > 0 && (
        <div style={{ background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: '14px 20px', marginBottom: 24 }}>
          <div style={{ fontWeight: 700, marginBottom: 4 }}>Accès ERPCRM sans fiche d'employé ({freeUsers.length})</div>
          <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 8 }}>Pour le relier : clique sur l'employé, section « Accès au gestionnaire ERPCRM », puis « relier un accès qui existe déjà ».</div>
          {freeUsers.map(u => (
            <div key={u.id} style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', padding: '6px 0', fontSize: 13, opacity: u.is_active ? 1 : 0.6 }}>
              <b style={{ flex: '1 1 160px' }}>{u.full_name}</b><span style={{ color: 'var(--c-muted)' }}>{u.email}</span>
              <span>{(ROLES.find(r => r[0] === u.role) || [, u.role])[1]}</span>
              <button className={`adm-toggle ${u.is_active ? 'active' : 'inactive'}`} onClick={async () => { await api.put(`/v1/admin/users/${u.id}`, { is_active: !u.is_active }); loadUsers() }}>{u.is_active ? 'Actif' : 'Inactif'}</button>
            </div>
          ))}
        </div>
      )}


      {/* ── À payer ── */}
      {pending.length > 0 && (
        <div style={{ background: 'var(--c-tint-amber)', border: '1px solid #FDE047', borderRadius: 12, padding: 20, marginBottom: 20 }}>
          <h3 style={{ fontSize: 14, fontWeight: 700, color: 'var(--c-on-amber)', marginBottom: 14 }}>À PAYER ({pending.length})</h3>
          {pending.map(p => (
            <div key={p.id} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '10px 0', borderBottom: '1px solid #FDE04740' }}>
              <div style={{ flex: 1 }}>
                <span style={{ fontWeight: 600 }}>{p.first_name} {p.last_name}</span>
                <span style={{ color: 'var(--c-on-amber)', fontSize: 13, marginLeft: 10 }}>
                  {MONTHS[p.period_month - 1]} {p.period_year}
                </span>
              </div>
              <span style={{ fontWeight: 700, fontSize: 15, color: 'var(--c-text)' }}>{fmt(p.amount)}</span>
              <input
                placeholder="No confirmation Interac"
                value={interacRef[p.id] || ''}
                onChange={e => setInteracRef(prev => ({ ...prev, [p.id]: e.target.value }))}
                style={{ fontSize: 12, padding: '5px 10px', border: '1px solid var(--c-border-strong)', borderRadius: 6, width: 180 }}
              />
              <button className="btn-primary" style={{ fontSize: 12 }} disabled={markingPaid === p.id} onClick={() => markPaid(p)}>
                {markingPaid === p.id ? '...' : 'Marquer payé'}
              </button>
            </div>
          ))}
        </div>
      )}

      {/* ── Historique ── */}
      {paid.length > 0 && (
        <div style={{ background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 20 }}>
          <h3 style={{ fontSize: 14, fontWeight: 700, color: 'var(--c-muted)', marginBottom: 14 }}>HISTORIQUE</h3>
          {paid.slice(0, 20).map(p => (
            <div key={p.id} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '8px 0', borderBottom: '1px solid var(--c-surface-3)', fontSize: 13 }}>
              <div style={{ flex: 1, color: 'var(--c-text-2)' }}>
                <span style={{ fontWeight: 500 }}>{p.first_name} {p.last_name}</span>
                <span style={{ color: 'var(--c-faint)', marginLeft: 8 }}>{MONTHS[p.period_month - 1]} {p.period_year}</span>
              </div>
              <span style={{ fontWeight: 600 }}>{fmt(p.amount)}</span>
              {p.interac_confirmation && <span style={{ color: 'var(--c-muted)', fontSize: 11 }}>#{p.interac_confirmation}</span>}
              <span style={{ color: '#059669', fontWeight: 600, fontSize: 12 }}>✓ Payé</span>
            </div>
          ))}
        </div>
      )}

      {/* ── Modal ajouter employé ── */}
      {showAdd && (
        <div className="modal-overlay">
          <div className="modal-box" onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Ajouter un employé</h3>
            <Autocomplete label="Contact" items={contactItems} value={null} onSelect={addEmployee} placeholder="Rechercher un contact..." autoFocus />
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setShowAdd(false)}>Annuler</button>
            </div>
          </div>
        </div>
      )}

      {/* ── Modal créer paiement salaire ── */}
      {showPay && (
        <div className="modal-overlay">
          <div className="modal-box" onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Ajouter un salaire à payer</h3>
            <div style={{ display: 'flex', gap: 10 }}>
              <div className="form-group" style={{ flex: 1 }}>
                <label>Année</label>
                <input type="number" value={payForm.period_year} onChange={e => setPayForm(p => ({ ...p, period_year: +e.target.value }))} />
              </div>
              <div className="form-group" style={{ flex: 1 }}>
                <label>Mois</label>
                <select value={payForm.period_month} onChange={e => setPayForm(p => ({ ...p, period_month: +e.target.value }))}>
                  {MONTHS.map((m, i) => <option key={i} value={i+1}>{m}</option>)}
                </select>
              </div>
            </div>
            <div className="form-group">
              <label>Montant ($) *</label>
              <input type="number" step="0.01" value={payForm.amount} onChange={e => setPayForm(p => ({ ...p, amount: e.target.value }))} autoFocus />
            </div>
            <div className="form-group">
              <label>Notes</label>
              <input value={payForm.notes} onChange={e => setPayForm(p => ({ ...p, notes: e.target.value }))} />
            </div>
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setShowPay(null)}>Annuler</button>
              <button className="btn-primary" onClick={createPayment} disabled={!payForm.amount}>Créer</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

const fmtWhen = t => t ? new Date(t).toLocaleString('fr-CA', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'jamais'

// Une tuile du petit tableau de bord
function Tile({ label, value, sub, warn }) {
  return (
    <div style={{ background: 'var(--c-surface-2, var(--c-bg))', borderRadius: 8, padding: '8px 10px', minWidth: 0 }}>
      <div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase', letterSpacing: '.03em' }}>{label}</div>
      <div style={{ fontSize: 18, fontWeight: 700, color: warn ? '#D97706' : 'var(--c-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{value}</div>
      {sub && <div style={{ fontSize: 11, color: 'var(--c-faint)' }}>{sub}</div>}
    </div>
  )
}

// Carte d'un employé (TASK-007.6, Philippe 2026-12-10 : « juste un bouton Modifier… un petit dashboard sur ce cube-là ») :
// fois dans ERPCRM et dans l'app (30 jours), courriels non lus, prochain RDV, dépenses à lui rembourser.
export function EmployeeDash({ d }) {
  if (!d) return null
  if (!d.has_access) return <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Pas d'accès à ERPCRM : rien à mesurer.</div>
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 8 }}>   {/* une ligne si la place le permet, sinon passe à la ligne */}
      <Tile label="ERPCRM (30 j)" value={`${d.erp_days} jour${d.erp_days > 1 ? 's' : ''}`} sub={`dernier : ${fmtWhen(d.erp_last)}`} />
      <Tile label="App cellulaire (30 j)" value={`${d.app_opens} fois`} sub={`dernier : ${fmtWhen(d.app_last)}`} />
      <Tile label="Courriels non lus" value={d.unread_mail} warn={d.unread_mail > 0} />
      <Tile label="Prochain RDV" value={d.next_rdv ? fmtWhen(d.next_rdv.start_at) : '—'} sub={d.next_rdv ? [d.next_rdv.company, d.next_rdv.title].filter(Boolean).join(' · ') : 'aucun'} />
      {d.expenses_owed && <Tile label="Dépenses à lui rembourser" value={fmt(d.expenses_owed.total)} sub={`${d.expenses_owed.n} dépense${d.expenses_owed.n > 1 ? 's' : ''}${d.expenses_owed.before_n ? ` (dont ${d.expenses_owed.before_n} d'avant l'app)` : ''}`} warn={d.expenses_owed.total > 0} />}
    </div>
  )
}

// Bannière qui s'ajuste à SA largeur (pas à l'écran) : large = une ligne (nom | chiffres | › à droite) ;
// étroite = nom et › en haut, chiffres dessous (qui passent eux-mêmes à la ligne s'il le faut)
function useWide(min) {
  const ref = useRef(null)
  const [wide, setWide] = useState(true)
  useEffect(() => {
    if (!ref.current || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([en]) => setWide(en.contentRect.width >= min))
    ro.observe(ref.current)
    return () => ro.disconnect()
  }, [min])
  return [ref, wide]
}

function EmployeeCard({ e, acc, d, admin, open, onEdit, onChanged }) {
  const [ref, wide] = useWide(1000)
  return (
    <div ref={ref} style={{ background: 'var(--c-surface)', border: `1px solid ${open ? 'var(--c-primary, #1E3A8A)' : 'var(--c-border)'}`, borderRadius: 12, padding: '14px 20px', opacity: e.is_active === false && !open ? 0.6 : 1 }}>
      {/* Philippe 2026-12-11 : « enlève le Modifier, qu'on aille juste à cliquer sur cette bande » : un clic ouvre, un autre ferme */}
      <div role="button" tabIndex={0} title={open ? 'Fermer' : 'Ouvrir la fiche'} onClick={onEdit} onKeyDown={ev => { if (ev.key === 'Enter') onEdit() }}
        style={{ display: 'flex', alignItems: 'center', gap: '12px 20px', flexWrap: wide ? 'nowrap' : 'wrap', cursor: 'pointer' }}>
        <div style={{ flex: wide ? '0 0 260px' : '1 1 200px', minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 16 }}>{e.first_name} {e.last_name}</div>
          {e.email && <div style={{ fontSize: 12, color: 'var(--c-muted)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{e.email}</div>}
          {admin && <div style={{ fontSize: 12, color: acc ? (acc.is_active ? '#059669' : '#DC2626') : 'var(--c-faint)' }}>
            {acc ? `${acc.is_active ? 'Accès ERPCRM actif' : 'Accès ERPCRM coupé'} · ${(ROLES.find(r => r[0] === acc.role) || [, acc.role])[1]}${acc.voip_extension ? ` · poste ${acc.voip_extension}` : ''}${acc.lock?.banned || acc.lock?.locked_until ? ' · BLOQUÉ' : ''}` : 'Pas d\'accès à ERPCRM'}</div>}
        </div>
        <div style={{ flex: wide ? '1 1 0' : '1 1 100%', minWidth: 0, order: wide ? 2 : 3 }}><EmployeeDash d={d} /></div>
        <span style={{ fontSize: 18, color: 'var(--c-muted)', flexShrink: 0, order: wide ? 3 : 2, transform: open ? 'rotate(90deg)' : 'none', transition: 'transform .15s' }}>›</span>
      </div>
      {open && <div style={{ marginTop: 14, paddingTop: 14, borderTop: '1px solid var(--c-border)' }}>
        <EmployeeDetails id={e.contact_id} onChanged={onChanged} />
        <div style={{ display: 'flex', justifyContent: 'flex-end' }}><button className="btn-secondary" onClick={onEdit}>Fermer</button></div>
      </div>}
    </div>
  )
}

// Signature des courriels de communication d'un employe (TASK-007.1, 2026-10-08) : reliee a son compte de connexion,
// ajoutee aux courriels de tickets et de taches qu'il envoie -- jamais aux factures, devis ni avis de retard.
export function SignatureModal({ employee, onClose, onSaved, inline = false }) {
  const [users, setUsers] = useState([])
  const [userId, setUserId] = useState(employee.user_id || '')
  const [html, setHtml] = useState(null)
  const [preview, setPreview] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [mail, setMail] = useState(null)         // courriels de l'employe (TASK-047.2)
  const [mailForm, setMailForm] = useState({ work_email: '', password: '', personal_email: '', sync_since: '' })
  const [testMsg, setTestMsg] = useState(null)
  useEffect(() => {
    api.get('/v1/employees/users').then(r => setUsers(r.data))
    api.get(`/v1/employees/${employee.contact_id}/signature`).then(r => setHtml(r.data.html))
    api.get(`/v1/employees/${employee.contact_id}/mail`).then(r => {
      setMail(r.data)
      setMailForm({ work_email: r.data.work_email || '', password: '', personal_email: r.data.personal_email || '', sync_since: r.data.sync_since || '' })
    })
  }, [employee.contact_id])

  async function testBox() {
    setTestMsg({ busy: true })
    try {
      const r = await api.post(`/v1/mailboxes/${mail.mailbox_id}/test`)
      setTestMsg({ ok: true, text: `Connexion réussie : ${r.data.inbox_count} courriel(s) dans la boîte, envoi OK` })
    } catch (e) { const raw = e.response?.data?.detail || e.message; setTestMsg({ ok: false, text: mailFailText(raw), raw }) }
  }

  // Enregistre seulement la boîte (sans fermer ni toucher à la signature), puis la teste (TASK-047.25)
  const [mailSaving, setMailSaving] = useState(false)
  async function saveMail() {
    if (!mailForm.work_email && mail.work_email && !await askConfirm(`Retirer la boîte ${mail.work_email} d'ERPCRM ? Ses courriels copiés n'apparaîtront plus dans Courriels (rien n'est effacé dans la boîte elle-même).`)) return
    setMailSaving(true); setTestMsg(null)
    try {
      await api.put(`/v1/employees/${employee.contact_id}/mail`, { work_email: mailForm.work_email || null, password: mailForm.password || null,
        personal_email: mailForm.personal_email || null, sync_since: mailForm.sync_since || null })
      const r = await api.get(`/v1/employees/${employee.contact_id}/mail`)
      setMail(r.data)
      setMailForm({ work_email: r.data.work_email || '', password: '', personal_email: r.data.personal_email || '', sync_since: r.data.sync_since || '' })
      setMailSaving(false)
      if (r.data.mailbox_id && r.data.has_password) {
        setTestMsg({ busy: true })
        try {
          const t = await api.post(`/v1/mailboxes/${r.data.mailbox_id}/test`)
          setTestMsg({ ok: true, text: `Enregistré. Connexion réussie : ${t.data.inbox_count} courriel(s) dans la boîte, envoi OK` })
        } catch (e) { const raw = e.response?.data?.detail || e.message; setTestMsg({ ok: false, text: 'Enregistré, mais ' + mailFailText(raw).charAt(0).toLowerCase() + mailFailText(raw).slice(1), raw }) }
      } else setTestMsg({ ok: true, text: 'Enregistré' })
    } catch (e) { setMailSaving(false); setTestMsg({ ok: false, text: e.response?.data?.detail || 'Non enregistré' }) }
  }

  async function save() {
    setSaving(true); setError('')
    try {
      if ((employee.user_id || '') !== userId) await api.patch(`/v1/employees/${employee.contact_id}`, { user_id: userId || null })
      if (mail && (mailForm.work_email !== (mail.work_email || '') || mailForm.password || mailForm.personal_email !== (mail.personal_email || '')
          || mailForm.sync_since !== (mail.sync_since || ''))) {
        if (!mailForm.work_email && mail.work_email && !await askConfirm(`Retirer la boîte ${mail.work_email} d'ERPCRM ? Ses courriels copiés n'apparaîtront plus dans Courriels (rien n'est effacé dans la boîte elle-même).`)) { setSaving(false); return }
        await api.put(`/v1/employees/${employee.contact_id}/mail`, { work_email: mailForm.work_email || null, password: mailForm.password || null,
          personal_email: mailForm.personal_email || null, sync_since: mailForm.sync_since || null })
      }
      await api.put(`/v1/employees/${employee.contact_id}/signature`, { html })
      onSaved()
    } catch (e) { setError(e.response?.data?.detail || 'Erreur : non enregistré'); setSaving(false) }
  }

  const previewDoc = `<!doctype html><html><head><meta charset="utf-8"><style>body{margin:16px;font-family:Arial,sans-serif;font-size:14px;color:#333}p{margin:0}img{max-width:100%}a{color:#1D4ED8}hr{border:none;border-top:1px solid #D1D5DB;margin:8px 0}</style></head><body>${(html || '').replace(/<p([^>]*)><\/p>/g, '<p$1><br></p>')}</body></html>`
  const Wrap = inline ? InlineBox : ModalBox
  return (
    <Wrap width={820}>
        <h3 className="modal-title">{inline ? '✉ Courriels et signature' : `Courriels et signature — ${employee.first_name} ${employee.last_name}`}</h3>
        <p style={{ fontSize: 13, color: 'var(--c-muted)', marginTop: 0 }}>
          La signature est ajoutée au bas des courriels de communication (tickets, tâches) envoyés par son compte de connexion. Jamais sur les factures, devis ou avis de retard.
          Vous pouvez coller votre signature actuelle (Outlook, Gmail) : la mise en forme est gardée.
        </p>
        <div className="form-group">
          <label>Compte de connexion de cet employé</label>
          <select value={userId} onChange={e => setUserId(e.target.value)} style={{ width: '100%' }}>
            <option value="">— Aucun (la signature ne sera pas utilisée) —</option>
            {users.map(u => <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>)}
          </select>
        </div>
        {mail && (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 12 }}>
            <div className="form-group" style={{ margin: 0 }}>
              <label>Courriel professionnel (connexion et sa boîte)</label>
              <input style={{ width: '100%', boxSizing: 'border-box' }} value={mailForm.work_email} placeholder="prenom@simpleip.tel"
                onChange={e => setMailForm({ ...mailForm, work_email: e.target.value })} />
              {mailForm.work_email && (
                <input style={{ width: '100%', boxSizing: 'border-box', marginTop: 6 }} type="password" autoComplete="new-password" value={mailForm.password}
                  placeholder={mail.has_password && mailForm.work_email === mail.work_email ? '•••••••• (enregistré, chiffré — vide = le garder)' : 'Mot de passe de la boîte (pour la voir dans Courriels)'}
                  onChange={e => setMailForm({ ...mailForm, password: e.target.value })} />
              )}
              <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 4 }}>
                Sert à se connecter à ERPCRM ; sa boîte apparaît dans Courriels, visible seulement par lui et le patron.
                {mail.mailbox_id && <> {' '}<button type="button" className="btn-secondary" style={{ fontSize: 11, padding: '1px 8px' }} onClick={testBox} disabled={testMsg?.busy}>{testMsg?.busy ? '…' : 'Tester'}</button></>}
              </div>
              {mail.sync_error && <div style={{ fontSize: 12, color: '#DC2626' }}>Copie impossible (nouvel essai aux 10 min) : {mail.sync_error}</div>}
              <TestResult res={testMsg} />
            </div>
            <div className="form-group" style={{ margin: 0 }}>
              <label>Courriel personnel</label>
              <input style={{ width: '100%', boxSizing: 'border-box' }} value={mailForm.personal_email} placeholder="adresse personnelle"
                onChange={e => setMailForm({ ...mailForm, personal_email: e.target.value })} />
              <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 4 }}>Sert seulement à lui envoyer ses paies ou à lui écrire.</div>
              <button type="button" className="btn-primary" style={{ marginTop: 10 }} onClick={saveMail} disabled={mailSaving || testMsg?.busy}>
                {mailSaving ? '…' : 'Enregistrer les courriels'}</button>
            </div>
          </div>
        )}
        <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
          <button type="button" className={preview ? 'btn-secondary' : 'btn-primary'} style={{ fontSize: 12, padding: '4px 12px' }} onClick={() => setPreview(false)}>Modifier</button>
          <button type="button" className={preview ? 'btn-primary' : 'btn-secondary'} style={{ fontSize: 12, padding: '4px 12px' }} onClick={() => setPreview(true)}>Aperçu</button>
        </div>
        {html === null ? <div style={{ padding: 20, color: 'var(--c-faint)' }}>Chargement…</div>
          : preview ? <iframe title="Aperçu de la signature" sandbox="" srcDoc={previewDoc} style={{ width: '100%', height: 300, border: '1px solid var(--c-border-strong)', borderRadius: 8, background: '#fff' }} />
          : <SignatureEditor value={html} onChange={setHtml} />}
        {error && <div style={{ color: '#DC2626', fontSize: 13, marginTop: 8 }}>{error}</div>}
        <div className="modal-actions">
          {!inline && <button className="btn-secondary" onClick={onClose} disabled={saving}>Annuler</button>}
          <button className="btn-primary" onClick={save} disabled={saving || html === null}>{saving ? '…' : 'Enregistrer'}</button>
        </div>
    </Wrap>
  )
}

// Même contenu en fenêtre (ancienne liste) ou dans la page de l'employé (TASK-007.6 : « juste un bouton Modifier »)
function ModalBox({ children, width }) {
  return <div className="modal-overlay"><div className="modal-box" style={{ maxWidth: width, width: '100%' }} onClick={e => e.stopPropagation()}>{children}</div></div>
}
export function InlineBox({ children }) {
  return <div style={{ background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 20, marginBottom: 16 }}>{children}</div>
}


// Prise de RDV en ligne (TASK-026.11) : technicien propose au client sur /rdv ; le client voit seulement ses heures
// libres, calculees avec SA marge (Philippe 30/30, les autres 0 par defaut) et les agendas Google coches ici.
export function AgendaModal({ employee, onClose, inline = false }) {
  const [b, setB] = useState(null)
  const [calendars, setCalendars] = useState([])
  const [err, setErr] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    api.get(`/v1/employees/${employee.contact_id}/booking`).then(r => setB(r.data))
    api.get('/v1/employees/calendars').then(r => setCalendars(r.data)).catch(() => setCalendars([]))
  }, [employee.contact_id])
  const set = (k, v) => { setB(p => ({ ...p, [k]: v })); setErr('') }
  async function save() {
    setSaving(true); setErr('')
    try { await api.put(`/v1/employees/${employee.contact_id}/booking`, b); if (inline) setErr('✓ Enregistré'); else onClose() }
    catch (e) { setErr(e.response?.data?.detail || 'Refusé') } finally { setSaving(false) }
  }
  const full = `${employee.first_name} ${employee.last_name}`.trim()
  const Wrap = inline ? InlineBox : ModalBox
  return (
    <Wrap width={560}>
        <h3 className="modal-title">{inline ? '📅 Agenda (prise de RDV en ligne)' : `Agenda de ${full}`}</h3>
        {!b ? <div style={{ color: 'var(--c-muted)' }}>Chargement…</div> : <>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 14 }}>
            <input type="checkbox" checked={b.booking_enabled} onChange={e => set('booking_enabled', e.target.checked)} />
            Réservable en ligne (proposé aux clients sur la page de prise de RDV)
          </label>
          {!employee.user_id && <div style={{ fontSize: 12, color: 'var(--c-on-amber)' }}>Il faut d'abord lui relier un compte de connexion : le RDV réservé lui est assigné.</div>}
          <div className="form-group"><label>Nom affiché au client</label>
            <input value={b.booking_name || ''} placeholder={full} onChange={e => set('booking_name', e.target.value)} /></div>
          <div style={{ display: 'flex', gap: 12 }}>
            <div className="form-group" style={{ flex: 1 }}><label>Libre avant ses RDV (min)</label>
              <input type="number" min={0} max={240} value={b.buffer_before} onChange={e => set('buffer_before', parseInt(e.target.value, 10) || 0)} /></div>
            <div className="form-group" style={{ flex: 1 }}><label>Libre après ses RDV (min)</label>
              <input type="number" min={0} max={240} value={b.buffer_after} onChange={e => set('buffer_after', parseInt(e.target.value, 10) || 0)} /></div>
          </div>
          <div className="form-group"><label>Agendas Google qui le rendent occupé</label>
            {calendars.length === 0 && <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>Aucun agenda Google lu (Administration → Intégrations).</div>}
            {calendars.map(cal => (
              <label key={cal} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 13, textTransform: 'none', letterSpacing: 0, fontWeight: 400 }}>
                <input type="checkbox" checked={b.busy_calendars.includes(cal)}
                  onChange={e => set('busy_calendars', e.target.checked ? [...b.busy_calendars, cal] : b.busy_calendars.filter(x => x !== cal))} />
                {cal}
              </label>
            ))}
            <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>Les RDV dont le ticket lui est assigné le rendent aussi occupé, peu importe l'agenda.</div>
          </div>
          {err && <div style={{ color: err.startsWith('✓') ? '#059669' : '#DC2626', fontSize: 13 }}>{err}</div>}
        </>}
        <div className="modal-actions">
          {!inline && <button className="btn-secondary" onClick={onClose}>Annuler</button>}
          <button className="btn-primary" onClick={save} disabled={saving || !b}>{saving ? '...' : 'Enregistrer'}</button>
        </div>
    </Wrap>
  )
}

