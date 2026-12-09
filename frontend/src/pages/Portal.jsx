import { useState, useEffect } from 'react'
import api from '../services/api'
import './Portal.css'
import { parseDay } from '../utils/date'
import { askConfirm } from '../components/Dialog'
import DocumentView from '../components/DocumentView'

const PORTAL_KEY = 'portal_session'

function getSession() {
  try { return JSON.parse(localStorage.getItem(PORTAL_KEY)) } catch { return null }
}

export default function Portal() {
  const [session, setSession] = useState(() => getSession())
  // TASK-017.2 : le n° du devis / de la facture dans un courriel mène ici (?devis=… / ?facture=…), après la connexion au besoin
  const [focus] = useState(() => {
    const q = new URLSearchParams(window.location.search)
    return q.get('devis') ? { tab: 'devis', id: q.get('devis') } : q.get('facture') ? { tab: 'invoices', id: q.get('facture') } : null
  })

  function handleLogin(sess) {
    localStorage.setItem(PORTAL_KEY, JSON.stringify(sess))
    // Store portal token separately from internal token
    localStorage.setItem('portal_token', sess.access_token)
    setSession(sess)
  }

  function handleLogout() {
    localStorage.removeItem(PORTAL_KEY)
    localStorage.removeItem('portal_token')
    setSession(null)
  }

  if (!session) return <PortalLogin onLogin={handleLogin} />
  return <PortalDashboard session={session} onLogout={handleLogout} focus={focus}
    onPerms={perms => setSession(s => { const n = { ...s, permissions: perms }; localStorage.setItem(PORTAL_KEY, JSON.stringify(n)); return n })} />
}

// ── InvoicesTab ──────────────────────────────────────────────────────────────

function InvoicesTab({ invoices, onRefresh, fmt, fmtDate, highlight }) {
  const [selected, setSelected] = useState({})  // { invoice_id: amount }
  const [paymentRequests, setPaymentRequests] = useState(null)
  const [methods, setMethods] = useState([])
  const [methodCode, setMethodCode] = useState('interac')
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([
      portalApi.get('/v1/portal/payment-methods'),
      portalApi.get('/v1/portal/payment-requests'),
    ]).then(([m, r]) => {
      setMethods(m.data)
      setPaymentRequests(r.data)
      if (m.data.length > 0) setMethodCode(m.data[0].code)
    }).catch(() => {})
  }, [])

  function toggleInvoice(inv) {
    setSelected(prev => {
      const next = { ...prev }
      if (next[inv.id]) {
        delete next[inv.id]
      } else {
        next[inv.id] = inv.balance > 0 ? inv.balance : inv.total_ttc
      }
      return next
    })
  }

  function selectAll() {
    const next = {}
    invoices.filter(i => i.balance > 0.01).forEach(i => { next[i.id] = i.balance })
    setSelected(next)
  }

  const selectedTotal = Object.values(selected).reduce((s, v) => s + v, 0)
  const selectedCount = Object.keys(selected).length

  async function submitPaymentRequest() {
    if (selectedCount === 0) return
    setSubmitting(true)
    setError('')
    setResult(null)
    try {
      const r = await portalApi.post('/v1/portal/payment-request', {
        method_code: methodCode,
        allocations: Object.entries(selected).map(([invoice_id, amount]) => ({ invoice_id, amount })),
      })
      setResult(r.data)
      setSelected({})
      // Rafraichir la liste et les demandes
      const [inv, req] = await Promise.all([
        portalApi.get('/v1/portal/invoices'),
        portalApi.get('/v1/portal/payment-requests'),
      ])
      onRefresh()
      setPaymentRequests(req.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur lors de la demande')
    } finally { setSubmitting(false) }
  }

  function downloadPdf(invId, invNumber) {
    track('facture_pdf', invId, invNumber)     // TASK-017.3
    const token = localStorage.getItem('portal_token')
    const a = document.createElement('a')
    a.href = `/api/v1/portal/invoices/${invId}/pdf`
    a.download = `facture-${invNumber}.pdf`
    // Fetch with auth header and create blob URL
    fetch(`/api/v1/portal/invoices/${invId}/pdf`, { headers: { Authorization: `Bearer ${token}` } })
      .then(r => r.blob())
      .then(blob => {
        const url = URL.createObjectURL(blob)
        a.href = url
        document.body.appendChild(a)
        a.click()
        document.body.removeChild(a)
        URL.revokeObjectURL(url)
      })
  }

  const pendingPRs = (paymentRequests || []).filter(p => ['pending', 'processing'].includes(p.status))

  return (
    <div>
      {/* Demandes en attente */}
      {pendingPRs.length > 0 && (
        <div style={{ background: 'var(--c-tint-blue)', border: '1px solid #BFDBFE', borderRadius: 8, padding: '12px 16px', marginBottom: 18 }}>
          <strong style={{ color: 'var(--c-on-blue)', fontSize: 14 }}>Paiements en attente de confirmation</strong>
          {pendingPRs.map(pr => (
            <div key={pr.id} style={{ marginTop: 8, fontSize: 13, color: 'var(--c-on-blue)' }}>
              <strong>{pr.reference}</strong> &mdash; {fmt(pr.amount)} par {pr.method_name}
              <span style={{ color: 'var(--c-muted)', marginLeft: 8 }}>Soumis le {pr.created_at ? new Date(pr.created_at).toLocaleDateString('fr-CA') : ''}</span>
            </div>
          ))}
          <p style={{ marginTop: 8, fontSize: 12, color: 'var(--c-muted)' }}>
            Ces paiements sont en attente de traitement. Vos factures seront mises à jour dès confirmation.
          </p>
        </div>
      )}

      {/* Liste des factures */}
      <table className="portal-table">
        <thead>
          <tr>
            <th style={{ width: 32 }}></th>
            <th>Date</th>
            <th>Numéro</th>
            <th>Statut</th>
            <th style={{ textAlign: 'right' }}>Total</th>
            <th style={{ textAlign: 'right' }}>Solde</th>
            <th>Échéance</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {invoices.map(inv => {
            const isSelectable = inv.balance > 0.01
            const isSelected = !!selected[inv.id]
            return (
              <tr key={inv.id} ref={el => { if (el && highlight === inv.id) el.scrollIntoView({ block: 'center' }) }}
                style={{ opacity: isSelectable ? 1 : 0.6, ...(highlight === inv.id ? { background: '#FEF9C3', outline: '2px solid #EAB308' } : {}) }}>
                <td>
                  {isSelectable && (
                    <input type="checkbox" checked={isSelected} onChange={() => toggleInvoice(inv)}
                      style={{ cursor: 'pointer' }} />
                  )}
                </td>
                <td style={{ whiteSpace: 'nowrap' }}>{inv.issue_date || '—'}</td>
                <td style={{ fontFamily: 'monospace', fontWeight: 600 }}>
                  {inv.lost_invoice ? (
                    // TASK-005.24 : facture de l'ancien logiciel dont le document n'a pas ete conserve
                    <span title="Facture de notre ancien logiciel dont le document n'a pas pu être conservé ; le paiement reçu est confirmé par notre relevé bancaire.">
                      {inv.invoice_number ? `#${inv.invoice_number} ` : ''}<span style={{ fontFamily: 'inherit', fontWeight: 500, fontSize: 12, color: 'var(--c-muted)' }}>Facture perdue (ancien logiciel)</span>
                    </span>
                  ) : inv.invoice_number}
                </td>
                <td>
                  <span style={{ color: STATUS_COLOR[inv.status] || 'var(--c-muted)', fontWeight: 600, fontSize: 12 }}>
                    {STATUS_FR[inv.status] || inv.status}
                  </span>
                  {inv.lost_invoice && inv.paid_date && <span style={{ color: 'var(--c-muted)', fontSize: 11, marginLeft: 6 }}>le {inv.paid_date}</span>}
                  {inv.pending_paid > 0 && (
                    <span style={{ color: '#2563EB', fontSize: 11, marginLeft: 6 }}>
                      ({fmt(inv.pending_paid)} en attente)
                    </span>
                  )}
                </td>
                <td style={{ fontFamily: 'monospace', textAlign: 'right' }}>{fmt(inv.total_ttc)}</td>
                <td style={{ fontFamily: 'monospace', textAlign: 'right',
                  color: inv.balance > 0.01 ? '#DC2626' : '#059669', fontWeight: 600 }}>
                  {fmt(inv.balance)}
                </td>
                <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{fmtDate(inv.due_date)}</td>
                <td>
                  {!inv.lost_invoice && <button
                    onClick={() => downloadPdf(inv.id, inv.invoice_number)}
                    style={{ background: 'none', border: '1px solid var(--c-border)', borderRadius: 4,
                      padding: '2px 8px', fontSize: 12, cursor: 'pointer', color: 'var(--c-muted)' }}
                    title="Télécharger PDF"
                  >PDF</button>}
                </td>
              </tr>
            )
          })}
          {invoices.length === 0 && (
            <tr><td colSpan={7} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucune facture.</td></tr>
          )}
        </tbody>
      </table>

      {/* Panneau de paiement */}
      {invoices.some(i => i.balance > 0.01) && (
        <div style={{ marginTop: 20, background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: '16px 20px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <strong style={{ fontSize: 15 }}>Effectuer un paiement</strong>
            <button onClick={selectAll} style={{ fontSize: 12, color: 'var(--brand)', background: 'none', border: 'none', cursor: 'pointer', textDecoration: 'underline' }}>
              Tout sélectionner
            </button>
          </div>

          {selectedCount > 0 && (
            <div style={{ marginBottom: 12, padding: '10px 14px', background: 'var(--c-tint-blue)', borderRadius: 6, fontSize: 14 }}>
              <span><strong>{selectedCount}</strong> facture{selectedCount > 1 ? 's' : ''} sélectionnée{selectedCount > 1 ? 's' : ''}</span>
              <span style={{ float: 'right', fontWeight: 700, color: 'var(--c-on-blue)' }}>{fmt(selectedTotal)}</span>
            </div>
          )}

          {methods.length > 0 && (
            <div style={{ marginBottom: 12 }}>
              <label style={{ fontSize: 13, color: 'var(--c-muted)', display: 'block', marginBottom: 4 }}>Mode de paiement</label>
              <select value={methodCode} onChange={e => setMethodCode(e.target.value)}
                style={{ padding: '6px 10px', borderRadius: 6, border: '1px solid var(--c-border-strong)', fontSize: 14 }}>
                {methods.map(m => <option key={m.code} value={m.code}>{m.name}</option>)}
              </select>
            </div>
          )}

          {error && <div style={{ color: '#DC2626', fontSize: 13, marginBottom: 10 }}>{error}</div>}

          {result && (
            <div style={{ background: 'var(--c-tint-green)', border: '1px solid #6EE7B7', borderRadius: 6, padding: '12px 16px', marginBottom: 12 }}>
              <strong style={{ color: 'var(--c-on-green)', display: 'block', marginBottom: 6 }}>
                Demande enregistrée &mdash; Référence : {result.reference}
              </strong>
              <span style={{ fontSize: 13, color: 'var(--c-on-green)' }} dangerouslySetInnerHTML={{ __html: result.instructions }} />
            </div>
          )}

          <button
            onClick={submitPaymentRequest}
            disabled={selectedCount === 0 || submitting}
            style={{ background: selectedCount > 0 ? 'var(--brand)' : 'var(--c-border)',
              color: selectedCount > 0 ? '#fff' : 'var(--c-faint)',
              border: 'none', borderRadius: 6, padding: '9px 20px', fontSize: 14,
              fontWeight: 600, cursor: selectedCount > 0 ? 'pointer' : 'not-allowed' }}
          >
            {submitting ? 'Envoi...' : "J'ai effectué le paiement"}
          </button>
          <p style={{ marginTop: 8, fontSize: 11, color: 'var(--c-faint)' }}>
            Ce bouton enregistre votre déclaration. Vos factures seront marquées payées après confirmation et rapprochement bancaire.
          </p>
        </div>
      )}
    </div>
  )
}

// ── PortalLogin ────────────────────────────────────────────────────────────────

// ── Login ─────────────────────────────────────────────────────────────────────

// TASK-017.2 (Philippe, 2026-12-04) : connexion par code de 6 chiffres reçu par courriel ou texto, aucun mot de passe à
// retenir ; « Se connecter avec un mot de passe » reste offert pour les accès qui en ont un.
function PortalLogin({ onLogin }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [step, setStep] = useState('email')          // email | code | password
  const [info, setInfo] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function askCode(channel) {
    if (!email.trim()) { setError('Entrez votre courriel ou votre cellulaire'); return }
    setError(''); setInfo(''); setLoading(true)
    try {
      const r = await api.post('/v1/portal/login/code', { email: email.trim(), channel })
      setInfo(r.data.message); setCode(''); setStep('code')
    } catch (err) {
      setError(err.response?.data?.detail || 'Le code n\'a pas pu être envoyé')
    } finally { setLoading(false) }
  }

  async function verify(e) {
    e.preventDefault()
    setError(''); setLoading(true)
    try {
      const r = await api.post('/v1/portal/login/verify', { email: email.trim(), code })
      onLogin(r.data)
    } catch (err) {
      setError(err.response?.data?.detail || 'Code invalide')
    } finally { setLoading(false) }
  }

  async function submitPassword(e) {
    e.preventDefault()
    setError(''); setLoading(true)
    try {
      const r = await api.post('/v1/portal/login', { email, password })
      onLogin(r.data)
    } catch (err) {
      setError(err.response?.data?.detail || 'Identifiants invalides')
    } finally { setLoading(false) }
  }

  const link = { background: 'none', border: 'none', color: 'var(--brand, #1d4ed8)', cursor: 'pointer', fontSize: 13, padding: 0, marginTop: 14 }
  return (
    <div className="portal-login-wrap">
      <div className="portal-login-card">
        <div className="portal-logo">Simple IP</div>
        <h2 className="portal-login-title">Portail client</h2>
        {error && <div className="portal-error">{error}</div>}
        {step === 'email' && (
          <form onSubmit={e => { e.preventDefault(); askCode('email') }}>
            <div className="form-group"><label>Courriel ou cellulaire</label><input type="text" inputMode="email" autoComplete="username" value={email} onChange={e => setEmail(e.target.value)} autoFocus required /></div>
            <button type="submit" className="portal-login-btn" disabled={loading}>{loading ? '…' : email.includes('@') || !email ? '📧 Envoyez-moi un code par courriel' : '📱 Envoyez-moi un code par texto'}</button>
            {email.includes('@') && <button type="button" className="portal-login-btn" disabled={loading} onClick={() => askCode('sms')}
              style={{ marginTop: 8, background: 'transparent', color: 'var(--brand, #1d4ed8)', border: '1px solid currentColor' }}>📱 Envoyez-moi plutôt un code par texto</button>}
            <button type="button" style={link} onClick={() => { setError(''); setStep('password') }}>Se connecter avec un mot de passe</button>
          </form>
        )}
        {step === 'code' && (
          <form onSubmit={verify}>
            {info && <div style={{ fontSize: 14, marginBottom: 12, color: 'var(--c-muted, #475569)' }}>{info}</div>}
            <div className="form-group"><label>Code à 6 chiffres</label>
              <input inputMode="numeric" autoComplete="one-time-code" maxLength={7} value={code} onChange={e => setCode(e.target.value)} autoFocus required
                style={{ fontSize: 22, letterSpacing: 6, textAlign: 'center' }} /></div>
            <button type="submit" className="portal-login-btn" disabled={loading || code.replace(/\D/g, '').length !== 6}>{loading ? '…' : 'Se connecter'}</button>
            <button type="button" style={link} onClick={() => { setError(''); setInfo(''); setStep('email') }}>← Demander un autre code</button>
          </form>
        )}
        {step === 'password' && (
          <form onSubmit={submitPassword}>
            <div className="form-group"><label>Courriel</label><input type="email" value={email} onChange={e => setEmail(e.target.value)} autoFocus required /></div>
            <div className="form-group"><label>Mot de passe</label><input type="password" value={password} onChange={e => setPassword(e.target.value)} required /></div>
            <button type="submit" className="portal-login-btn" disabled={loading}>{loading ? 'Connexion...' : 'Se connecter'}</button>
            <button type="button" style={link} onClick={() => { setError(''); setStep('email') }}>← Recevoir un code à la place</button>
          </form>
        )}
      </div>
    </div>
  )
}

// ── Dashboard ────────────────────────────────────────────────────────────────

const portalApi = {
  async get(path) {
    const token = localStorage.getItem('portal_token')
    return api.get(path, { headers: { Authorization: `Bearer ${token}` } })
  },
  async post(path, data) {
    const token = localStorage.getItem('portal_token')
    return api.post(path, data, { headers: { Authorization: `Bearer ${token}` } })
  },
  async patch(path, data) {
    const token = localStorage.getItem('portal_token')
    return api.patch(path, data, { headers: { Authorization: `Bearer ${token}` } })
  },
  async put(path, data) {
    const token = localStorage.getItem('portal_token')
    return api.put(path, data, { headers: { Authorization: `Bearer ${token}` } })
  },
  async delete(path) {
    const token = localStorage.getItem('portal_token')
    return api.delete(path, { headers: { Authorization: `Bearer ${token}` } })
  },
  async postForm(path, formData) {
    const token = localStorage.getItem('portal_token')
    return api.post(path, formData, { headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'multipart/form-data' } })
  },
}

// TASK-017.3 : journal de ce que le client regarde (jamais bloquant)
function track(what, object_id, label) {
  portalApi.post('/v1/portal/track', { what, object_id: object_id || null, label: label || null }).catch(() => {})
}

const TABS_MAP = {
  can_view_invoices: { label: 'Factures', key: 'invoices' },
  can_view_tickets: { label: 'Tickets', key: 'tickets' },
  can_view_equipment: { label: 'Équipements', key: 'equipment' },
  can_view_own_extension: { label: 'Mon poste', key: 'extension' },
}

// L'onglet "Gestion téléphonique" ne dépend PAS d'une seule case -- chaque
// capacité (postes/IVR/groupes/prompts/CDR) est une permission totalement
// indépendante (voir ContactDetail.jsx, groupe "TÉLÉPHONIE — GESTIONNAIRE").
// L'onglet apparaît si AU MOINS UNE est cochée ; à l'intérieur, chaque
// sous-onglet ne s'affiche que si SA permission précise est cochée -- jamais
// besoin de can_manage_telephony pour voir seulement le CDR, par exemple.
const TELEPHONY_MANAGER_PERMS = ['can_manage_telephony', 'can_manage_ivr', 'can_manage_groups', 'can_manage_audio_prompts', 'can_view_company_cdr']

// TASK-S056 : mêmes 4 champs granulaires que ContactDetail.jsx (admin), même
// comportement tri-état (coché/décoché/indéterminé = hérite du défaut compagnie)
// -- ne pas réintroduire le menu Local/National/International retiré (TASK-S052),
// lui n'était jamais réellement appliqué au routage des appels.
const CALL_PLAN_ITEMS = [
  { key: 'allow_canada', label: 'Canada' },
  { key: 'allow_us', label: 'États-Unis' },
  { key: 'allow_international', label: 'International' },
  { key: 'allow_premium', label: 'Numéros payants (900)' },
]

const FORWARD_DEST_TYPES = [
  { value: 'extension', label: 'Poste' },
  { value: 'voicemail', label: 'Messagerie' },
  { value: 'ring_group', label: 'Groupe d\'appel' },
]

// Section repliable (TASK-S053) : "un scroll down avec l'arbre d'option, si je
// choisis le maître il me sort toutes les options de cette branche" — même
// principe de divulgation progressive que PermissionBranch (Admin.jsx), mais ici
// pour de vrais champs de configuration plutôt que des cases de permission.
function OptionSection({ title, defaultOpen, children }) {
  const [open, setOpen] = useState(!!defaultOpen)
  return (
    <div style={{ border: '1px solid var(--c-border)', borderRadius: 8, marginBottom: 10, overflow: 'hidden' }}>
      <button type="button" onClick={() => setOpen(v => !v)}
        style={{ width: '100%', textAlign: 'left', padding: '10px 14px', background: 'var(--c-surface-2)', border: 'none',
                 cursor: 'pointer', fontSize: 14, fontWeight: 600, display: 'flex', justifyContent: 'space-between' }}>
        {title}<span style={{ color: 'var(--c-faint)' }}>{open ? '▾' : '▸'}</span>
      </button>
      {open && <div style={{ padding: '12px 14px' }}>{children}</div>}
    </div>
  )
}

const STATUS_FR = {
  // invoices
  brouillon: 'Brouillon', envoyee: 'Émise', payee: 'Payée', partiellement_payee: 'Partiellement payée', en_retard: 'En retard', annulee: 'Annulée',
  // tickets
  ouvert: 'Ouvert', en_cours: 'En cours', en_attente: 'En attente', resolu: 'Résolu', ferme: 'Fermé',
  // equipment
  actif: 'Actif', inactif: 'Inactif', hors_service: 'Hors service',
}
const STATUS_COLOR = {
  payee: '#059669', partiellement_payee: '#D97706', en_retard: '#DC2626', envoyee: 'var(--brand)', brouillon: 'var(--c-muted)', annulee: 'var(--c-faint)', pending: '#2563EB',
  ouvert: 'var(--brand)', en_cours: '#D97706', resolu: '#059669', ferme: 'var(--c-faint)', en_attente: '#7C3AED',
  actif: '#059669', inactif: 'var(--c-faint)', hors_service: '#DC2626',
}

// TASK-001.2 : le gestionnaire du client débloque les accès de SA compagnie (collègues bloqués après des mauvais mots de passe)
function AccessLocksTab() {
  const [rows, setRows] = useState(null)
  const [msg, setMsg] = useState('')
  const load = () => portalApi.get('/v1/portal/access-locks').then(r => setRows(r.data)).catch(() => setRows([]))
  useEffect(() => { load() }, [])
  async function unlock(r) {
    setMsg('')
    try { await portalApi.put(`/v1/portal/access-locks/${r.id}/unlock`, {}); setMsg(`Accès de ${r.full_name} débloqué.`); load() }
    catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }
  if (!rows) return <div className="portal-empty">Chargement…</div>
  return (
    <div>
      <p style={{ fontSize: 14, color: '#555' }}>Les accès de votre entreprise bloqués après trop de mauvais mots de passe. Débloquer permet à la personne de réessayer.</p>
      {msg && <div style={{ fontSize: 14, color: '#059669', margin: '8px 0' }}>{msg}</div>}
      {rows.length === 0 ? <div className="portal-empty">Aucun accès bloqué.</div> : rows.map(r => (
        <div key={r.id} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '10px 0', borderBottom: '1px solid #eee' }}>
          <div style={{ flex: 1 }}>
            <div style={{ fontWeight: 600 }}>{r.full_name}</div>
            <div style={{ fontSize: 13, color: '#777' }}>{r.email} · {r.banned ? 'bloqué jusqu\'au déblocage' : `bloqué jusqu'à ${new Date(r.locked_until).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })}`}</div>
          </div>
          <button className="btn-primary" onClick={() => unlock(r)}>Débloquer</button>
        </div>
      ))}
    </div>
  )
}

function PortalDashboard({ session, onLogout, focus, onPerms }) {
  const perms = session.permissions || {}
  const tabs = Object.entries(TABS_MAP).filter(([key]) => perms[key] || (key === 'can_view_tickets' && perms.can_create_tickets)).map(([, v]) => v)   // TASK-017.4 : créer = voir ses tickets
  if (perms.can_view_devis) tabs.splice(1, 0, { label: 'Devis', key: 'devis' })     // TASK-017.2
  if (TELEPHONY_MANAGER_PERMS.some(k => perms[k])) {
    tabs.push({ label: 'Gestion téléphonique', key: 'telephony' })
  }
  if (perms.can_unlock_access) tabs.push({ label: 'Accès bloqués', key: 'access' })   // TASK-001.2
  const [tab, setTab] = useState(() => (focus && tabs.some(t => t.key === focus.tab)) ? focus.tab : (tabs[0]?.key || ''))
  useEffect(() => { if (tab) track(tab) }, [tab])     // TASK-017.3
  // permissions relues (ex. l'onglet Devis, ajouté après la connexion)
  useEffect(() => {
    portalApi.get('/v1/portal/me').then(r => {
      onPerms(r.data.permissions)
      if (focus && focus.tab === 'devis' && r.data.permissions.can_view_devis) setTab('devis')
    }).catch(() => {})
  }, [])   // eslint-disable-line react-hooks/exhaustive-deps
  const [data, setData] = useState({})
  const [loading, setLoading] = useState(false)
  const [showNewTicket, setShowNewTicket] = useState(false)

  useEffect(() => {
    if (!tab || tab === 'telephony' || tab === 'access' || tab === 'devis') return // ces onglets gèrent leurs propres lectures
    setLoading(true)
    portalApi.get(`/v1/portal/${tab}`)
      .then(r => setData(p => ({ ...p, [tab]: r.data })))
      .finally(() => setLoading(false))
  }, [tab])

  const fmt = n => `${parseFloat(n || 0).toFixed(2)} $`
  const fmtDate = s => s ? parseDay(s).toLocaleDateString('fr-CA') : '—'

  return (
    <div className="portal-page">
      <div className="portal-topbar">
        <div className="portal-brand">Simple IP — Portail client</div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <a href="/rdv?retour=portal" className="portal-tab" style={{ textDecoration: 'none' }}>📅 Prendre rendez-vous</a>
          {/* TASK-060 (Philippe 2026-11-16) : telecharger l'application Simple IP (Windows, prototype) */}
          <a href="/downloads/SimpleIP_setup.exe" download className="portal-tab" style={{ textDecoration: 'none' }} title="Application Simple IP pour Windows 10 et 11">💻 Télécharger l'application Simple IP</a>
          <span style={{ color: 'var(--c-faint)', fontSize: 13 }}>{session.full_name}</span>
          <button className="portal-logout" onClick={onLogout}>Déconnexion</button>
        </div>
      </div>

      <div className="portal-body">
        <div className="portal-tabs">
          {tabs.map(t => (
            <button key={t.key} className={`portal-tab${tab === t.key ? ' active' : ''}`} onClick={() => setTab(t.key)}>{t.label}</button>
          ))}
        </div>

        {loading && <div className="loading" style={{ padding: '24px 0' }}>Chargement...</div>}

        {!loading && tab === 'invoices' && (
          <InvoicesTab
            invoices={data.invoices || []}
            onRefresh={() => {
              setLoading(true)
              portalApi.get('/v1/portal/invoices')
                .then(r => setData(p => ({ ...p, invoices: r.data })))
                .finally(() => setLoading(false))
            }}
            fmt={fmt}
            fmtDate={fmtDate}
            highlight={focus?.tab === 'invoices' ? focus.id : null}
          />
        )}

        {tab === 'devis' && <DevisTab fmt={fmt} fmtDate={fmtDate} openId={focus?.tab === 'devis' ? focus.id : null} />}

        {!loading && tab === 'tickets' && (
          <div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
              {perms.can_create_tickets && (
                <button className="btn-primary" style={{ fontSize: 13 }} onClick={() => setShowNewTicket(true)}>+ Nouveau ticket</button>
              )}
            </div>
            <table className="portal-table">
              <thead><tr><th>Titre</th><th>Priorité</th><th>Statut</th><th>Date</th></tr></thead>
              <tbody>
                {(data.tickets || []).map(t => (
                  <tr key={t.id}>
                    <td style={{ fontWeight: 600 }}>{t.title}</td>
                    <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{t.priority}</td>
                    <td><span style={{ color: STATUS_COLOR[t.status] || 'var(--c-muted)', fontWeight: 600, fontSize: 12 }}>{STATUS_FR[t.status] || t.status}</span></td>
                    <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{fmtDate(t.created_at)}</td>
                  </tr>
                ))}
                {(data.tickets || []).length === 0 && <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun ticket.</td></tr>}
              </tbody>
            </table>
          </div>
        )}

        {!loading && tab === 'extension' && data.extension && (
          <ExtensionTab ext={data.extension} perms={perms}
            onSaved={updated => setData(p => ({ ...p, extension: updated }))} />
        )}

        {tab === 'telephony' && <TelephonyManagementTab perms={perms} />}
        {tab === 'access' && <AccessLocksTab />}

        {!loading && tab === 'equipment' && (
          <table className="portal-table">
            <thead><tr><th>Nom</th><th>Catégorie</th><th>Marque/Modèle</th><th>IP</th><th>Statut</th></tr></thead>
            <tbody>
              {(data.equipment || []).map(e => (
                <tr key={e.id}>
                  <td style={{ fontWeight: 600 }}>{e.name}</td>
                  <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{e.category}</td>
                  <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{[e.brand, e.model].filter(Boolean).join(' ')}</td>
                  <td style={{ fontFamily: 'monospace', fontSize: 13 }}>{e.ip_address || '—'}</td>
                  <td><span style={{ color: STATUS_COLOR[e.status] || 'var(--c-muted)', fontWeight: 600, fontSize: 12 }}>{STATUS_FR[e.status] || e.status}</span></td>
                </tr>
              ))}
              {(data.equipment || []).length === 0 && <tr><td colSpan={5} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun équipement.</td></tr>}
            </tbody>
          </table>
        )}
      </div>

      {showNewTicket && (
        <NewTicketModal onClose={() => setShowNewTicket(false)}
          onCreated={t => {
            setData(p => ({ ...p, tickets: [t, ...(p.tickets || [])] }))
            setShowNewTicket(false)
          }} />
      )}
    </div>
  )
}

// TASK-S053 : page "Mon poste" — champs limités à ce qui est réellement câblé
// dans le dialplan SIPV (voir TASKSIPV.md TASK-S018.3/023.6/023.30/S023.31/S052) :
// nom, les 4 renvois, DND, messagerie. Rien de décoratif exposé ici.
function ForwardGroup({ title, ext, prefix, extraFields, form, setForm }) {
  const enabledKey = `${prefix}_enabled`
  const typeKey = `${prefix}_destination_type`
  const destKey = `${prefix}_destination`
  return (
    <div style={{ marginBottom: 14, paddingBottom: 12, borderBottom: '1px solid var(--c-surface-3)' }}>
      <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600, fontSize: 13, cursor: 'pointer' }}>
        <input type="checkbox" checked={!!form[enabledKey]}
          onChange={e => setForm(p => ({ ...p, [enabledKey]: e.target.checked }))} />
        {title}
      </label>
      {form[enabledKey] && (
        <div style={{ display: 'flex', gap: 8, marginTop: 6, marginLeft: 24, alignItems: 'center', flexWrap: 'wrap' }}>
          <select value={form[typeKey] || 'extension'} style={{ fontSize: 13 }}
            onChange={e => setForm(p => ({ ...p, [typeKey]: e.target.value }))}>
            {FORWARD_DEST_TYPES.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
          <input placeholder={form[typeKey] === 'voicemail' ? 'Numéro de poste (vide = le vôtre)' : 'Destination'}
            value={form[destKey] || ''} style={{ fontSize: 13, width: 160 }}
            onChange={e => setForm(p => ({ ...p, [destKey]: e.target.value }))} />
          {extraFields}
        </div>
      )}
    </div>
  )
}

function ExtensionTab({ ext, perms, onSaved }) {
  const [form, setForm] = useState(ext)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [cdr, setCdr] = useState(null)
  const [cdrLoading, setCdrLoading] = useState(false)

  useEffect(() => {
    // TASK-S055 : si le poste n'a pas encore de courriel de messagerie, on
    // pré-remplit avec celui du contact lié (l'utilisateur peut le changer --
    // s'il enregistre tel quel, le courriel devient "lié" à celui du contact).
    setForm({ ...ext, voicemail_email: ext.voicemail_email || ext.contact_email || '' })
  }, [ext])

  useEffect(() => {
    if (!perms.can_view_own_cdr) return
    setCdrLoading(true)
    portalApi.get('/v1/portal/cdr').then(r => setCdr(r.data)).finally(() => setCdrLoading(false))
  }, [perms.can_view_own_cdr])

  async function save(fields) {
    setSaving(true)
    setError('')
    try {
      const r = await portalApi.patch('/v1/portal/extension', fields)
      onSaved(r.data)
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de l\'enregistrement')
    } finally { setSaving(false) }
  }

  const FORWARD_FIELDS = [
    'forward_immediate_enabled', 'forward_immediate_destination_type', 'forward_immediate_destination',
    'forward_busy_enabled', 'forward_busy_destination_type', 'forward_busy_destination',
    'forward_no_answer_enabled', 'forward_no_answer_destination_type', 'forward_no_answer_destination', 'forward_no_answer_delay_seconds',
    'forward_offline_enabled', 'forward_offline_destination_type', 'forward_offline_destination',
  ]

  return (
    <div style={{ maxWidth: 560 }}>
      {error && <div className="portal-error" style={{ marginBottom: 10 }}>{error}</div>}

      <OptionSection title="Mon poste" defaultOpen>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '4px 12px' }}>
          <span>Poste</span><span style={{ fontFamily: 'monospace', fontWeight: 600, color: 'var(--c-text)' }}>{ext.extension}</span>
          <span>Nom</span><span style={{ fontWeight: 600, color: 'var(--c-text)' }}>{ext.name}</span>
        </div>
      </OptionSection>

      {perms.can_edit_extension_name && (
        <OptionSection title="Identification">
          <div className="form-group">
            <label>Nom affiché</label>
            <input value={form.name || ''} onChange={e => setForm(p => ({ ...p, name: e.target.value }))} />
          </div>
          <button className="btn-primary" style={{ fontSize: 13 }} disabled={saving} onClick={() => save({ name: form.name })}>
            {saving ? '...' : 'Enregistrer'}
          </button>
        </OptionSection>
      )}

      {perms.can_edit_call_forward && (
        <OptionSection title="Renvois d'appel">
          <ForwardGroup title="Renvoi immédiat (toujours)" prefix="forward_immediate" form={form} setForm={setForm} />
          <ForwardGroup title="Renvoi si occupé" prefix="forward_busy" form={form} setForm={setForm} />
          <ForwardGroup title="Renvoi sans réponse" prefix="forward_no_answer" form={form} setForm={setForm}
            extraFields={
              <span style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 12 }}>
                après
                <input type="number" style={{ width: 50, fontSize: 13 }} value={form.forward_no_answer_delay_seconds || 20}
                  onChange={e => setForm(p => ({ ...p, forward_no_answer_delay_seconds: parseInt(e.target.value, 10) }))} />
                sec
              </span>
            } />
          <ForwardGroup title="Renvoi si poste hors ligne" prefix="forward_offline" form={form} setForm={setForm} />
          <button className="btn-primary" style={{ fontSize: 13 }} disabled={saving}
            onClick={() => save(Object.fromEntries(FORWARD_FIELDS.map(k => [k, form[k] ?? null])))}>
            {saving ? '...' : 'Enregistrer les renvois'}
          </button>
        </OptionSection>
      )}

      {perms.can_edit_dnd && (
        <OptionSection title="Ne pas déranger">
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
            <input type="checkbox" checked={!!form.dnd_enabled} disabled={saving}
              onChange={e => { setForm(p => ({ ...p, dnd_enabled: e.target.checked })); save({ dnd_enabled: e.target.checked }) }} />
            Ne pas déranger (les appels iront directement à la messagerie si activée, sinon occupé)
          </label>
        </OptionSection>
      )}

      {perms.can_edit_voicemail && (
        <OptionSection title="Messagerie vocale">
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', marginBottom: 10 }}>
            <input type="checkbox" checked={!!form.voicemail_enabled} disabled={saving}
              onChange={e => { setForm(p => ({ ...p, voicemail_enabled: e.target.checked })); save({ voicemail_enabled: e.target.checked }) }} />
            Messagerie vocale activée
          </label>
          <div className="form-group">
            <label>Courriel de notification</label>
            <input type="email" value={form.voicemail_email || ''} onChange={e => setForm(p => ({ ...p, voicemail_email: e.target.value }))}
              onBlur={() => save({ voicemail_email: form.voicemail_email || null })} />
            {ext.contact_email && form.voicemail_email === ext.contact_email && (
              <small style={{ color: 'var(--c-muted)' }}>Lié au courriel de votre fiche contact.</small>
            )}
          </div>
          <VoicemailGreetingGenerator />
        </OptionSection>
      )}

      {perms.can_edit_call_plan && (
        <OptionSection title="Plan d'appel">
          <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 10 }}>
            Une case non cochée mais grisée (indéterminée) signifie que le poste
            suit le défaut de la compagnie — cochez ou décochez pour l'imposer
            spécifiquement à ce poste.
          </div>
          {CALL_PLAN_ITEMS.map(({ key, label }) => (
            <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
              <input type="checkbox" id={`cp_${key}`} disabled={saving}
                checked={!!form[key]}
                ref={el => { if (el) el.indeterminate = form[key] === null || form[key] === undefined }}
                onChange={e => { setForm(p => ({ ...p, [key]: e.target.checked })); save({ [key]: e.target.checked }) }}
                style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }} />
              <label htmlFor={`cp_${key}`} style={{ fontSize: 13, cursor: 'pointer', minWidth: 160 }}>{label}</label>
              {(form[key] === null || form[key] === undefined) && (
                <span style={{ fontSize: 11, color: 'var(--c-faint)' }}>(défaut compagnie)</span>
              )}
            </div>
          ))}
        </OptionSection>
      )}

      {perms.can_view_own_cdr && (
        <OptionSection title="Historique d'appels">
          {cdrLoading && <div style={{ fontSize: 13, color: 'var(--c-muted)' }}>Chargement...</div>}
          {!cdrLoading && (!cdr || cdr.items.length === 0) && (
            <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Aucun appel.</div>
          )}
          {!cdrLoading && cdr && cdr.items.length > 0 && (
            <table className="portal-table">
              <thead><tr><th>Date</th><th>De</th><th>Vers</th><th>Durée</th><th>Direction</th></tr></thead>
              <tbody>
                {cdr.items.map(c => (
                  <tr key={c.id}>
                    <td style={{ fontSize: 13 }}>{c.start_time ? new Date(c.start_time).toLocaleString('fr-CA') : '—'}</td>
                    <td style={{ fontFamily: 'monospace', fontSize: 13 }}>{c.src || '—'}</td>
                    <td style={{ fontFamily: 'monospace', fontSize: 13 }}>{c.dst || '—'}</td>
                    <td style={{ fontSize: 13 }}>{c.billsec != null ? `${c.billsec}s` : '—'}</td>
                    <td style={{ fontSize: 12, color: 'var(--c-muted)' }}>{c.direction || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </OptionSection>
      )}
    </div>
  )
}

// ── Gestion téléphonique (TASK-020) ─────────────────────────────────────────
// Verrou telephonie (backend, core/telephony_lock.py) applique a chaque
// ecriture -- une erreur 423 revient avec un message clair (qui detient le
// verrou, delai estime) affiche tel quel a l'utilisateur.

// "audio" utilise anyPerm (3 capacites independantes -- gerer/ecouter/generer,
// voir TASK-020 -- le sous-onglet apparait des qu'UNE des trois est cochee,
// chaque section a l'interieur reste gated individuellement).
const TELEPHONY_SUBTABS = [
  { key: 'extensions', label: 'Postes', perm: 'can_manage_telephony' },
  { key: 'ivr', label: 'IVR', perm: 'can_manage_ivr' },
  { key: 'groups', label: 'Groupes', perm: 'can_manage_groups' },
  { key: 'audio', label: 'Audio', anyPerm: ['can_manage_audio_prompts', 'can_listen_audio_prompts', 'can_generate_voice_prompts'] },
  { key: 'cdr', label: 'Historique', perm: 'can_view_company_cdr' },
]

function TelephonyManagementTab({ perms }) {
  const available = TELEPHONY_SUBTABS.filter(t => t.anyPerm ? t.anyPerm.some(k => perms[k]) : perms[t.perm])
  const [sub, setSub] = useState(available[0]?.key || '')
  if (available.length === 0) return null
  return (
    <div>
      <div className="portal-tabs" style={{ marginBottom: 16 }}>
        {available.map(t => (
          <button key={t.key} className={`portal-tab${sub === t.key ? ' active' : ''}`} onClick={() => setSub(t.key)}>{t.label}</button>
        ))}
      </div>
      {sub === 'extensions' && <TelephonyExtensionsPanel />}
      {sub === 'ivr' && <TelephonyIvrPanel />}
      {sub === 'groups' && <TelephonyGroupsPanel />}
      {sub === 'audio' && <TelephonyAudioPanel perms={perms} />}
      {sub === 'cdr' && <TelephonyCdrPanel />}
    </div>
  )
}

function LockNotice({ error }) {
  if (!error) return null
  return <div className="portal-error" style={{ marginBottom: 10 }}>{error}</div>
}

function TelephonyExtensionsPanel() {
  const [exts, setExts] = useState([])
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState(null)
  const [error, setError] = useState('')

  function load() {
    setLoading(true)
    portalApi.get('/v1/portal/telephony/extensions').then(r => setExts(r.data)).finally(() => setLoading(false))
  }
  useEffect(load, [])

  async function save() {
    setError('')
    try {
      await portalApi.patch(`/v1/portal/telephony/extensions/${editing.id}`, {
        name: editing.name, voicemail_enabled: editing.voicemail_enabled, voicemail_email: editing.voicemail_email || null,
      })
      setEditing(null)
      load()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de l\'enregistrement')
    }
  }

  if (loading) return <div className="loading">Chargement...</div>
  return (
    <div>
      <LockNotice error={error} />
      <table className="portal-table">
        <thead><tr><th>Poste</th><th>Nom</th><th>Messagerie</th><th></th></tr></thead>
        <tbody>
          {exts.map(e => (
            <tr key={e.id}>
              <td style={{ fontFamily: 'monospace', fontWeight: 600 }}>{e.extension}</td>
              <td>{e.name}</td>
              <td style={{ fontSize: 12, color: e.voicemail_enabled ? '#059669' : 'var(--c-faint)' }}>{e.voicemail_enabled ? 'Activée' : 'Désactivée'}</td>
              <td><button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setEditing(e)}>Modifier</button></td>
            </tr>
          ))}
          {exts.length === 0 && <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun poste.</td></tr>}
        </tbody>
      </table>
      {editing && (
        <div className="modal-overlay">
          <div className="modal-box" onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Poste {editing.extension}</h3>
            <div className="form-group"><label>Nom</label>
              <input value={editing.name || ''} onChange={e => setEditing(p => ({ ...p, name: e.target.value }))} />
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, cursor: 'pointer' }}>
              <input type="checkbox" checked={!!editing.voicemail_enabled}
                onChange={e => setEditing(p => ({ ...p, voicemail_enabled: e.target.checked }))} />
              Messagerie vocale activée
            </label>
            <div className="form-group"><label>Courriel messagerie</label>
              <input type="email" value={editing.voicemail_email || ''} onChange={e => setEditing(p => ({ ...p, voicemail_email: e.target.value }))} />
            </div>
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setEditing(null)}>Annuler</button>
              <button className="btn-primary" onClick={save}>Enregistrer</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function TelephonyIvrPanel() {
  const [ivrs, setIvrs] = useState([])
  const [loading, setLoading] = useState(true)
  const [showNew, setShowNew] = useState(false)
  const [error, setError] = useState('')

  function load() {
    setLoading(true)
    portalApi.get('/v1/portal/telephony/ivr').then(r => setIvrs(r.data)).finally(() => setLoading(false))
  }
  useEffect(load, [])

  async function toggleActive(ivr) {
    setError('')
    try {
      await portalApi.patch(`/v1/portal/telephony/ivr/${ivr.id}`, { is_active: !ivr.is_active })
      load()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec')
    }
  }

  if (loading) return <div className="loading">Chargement...</div>
  return (
    <div>
      <LockNotice error={error} />
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <button className="btn-primary" style={{ fontSize: 13 }} onClick={() => setShowNew(true)}>+ Nouveau IVR</button>
      </div>
      <table className="portal-table">
        <thead><tr><th>Nom</th><th>Options</th><th>Statut</th><th></th></tr></thead>
        <tbody>
          {ivrs.map(i => (
            <tr key={i.id}>
              <td style={{ fontWeight: 600 }}>{i.name}</td>
              <td style={{ fontSize: 13, color: 'var(--c-muted)' }}>{(i.options || []).length} choix</td>
              <td style={{ fontSize: 12, color: i.is_active ? '#059669' : 'var(--c-faint)' }}>{i.is_active ? 'Actif' : 'Inactif'}</td>
              <td><button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => toggleActive(i)}>{i.is_active ? 'Désactiver' : 'Activer'}</button></td>
            </tr>
          ))}
          {ivrs.length === 0 && <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun IVR.</td></tr>}
        </tbody>
      </table>
      {showNew && <NewIvrModal onClose={() => setShowNew(false)} onCreated={() => { setShowNew(false); load() }} setError={setError} />}
    </div>
  )
}

function NewIvrModal({ onClose, onCreated, setError }) {
  const [name, setName] = useState('')
  const [greeting, setGreeting] = useState('')
  const [timeoutSec, setTimeoutSec] = useState(10)
  const [options, setOptions] = useState([{ digit: '', destination_type: 'extension', destination: '' }])
  const [saving, setSaving] = useState(false)

  function updateOpt(i, field, val) {
    setOptions(p => p.map((o, idx) => idx === i ? { ...o, [field]: val } : o))
  }

  async function save() {
    setSaving(true)
    setError('')
    try {
      await portalApi.post('/v1/portal/telephony/ivr', {
        name, greeting_text: greeting || null, timeout_seconds: timeoutSec,
        options: options.filter(o => o.digit && o.destination),
      })
      onCreated()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de la création')
      onClose()
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()} style={{ maxWidth: 480 }}>
        <h3 className="modal-title">Nouveau menu IVR</h3>
        <div className="form-group"><label>Nom *</label><input value={name} onChange={e => setName(e.target.value)} autoFocus /></div>
        <div className="form-group"><label>Message d'accueil (texte)</label><textarea value={greeting} onChange={e => setGreeting(e.target.value)} rows={2} /></div>
        <div className="form-group"><label>Délai avant relance (secondes)</label><input type="number" value={timeoutSec} onChange={e => setTimeoutSec(parseInt(e.target.value, 10) || 10)} style={{ width: 80 }} /></div>
        <div className="form-group">
          <label>Choix du menu</label>
          {options.map((o, i) => (
            <div key={i} style={{ display: 'flex', gap: 6, marginBottom: 6 }}>
              <input placeholder="Touche" value={o.digit} onChange={e => updateOpt(i, 'digit', e.target.value)} style={{ width: 50 }} />
              <select value={o.destination_type} onChange={e => updateOpt(i, 'destination_type', e.target.value)} style={{ fontSize: 13 }}>
                {FORWARD_DEST_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
              <input placeholder="Destination" value={o.destination} onChange={e => updateOpt(i, 'destination', e.target.value)} style={{ flex: 1 }} />
            </div>
          ))}
          <button type="button" className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setOptions(p => [...p, { digit: '', destination_type: 'extension', destination: '' }])}>+ Ajouter un choix</button>
        </div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" disabled={saving || !name.trim()} onClick={save}>{saving ? '...' : 'Créer'}</button>
        </div>
      </div>
    </div>
  )
}

function TelephonyGroupsPanel() {
  const [ring, setRing] = useState([])
  const [paging, setPaging] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [showNewRing, setShowNewRing] = useState(false)
  const [showNewPaging, setShowNewPaging] = useState(false)

  function load() {
    setLoading(true)
    Promise.all([
      portalApi.get('/v1/portal/telephony/ring-groups'),
      portalApi.get('/v1/portal/telephony/paging-groups'),
    ]).then(([r1, r2]) => { setRing(r1.data); setPaging(r2.data) }).finally(() => setLoading(false))
  }
  useEffect(load, [])

  if (loading) return <div className="loading">Chargement...</div>
  return (
    <div>
      <LockNotice error={error} />
      <h4 style={{ fontSize: 14, marginBottom: 8 }}>Groupes d'appel</h4>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setShowNewRing(true)}>+ Nouveau groupe</button>
      </div>
      <table className="portal-table" style={{ marginBottom: 24 }}>
        <thead><tr><th>Nom</th><th>Poste</th><th>Stratégie</th><th>Statut</th></tr></thead>
        <tbody>
          {ring.map(g => (
            <tr key={g.id}>
              <td style={{ fontWeight: 600 }}>{g.name}</td>
              <td style={{ fontFamily: 'monospace' }}>{g.extension}</td>
              <td style={{ fontSize: 13, color: 'var(--c-muted)' }}>{g.ring_strategy}</td>
              <td style={{ fontSize: 12, color: g.is_active ? '#059669' : 'var(--c-faint)' }}>{g.is_active ? 'Actif' : 'Inactif'}</td>
            </tr>
          ))}
          {ring.length === 0 && <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '16px 0' }}>Aucun groupe d'appel.</td></tr>}
        </tbody>
      </table>

      <h4 style={{ fontSize: 14, marginBottom: 8 }}>Interphonie</h4>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setShowNewPaging(true)}>+ Nouveau groupe</button>
      </div>
      <table className="portal-table">
        <thead><tr><th>Nom</th><th>Poste</th><th>Mode</th><th>Statut</th></tr></thead>
        <tbody>
          {paging.map(g => (
            <tr key={g.id}>
              <td style={{ fontWeight: 600 }}>{g.name}</td>
              <td style={{ fontFamily: 'monospace' }}>{g.extension}</td>
              <td style={{ fontSize: 13, color: 'var(--c-muted)' }}>{g.mode}</td>
              <td style={{ fontSize: 12, color: g.is_active ? '#059669' : 'var(--c-faint)' }}>{g.is_active ? 'Actif' : 'Inactif'}</td>
            </tr>
          ))}
          {paging.length === 0 && <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '16px 0' }}>Aucun groupe d'interphonie.</td></tr>}
        </tbody>
      </table>

      {showNewRing && <NewGroupModal type="ring" title="Nouveau groupe d'appel" onClose={() => setShowNewRing(false)}
        onCreated={() => { setShowNewRing(false); load() }} setError={setError} />}
      {showNewPaging && <NewGroupModal type="paging" title="Nouveau groupe d'interphonie" onClose={() => setShowNewPaging(false)}
        onCreated={() => { setShowNewPaging(false); load() }} setError={setError} />}
    </div>
  )
}

function NewGroupModal({ type, title, onClose, onCreated, setError }) {
  const [name, setName] = useState('')
  const [extension, setExtension] = useState('')
  const [saving, setSaving] = useState(false)

  async function save() {
    setSaving(true)
    setError('')
    try {
      const path = type === 'ring' ? '/v1/portal/telephony/ring-groups' : '/v1/portal/telephony/paging-groups'
      await portalApi.post(path, { name, extension })
      onCreated()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de la création')
      onClose()
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">{title}</h3>
        <div className="form-group"><label>Nom *</label><input value={name} onChange={e => setName(e.target.value)} autoFocus /></div>
        <div className="form-group"><label>Numéro de poste *</label><input value={extension} onChange={e => setExtension(e.target.value)} /></div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" disabled={saving || !name.trim() || !extension.trim()} onClick={save}>{saving ? '...' : 'Créer'}</button>
        </div>
      </div>
    </div>
  )
}

function TelephonyAudioPanel({ perms }) {
  const [prompts, setPrompts] = useState([])
  const [moh, setMoh] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [showUploadPrompt, setShowUploadPrompt] = useState(false)
  const [showUploadMoh, setShowUploadMoh] = useState(false)
  const [renaming, setRenaming] = useState(null)
  const portalToken = localStorage.getItem('portal_token')

  function load() {
    setLoading(true)
    Promise.all([
      portalApi.get('/v1/portal/telephony/prompts'),
      portalApi.get('/v1/portal/telephony/moh'),
    ]).then(([r1, r2]) => { setPrompts(r1.data); setMoh(r2.data) }).finally(() => setLoading(false))
  }
  useEffect(load, [])

  async function deletePrompt(id) {
    if (!await askConfirm('Supprimer cette phrase ?')) return
    setError('')
    try {
      await portalApi.delete(`/v1/portal/telephony/prompts/${id}`)
      load()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de la suppression (peut-être encore utilisée par un IVR)')
    }
  }

  async function saveRename() {
    setError('')
    try {
      await portalApi.patch(`/v1/portal/telephony/prompts/${renaming.id}`, { name: renaming.name })
      setRenaming(null)
      load()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec')
    }
  }

  async function deleteMoh(id) {
    if (!await askConfirm('Supprimer ce fichier de musique d\'attente ?')) return
    setError('')
    try {
      await portalApi.delete(`/v1/portal/telephony/moh/${id}`)
      load()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de la suppression')
    }
  }

  if (loading) return <div className="loading">Chargement...</div>
  return (
    <div>
      <LockNotice error={error} />
      <h4 style={{ fontSize: 14, marginBottom: 8 }}>Phrases / annonces</h4>
      {perms.can_manage_audio_prompts && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
          <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setShowUploadPrompt(true)}>+ Téléverser une phrase</button>
        </div>
      )}
      <table className="portal-table" style={{ marginBottom: 24 }}>
        <thead><tr><th>Nom</th><th></th></tr></thead>
        <tbody>
          {prompts.map(p => (
            <tr key={p.id}>
              <td>{p.name}</td>
              <td style={{ display: 'flex', gap: 6, justifyContent: 'flex-end', alignItems: 'center' }}>
                {perms.can_listen_audio_prompts && (
                  <audio controls src={`/api/v1/portal/telephony/prompts/${p.id}/file?token=${encodeURIComponent(portalToken)}`} style={{ height: 28, maxWidth: 180 }} />
                )}
                {perms.can_manage_audio_prompts && (
                  <>
                    <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setRenaming(p)}>Renommer</button>
                    <button className="btn-secondary" style={{ fontSize: 12, color: '#DC2626' }} onClick={() => deletePrompt(p.id)}>Supprimer</button>
                  </>
                )}
              </td>
            </tr>
          ))}
          {prompts.length === 0 && <tr><td colSpan={2} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '16px 0' }}>Aucune phrase.</td></tr>}
        </tbody>
      </table>

      {perms.can_generate_voice_prompts && <VoiceGenerateSection onGenerated={load} setError={setError} portalToken={portalToken} />}

      <h4 style={{ fontSize: 14, marginBottom: 8, marginTop: 24 }}>Musique d'attente</h4>
      {perms.can_manage_audio_prompts && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
          <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setShowUploadMoh(true)}>+ Téléverser un fichier</button>
        </div>
      )}
      <table className="portal-table">
        <thead><tr><th>Nom</th><th>Portée</th><th></th></tr></thead>
        <tbody>
          {moh.map(m => (
            <tr key={m.id}>
              <td>{m.name}</td>
              <td style={{ fontSize: 12, color: 'var(--c-muted)' }}>{m.tenant_id ? 'Votre compagnie' : 'Partagée (Simple IP)'}</td>
              <td style={{ display: 'flex', gap: 6, justifyContent: 'flex-end', alignItems: 'center' }}>
                {perms.can_listen_audio_prompts && (
                  <audio controls src={`/api/v1/portal/telephony/moh/${m.id}/file?token=${encodeURIComponent(portalToken)}`} style={{ height: 28, maxWidth: 180 }} />
                )}
                {perms.can_manage_audio_prompts && m.tenant_id && (
                  <button className="btn-secondary" style={{ fontSize: 12, color: '#DC2626' }} onClick={() => deleteMoh(m.id)}>Supprimer</button>
                )}
              </td>
            </tr>
          ))}
          {moh.length === 0 && <tr><td colSpan={3} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '16px 0' }}>Aucun fichier.</td></tr>}
        </tbody>
      </table>

      {renaming && (
        <div className="modal-overlay">
          <div className="modal-box" onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Renommer la phrase</h3>
            <div className="form-group"><label>Nom</label>
              <input value={renaming.name} onChange={e => setRenaming(p => ({ ...p, name: e.target.value }))} autoFocus />
            </div>
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setRenaming(null)}>Annuler</button>
              <button className="btn-primary" onClick={saveRename}>Enregistrer</button>
            </div>
          </div>
        </div>
      )}

      {showUploadPrompt && (
        <UploadAudioModal title="Téléverser une phrase" path="/v1/portal/telephony/prompts"
          onClose={() => setShowUploadPrompt(false)} onUploaded={() => { setShowUploadPrompt(false); load() }} setError={setError} />
      )}
      {showUploadMoh && (
        <UploadAudioModal title="Téléverser un fichier de musique d'attente" path="/v1/portal/telephony/moh"
          onClose={() => setShowUploadMoh(false)} onUploaded={() => { setShowUploadMoh(false); load() }} setError={setError} />
      )}
    </div>
  )
}

// Generation vocale (IA) -- meme UX que TelephonyTab.jsx cote interne (filtre
// langue/genre, previsualisation <audio> live, puis "Creer la phrase" qui
// genere et envoie directement a SIPV comme nouvelle phrase du tenant).
function VoiceGenerateSection({ onGenerated, setError, portalToken }) {
  const [genForm, setGenForm] = useState({ name: '', text: '', voiceId: '' })
  const [voices, setVoices] = useState([])
  const [langFilter, setLangFilter] = useState('fr')
  const [genderFilter, setGenderFilter] = useState('all')
  const [generating, setGenerating] = useState(false)

  useEffect(() => {
    portalApi.get('/v1/portal/telephony/voicebox/voices').then(r => setVoices(r.data)).catch(() => setVoices([]))
  }, [])

  const languages = [...new Set(voices.map(v => v.language))].sort()
  const filteredVoices = voices.filter(v => v.language === langFilter && (genderFilter === 'all' || v.gender === genderFilter))
  const selectedVoice = voices.find(v => v.voice_id === genForm.voiceId)

  function selectLanguage(lang) { setLangFilter(lang); setGenForm(p => ({ ...p, voiceId: '' })) }
  function selectGender(g) { setGenderFilter(g); setGenForm(p => ({ ...p, voiceId: '' })) }

  async function generate() {
    if (!genForm.name.trim() || !genForm.text.trim() || !genForm.voiceId) return
    setGenerating(true)
    setError('')
    try {
      await portalApi.post('/v1/portal/telephony/prompts/generate', {
        name: genForm.name.trim(), text: genForm.text.trim(), voice_id: genForm.voiceId, language: langFilter,
      })
      setGenForm({ name: '', text: '', voiceId: genForm.voiceId })
      onGenerated()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de la génération')
    } finally { setGenerating(false) }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: 12, marginBottom: 24 }}>
      <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--c-text-2)' }}>Générer par voix (synthèse vocale IA)</div>
      <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap' }}>
        <div className="form-group" style={{ width: 200, marginBottom: 0 }}>
          <label>Nom</label>
          <input value={genForm.name} onChange={e => setGenForm(p => ({ ...p, name: e.target.value }))} placeholder="ex: Accueil général" />
        </div>
        <div className="form-group" style={{ width: 130, marginBottom: 0 }}>
          <label>Langue</label>
          <select value={langFilter} onChange={e => selectLanguage(e.target.value)}>
            {languages.map(l => <option key={l} value={l}>{l}</option>)}
          </select>
        </div>
        <div className="form-group" style={{ marginBottom: 0 }}>
          <label>Genre</label>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2, paddingTop: 6 }}>
            {[['all', 'Tout'], ['female', 'Femme'], ['male', 'Homme']].map(([val, label]) => (
              <label key={val} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, cursor: 'pointer' }}>
                <input type="checkbox" checked={genderFilter === val} onChange={() => selectGender(val)} />
                {label}
              </label>
            ))}
          </div>
        </div>
        <div className="form-group" style={{ width: 200, marginBottom: 0 }}>
          <label>Voix</label>
          <select value={genForm.voiceId} onChange={e => setGenForm(p => ({ ...p, voiceId: e.target.value }))}>
            <option value="">Choisir une voix...</option>
            {filteredVoices.map(v => <option key={v.voice_id} value={v.voice_id}>{v.name}</option>)}
          </select>
          {filteredVoices.length === 0 && voices.length > 0 && (
            <div style={{ fontSize: 11, color: 'var(--c-faint)', marginTop: 4 }}>Aucune voix pour ce filtre.</div>
          )}
        </div>
        {selectedVoice && (
          <audio controls preload="none" style={{ height: 32 }} src={`/api/v1/portal/telephony/voicebox/preview?${new URLSearchParams({
            text: `Bonjour, je suis ${selectedVoice.name}, une des voix de Simple IP.`,
            voice_id: genForm.voiceId, language: langFilter, token: portalToken,
          }).toString()}`} />
        )}
        <button className="btn-primary" style={{ fontSize: 12, padding: '7px 14px' }} disabled={generating || !genForm.name.trim() || !genForm.text.trim() || !genForm.voiceId} onClick={generate}>
          {generating ? 'Génération...' : 'Créer la phrase'}
        </button>
      </div>
      <div className="form-group" style={{ marginBottom: 0 }}>
        <label>Texte à lire</label>
        <textarea rows={3} value={genForm.text} onChange={e => setGenForm(p => ({ ...p, text: e.target.value }))} placeholder="Le texte de la phrase à créer" />
      </div>
    </div>
  )
}

function UploadAudioModal({ title, path, onClose, onUploaded, setError }) {
  const [name, setName] = useState('')
  const [file, setFile] = useState(null)
  const [saving, setSaving] = useState(false)

  async function save() {
    if (!file || !name.trim()) return
    setSaving(true)
    setError('')
    try {
      const fd = new FormData()
      fd.append('name', name)
      fd.append('file', file)
      await portalApi.postForm(path, fd)
      onUploaded()
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec du téléversement')
      onClose()
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">{title}</h3>
        <div className="form-group"><label>Nom *</label><input value={name} onChange={e => setName(e.target.value)} autoFocus /></div>
        <div className="form-group"><label>Fichier audio *</label>
          <input type="file" accept="audio/*" onChange={e => setFile(e.target.files?.[0] || null)} />
        </div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" disabled={saving || !file || !name.trim()} onClick={save}>{saving ? '...' : 'Téléverser'}</button>
        </div>
      </div>
    </div>
  )
}

function TelephonyCdrPanel() {
  const [cdr, setCdr] = useState(null)
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    portalApi.get('/v1/portal/telephony/cdr').then(r => setCdr(r.data)).finally(() => setLoading(false))
  }, [])
  if (loading) return <div className="loading">Chargement...</div>
  const items = cdr?.items || []
  return (
    <table className="portal-table">
      <thead><tr><th>Date</th><th>De</th><th>Vers</th><th>Durée</th><th>Direction</th></tr></thead>
      <tbody>
        {items.map(c => (
          <tr key={c.id}>
            <td style={{ fontSize: 13 }}>{c.start_time ? new Date(c.start_time).toLocaleString('fr-CA') : '—'}</td>
            <td style={{ fontFamily: 'monospace', fontSize: 13 }}>{c.src || '—'}</td>
            <td style={{ fontFamily: 'monospace', fontSize: 13 }}>{c.dst || '—'}</td>
            <td style={{ fontSize: 13 }}>{c.billsec != null ? `${c.billsec}s` : '—'}</td>
            <td style={{ fontSize: 12, color: 'var(--c-muted)' }}>{c.direction || '—'}</td>
          </tr>
        ))}
        {items.length === 0 && <tr><td colSpan={5} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun appel.</td></tr>}
      </tbody>
    </table>
  )
}

// Message d'accueil de boîte vocale par texte + IA (TASK-020, Mon poste) --
// reutilise can_edit_voicemail, pas une case separee (demande explicite,
// actif de base des que la gestion de messagerie l'est).
function VoicemailGreetingGenerator() {
  const [voices, setVoices] = useState([])
  const [langFilter, setLangFilter] = useState('fr')
  const [genderFilter, setGenderFilter] = useState('all')
  const [voiceId, setVoiceId] = useState('')
  const [text, setText] = useState('')
  const [greetingType, setGreetingType] = useState('unavailable')
  const [generating, setGenerating] = useState(false)
  const [msg, setMsg] = useState('')
  const [error, setError] = useState('')
  const portalToken = localStorage.getItem('portal_token')

  useEffect(() => {
    portalApi.get('/v1/portal/telephony/voicebox/voices').then(r => setVoices(r.data)).catch(() => setVoices([]))
  }, [])

  const languages = [...new Set(voices.map(v => v.language))].sort()
  const filteredVoices = voices.filter(v => v.language === langFilter && (genderFilter === 'all' || v.gender === genderFilter))
  const selectedVoice = voices.find(v => v.voice_id === voiceId)

  async function generate() {
    if (!text.trim() || !voiceId) return
    setGenerating(true)
    setError('')
    setMsg('')
    try {
      await portalApi.post('/v1/portal/extension/voicemail-greeting/generate', {
        text: text.trim(), voice_id: voiceId, language: langFilter, greeting_type: greetingType,
      })
      setMsg('✓ Message d\'accueil mis à jour')
    } catch (err) {
      setError(err.response?.data?.detail || 'Échec de la génération')
    } finally { setGenerating(false) }
  }

  if (voices.length === 0) return null
  return (
    <div style={{ marginTop: 16, paddingTop: 14, borderTop: '1px solid var(--c-surface-3)' }}>
      <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>Message d'accueil par synthèse vocale (IA)</div>
      {error && <div className="portal-error" style={{ marginBottom: 8 }}>{error}</div>}
      {msg && <div style={{ fontSize: 12, color: '#059669', fontWeight: 600, marginBottom: 8 }}>{msg}</div>}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        <select value={greetingType} onChange={e => setGreetingType(e.target.value)} style={{ fontSize: 13 }}>
          <option value="unavailable">Absence</option>
          <option value="busy">Occupé</option>
          <option value="name">Nom annoncé</option>
        </select>
        <select value={langFilter} onChange={e => { setLangFilter(e.target.value); setVoiceId('') }} style={{ fontSize: 13 }}>
          {languages.map(l => <option key={l} value={l}>{l}</option>)}
        </select>
        <select value={genderFilter} onChange={e => { setGenderFilter(e.target.value); setVoiceId('') }} style={{ fontSize: 13 }}>
          <option value="all">Tout genre</option>
          <option value="female">Femme</option>
          <option value="male">Homme</option>
        </select>
        <select value={voiceId} onChange={e => setVoiceId(e.target.value)} style={{ fontSize: 13 }}>
          <option value="">Choisir une voix...</option>
          {filteredVoices.map(v => <option key={v.voice_id} value={v.voice_id}>{v.name}</option>)}
        </select>
        {selectedVoice && (
          <audio controls preload="none" style={{ height: 30 }} src={`/api/v1/portal/telephony/voicebox/preview?${new URLSearchParams({
            text: `Bonjour, je suis ${selectedVoice.name}.`, voice_id: voiceId, language: langFilter, token: portalToken,
          }).toString()}`} />
        )}
      </div>
      <div className="form-group" style={{ marginBottom: 8 }}>
        <textarea rows={2} value={text} onChange={e => setText(e.target.value)} placeholder="Texte de votre message d'accueil..." />
      </div>
      <button className="btn-primary" style={{ fontSize: 12, padding: '6px 12px' }} disabled={generating || !text.trim() || !voiceId} onClick={generate}>
        {generating ? 'Génération...' : 'Enregistrer ce message'}
      </button>
    </div>
  )
}

function NewTicketModal({ onClose, onCreated }) {
  const [title, setTitle] = useState('')
  const [desc, setDesc] = useState('')
  const [saving, setSaving] = useState(false)
  async function save() {
    if (!title.trim()) return
    setSaving(true)
    try {
      const r = await portalApi.post('/v1/portal/tickets', { title, description: desc || null })
      onCreated(r.data)
    } finally { setSaving(false) }
  }
  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Nouveau ticket</h3>
        <div className="form-group"><label>Titre *</label><input value={title} onChange={e => setTitle(e.target.value)} autoFocus /></div>
        <div className="form-group"><label>Description</label><textarea value={desc} onChange={e => setDesc(e.target.value)} rows={4} /></div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving || !title.trim()}>{saving ? '...' : 'Envoyer'}</button>
        </div>
      </div>
    </div>
  )
}


// TASK-017.2 : devis de la compagnie (contacts dont la spécialisation le permet) -- voir, accepter, refuser
function DevisTab({ fmt, fmtDate, openId }) {
  const [rows, setRows] = useState(null)
  const [open, setOpen] = useState(openId)
  const [doc, setDoc] = useState(null)
  const [reason, setReason] = useState('')
  const [refusing, setRefusing] = useState(false)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const load = () => portalApi.get('/v1/portal/devis').then(r => setRows(r.data)).catch(() => setRows([]))
  useEffect(() => { load() }, [])
  useEffect(() => {
    setDoc(null); setRefusing(false); setReason(''); setMsg('')
    if (open) portalApi.get(`/v1/portal/devis/${open}`).then(r => { setDoc(r.data); track('devis_doc', r.data.id, r.data.number) }).catch(e => setMsg(e.response?.data?.detail || 'Devis introuvable'))
  }, [open])
  async function answer(kind) {
    setBusy(true); setMsg('')
    try {
      if (kind === 'accept') {
        if (!await askConfirm(`Accepter le devis ${doc.number} (${fmt(doc.total)}) ? La facture vous sera envoyée par courriel.`)) return
        const r = await portalApi.post(`/v1/portal/devis/${open}/accept`, {})
        setMsg(`Merci ! Devis accepté. ${r.data.invoice_sent ? `La facture ${r.data.invoice_number} vous a été envoyée par courriel.` : `La facture ${r.data.invoice_number} vous sera envoyée sous peu.`}`)
      } else {
        await portalApi.post(`/v1/portal/devis/${open}/refuse`, { reason: reason.trim() || null })
        setMsg('Votre réponse est enregistrée. Merci !')
      }
      load(); portalApi.get(`/v1/portal/devis/${open}`).then(r => setDoc(r.data))
    } catch (e) { setMsg(e.response?.data?.detail || 'Erreur') } finally { setBusy(false) }
  }
  const STATUS = { envoye: 'À répondre', accepte: 'Accepté', refuse: 'Refusé', expire: 'Expiré' }
  if (!rows) return <div className="portal-empty">Chargement…</div>
  return (
    <div>
      {rows.length === 0 ? <div className="portal-empty">Aucun devis.</div> : (
        <table className="portal-table">
          <thead><tr><th>Devis</th><th>Date</th><th>Valide jusqu'au</th><th>Total</th><th>État</th></tr></thead>
          <tbody>{rows.map(d => (
            <tr key={d.id} onClick={() => setOpen(d.id)} style={{ cursor: 'pointer', ...(open === d.id ? { background: '#FEF9C3' } : {}) }}>
              <td style={{ fontWeight: 600 }}>{d.number}</td><td>{fmtDate(d.issue_date)}</td><td>{fmtDate(d.valid_until)}</td>
              <td>{fmt(d.total)}</td><td style={{ fontWeight: 600, color: d.can_answer ? '#B45309' : 'inherit' }}>{d.can_answer ? 'À répondre' : (STATUS[d.status] || d.status)}</td>
            </tr>))}</tbody>
        </table>
      )}
      {open && (
        <div style={{ marginTop: 18 }}>
          {msg && <div style={{ margin: '8px 0', fontSize: 14, fontWeight: 600 }}>{msg}</div>}
          {doc && (
            <>
              {doc.closed ? <div style={{ fontSize: 14, color: '#475569', marginBottom: 10 }}>{doc.closed}</div> : (
                <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start', flexWrap: 'wrap', marginBottom: 12 }}>
                  <button className="btn-primary" disabled={busy} onClick={() => answer('accept')} style={{ background: '#059669', borderColor: '#059669' }}>✓ Accepter le devis</button>
                  {!refusing ? <button className="btn-secondary" disabled={busy} onClick={() => setRefusing(true)}>✕ Refuser</button> : (
                    <div style={{ flex: 1, minWidth: 260 }}>
                      <textarea rows={2} value={reason} onChange={e => setReason(e.target.value)} placeholder="Pourquoi ? (facultatif)" style={{ width: '100%', boxSizing: 'border-box' }} />
                      <button className="btn-secondary" disabled={busy} onClick={() => answer('refuse')} style={{ color: '#B91C1C', borderColor: '#B91C1C' }}>Confirmer le refus</button>
                    </div>
                  )}
                </div>
              )}
              <DocumentView html={doc.html} />
            </>
          )}
        </div>
      )}
    </div>
  )
}

// TASK-017.2 : « Ce n'est pas vous ? Annuler la demande » (lien du courriel / texto du code)
export function PortalCancel() {
  const token = window.location.pathname.split('/').pop()
  const [state, setState] = useState('ask')       // ask | done | error
  async function cancel() {
    try { await api.post(`/v1/portal/login/cancel/${token}`); setState('done') } catch { setState('error') }
  }
  return (
    <div className="portal-login-wrap">
      <div className="portal-login-card">
        <div className="portal-logo">Simple IP</div>
        {state === 'ask' && <>
          <h2 className="portal-login-title">Code de connexion</h2>
          <p style={{ fontSize: 14 }}>Vous n'avez pas demandé ce code de connexion au portail ? Annulez-le : il ne pourra plus servir et nous serons avertis.</p>
          <button className="portal-login-btn" onClick={cancel}>Annuler la demande</button>
        </>}
        {state === 'done' && <p style={{ fontSize: 14 }}>C'est fait : le code est annulé et nous avons été avertis. Merci. Vous n'avez rien d'autre à faire.</p>}
        {state === 'error' && <p style={{ fontSize: 14 }}>Ce lien ne fonctionne pas. S'il y a un problème, répondez à ce courriel ou appelez-nous.</p>}
      </div>
    </div>
  )
}
