import { useState, useEffect, useRef, Fragment } from 'react'
import { useBack } from '../components/navTrail'
import MailBrowser from '../components/MailBrowser'
import { ContactSms } from '../components/SmsThread'
import { useParams, useNavigate, useSearchParams } from 'react-router-dom'
import api from '../services/api'
import { CallButton } from '../components/Phone'
import { useLiveRefresh } from '../services/live'
import { createChecked } from '../utils/duplicates'
import NewTicketModal from '../components/NewTicketModal'
import NewInvoiceModal from '../components/NewInvoiceModal'
import NewTaskModal from '../components/NewTaskModal'
import { AssistModal } from '../components/AssistTab'
import JournalFeed from '../components/JournalFeed'
import Autocomplete from '../components/Autocomplete'
import QuickNewContact from '../components/QuickNewContact'
import RebootButton from '../components/RebootButton'
import PushConfigButton from '../components/PushConfigButton'
import FactoryResetButton from '../components/FactoryResetButton'
import PhoneProvisioningTab from '../components/PhoneProvisioningTab'
import QuickNewCompany from '../components/QuickNewCompany'
import PhoneOptionsEditor from '../components/PhoneOptionsEditor'
import CdrReportsSection from '../components/CdrReportsSection'
import { contrastText } from '../utils/color'
import StatusSelector from '../components/StatusSelector'
import SpecialtySelector from '../components/SpecialtySelector'
import './CompanyDetail.css'
import { todayIso, parseDay } from '../utils/date'
import { askConfirm, showAlert } from '../components/Dialog'
import FormerInfoSection from '../components/FormerInfoSection'
import ConversationsSection from '../components/ConversationsSection'
import VoiceSection from '../components/VoiceSection'
import MergeModal from '../components/MergeModal'

// ── Inline field (same pattern as CompanyDetail) ──────────────────────────────
function InlineField({ label, value, onSave, type = 'text', multiline, call }) {
  const [active, setActive] = useState(false)
  const [val, setVal] = useState(value || '')
  const [saving, setSaving] = useState(false)
  const inputRef = useRef(null)

  useEffect(() => { setVal(value || '') }, [value])
  useEffect(() => { if (active && inputRef.current) inputRef.current.focus() }, [active])

  async function confirm() {
    setSaving(true)
    // TASK-003.10 : refusé (ex. courriel invalide, fenêtre déjà affichée) -> la saisie reste ouverte pour la corriger
    try { await onSave(val); setActive(false) } catch { /* reste en modification */ } finally { setSaving(false) }
  }

  return (
    <div className="ifield">
      <div className="ifield-label">{label}</div>
      {active ? (
        <div className="ifield-edit">
          {multiline
            ? <textarea ref={inputRef} value={val} rows={3} onChange={e => setVal(e.target.value)} onKeyDown={e => e.key === 'Escape' && setActive(false)} />
            : <input ref={inputRef} type={type} value={val} onChange={e => setVal(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') confirm(); if (e.key === 'Escape') setActive(false) }} />
          }
          <button className="ifield-ok" onClick={confirm} disabled={saving}>✓</button>
          <button className="ifield-x" onClick={() => { setVal(value || ''); setActive(false) }}>✕</button>
        </div>
      ) : (
        <div className="ifield-view" onClick={() => setActive(true)}>
          {val ? <span className="ifield-value">{val}</span> : <span className="ifield-empty">Non indiqué</span>}
          {call && value && <CallButton number={value} />}
          <span className="ifield-pencil">✎</span>
        </div>
      )}
    </div>
  )
}

// TASK-003.5 : fonctions du contact dans une compagnie (ex. comptes payables), modifiables depuis la fiche contact
function ContactFunctionsEditor({ companyId, contactId, current, onSaved }) {
  const [editing, setEditing] = useState(false)
  const [all, setAll] = useState([])
  const [picked, setPicked] = useState([])
  const [saving, setSaving] = useState(false)

  async function open() {
    const r = await api.get('/v1/ref/functions')
    setAll(r.data)
    setPicked(r.data.filter(fn => current.includes(fn.name)).map(fn => fn.id))
    setEditing(true)
  }

  async function save() {
    setSaving(true)
    try {
      await api.patch(`/v1/companies/${companyId}/contacts/${contactId}`, { function_ids: picked })
      setEditing(false)
      await onSaved()
    } catch (e) {
      showAlert(e.response?.data?.detail || 'Enregistrement impossible')
    } finally { setSaving(false) }
  }

  if (!editing) return (
    <span className="ifield-view" style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }} onClick={open} title="Modifier les fonctions">
      {current.length > 0 ? <span className="comm-label">{current.join(', ')}</span> : <span className="ifield-empty" style={{ fontSize: 12 }}>Aucune fonction</span>}
      <span className="ifield-pencil" style={{ fontSize: 11 }}>✎</span>
    </span>
  )
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 12px' }}>
      {all.map(fn => (
        <label key={fn.id} style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
          <input type="checkbox" checked={picked.includes(fn.id)}
            onChange={e => setPicked(p => e.target.checked ? [...p, fn.id] : p.filter(x => x !== fn.id))} />
          {fn.name}
        </label>
      ))}
      <button className="ifield-ok" onClick={save} disabled={saving}>✓</button>
      <button className="ifield-x" onClick={() => setEditing(false)}>✕</button>
    </div>
  )
}

// TASK-003.9 : compagnie(s) du contact, chacune avec « Changer » (le lien passe à l'autre compagnie ; tickets,
// factures et courriels restent à l'ancienne)
function ContactCompaniesField({ contact, onChanged }) {
  const navigate = useNavigate()
  const [editing, setEditing] = useState(null)      // company_id du lien en cours de changement, 'new' = ajout (« + »)
  const [companies, setCompanies] = useState(null)
  const [choice, setChoice] = useState(null)
  const [saving, setSaving] = useState(false)
  const links = contact.companies || []

  function start(companyId) {
    setEditing(companyId); setChoice(null)
    if (!companies) api.get('/v1/companies').then(r => setCompanies(r.data))
  }
  async function confirm(from) {
    if (!choice) return
    setSaving(true)
    try {
      if (from) {
        const r = await api.put(`/v1/contacts/${contact.id}/change-company`, { from_company_id: from.company_id, to_company_id: choice.id })
        setEditing(null); onChanged(r.data)
      } else {                                         // « + » : une compagnie de plus, les autres restent
        await api.post(`/v1/companies/${choice.id}/contacts`, { contact_id: contact.id })
        const r = await api.get(`/v1/contacts/${contact.id}`)
        setEditing(null); onChanged(r.data)
      }
    } catch (e) {
      showAlert(e.response?.data?.detail || (from ? 'Le changement de compagnie a échoué.' : "L'ajout de la compagnie a échoué."))
    } finally { setSaving(false) }
  }

  const picker = (key, from) => (
    <div key={key} style={{ display: 'flex', alignItems: 'flex-end', gap: 6 }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <Autocomplete items={(companies || []).filter(x => !links.some(l => l.company_id === x.id)).map(x => ({ id: x.id, label: x.name }))}
          value={choice} onSelect={setChoice} placeholder={companies ? (from ? 'Nouvelle compagnie…' : 'Compagnie à ajouter…') : 'Chargement…'} autoFocus openOnFocus />
      </div>
      <button className="ifield-ok" onClick={() => confirm(from)} disabled={!choice || saving} title="Confirmer">✓</button>
      <button className="ifield-x" onClick={() => setEditing(null)} title="Annuler">✕</button>
    </div>
  )

  return (
    <div className="ifield">
      <div className="ifield-label" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {links.length > 1 ? 'Compagnies' : 'Compagnie'}
        {editing !== 'new' && <button onClick={() => start('new')} title="Ajouter une autre compagnie à ce contact"
          style={{ border: '1px solid var(--c-border-strong)', background: 'none', color: 'var(--brand)', borderRadius: 10,
            width: 18, height: 18, lineHeight: '14px', padding: 0, fontSize: 13, cursor: 'pointer' }}>+</button>}
      </div>
      {!links.length && editing !== 'new' && <div className="ifield-value" style={{ color: 'var(--c-muted)', fontSize: 14 }}>Aucune</div>}
      {links.map(co => editing === co.company_id ? picker(co.company_id, co) : (
        <div key={co.company_id} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <a style={{ cursor: 'pointer', fontSize: 15 }} onClick={() => navigate(`/companies/${co.company_id}?tab=contacts`)}>{co.company_name}</a>
          <button className="btn-secondary" style={{ fontSize: 12, padding: '2px 10px' }} onClick={() => start(co.company_id)}>Changer</button>
        </div>
      ))}
      {editing === 'new' && picker('new', null)}
    </div>
  )
}

// ── New contact form ──────────────────────────────────────────────────────────
function NewContactForm() {
  const navigate = useNavigate()
  const [form, setForm] = useState({ first_name: '', last_name: '', phone: '', mobile: '', extension: '', email: '' })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [companies, setCompanies] = useState([])
  const [company, setCompany] = useState(null) // { id, label }
  const [newCompanyName, setNewCompanyName] = useState(null)
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  useEffect(() => { api.get('/v1/companies').then(r => setCompanies(r.data)) }, [])
  const companyItems = companies.map(co => ({ id: co.id, label: co.name }))

  function afterCompanyCreated(co) {
    setCompanies(prev => [...prev, co])
    setCompany({ id: co.id, label: co.name })
    setNewCompanyName(null)
  }

  async function save() {
    if (!form.first_name.trim()) { setError('Le prénom est requis.'); return }
    if (!company?.id) { setError('La compagnie est requise.'); return }
    setSaving(true)
    try {
      const res = await createChecked('/v1/contacts', form)       // deja dans ERPCRM ? (TASK-003.3)
      if (!res) return
      if (res.go) { navigate(res.go); return }
      await api.post(`/v1/companies/${company.id}/contacts`, { contact_id: res.created.id, is_primary: true })
      navigate(`/contacts/${res.created.id}`)
    } catch { setError('Erreur lors de la création.') } finally { setSaving(false) }
  }

  return (
    <div className="new-form">
      {error && <div className="form-error">{error}</div>}
      <div className="form-grid">
        <div className="form-group">
          <label>Prénom *</label>
          <input value={form.first_name} onChange={e => f('first_name', e.target.value)} />
        </div>
        <div className="form-group">
          <label>Nom</label>
          <input value={form.last_name} onChange={e => f('last_name', e.target.value)} />
        </div>
        <div className="form-group">
          <label>Téléphone</label>
          <input value={form.phone} onChange={e => f('phone', e.target.value)} />
        </div>
        <div className="form-group">
          <label>Cellulaire</label>
          <input value={form.mobile} onChange={e => f('mobile', e.target.value)} />
        </div>
        <div className="form-group">
          <label>Poste</label>
          <input value={form.extension} onChange={e => f('extension', e.target.value)} />
        </div>
        <div className="form-group">
          <label>Courriel</label>
          <input type="email" value={form.email} onChange={e => f('email', e.target.value)} />
        </div>
        <Autocomplete
          label="Compagnie"
          required
          items={companyItems}
          value={company}
          onSelect={setCompany}
          onCreate={name => setNewCompanyName(name)}
          placeholder="Rechercher une compagnie..."
        />
      </div>
      {newCompanyName != null && (
        <QuickNewCompany initialName={newCompanyName} onCreated={afterCompanyCreated} onClose={() => setNewCompanyName(null)} />
      )}
      <div className="new-form-actions">
        <button className="btn-secondary" onClick={() => navigate('/contacts')}>Annuler</button>
        <button className="btn-primary" onClick={save} disabled={saving || !company?.id}>{saving ? 'Création...' : 'Créer le contact'}</button>
      </div>
    </div>
  )
}

// Détail complet d'un appel (TASK-032.2) -- même composant que CompanyDetail.jsx.
function CdrDetailRow({ c, colSpan }) {
  return (
    <tr>
      <td colSpan={colSpan} style={{ padding: '8px 12px', background: 'var(--c-surface-3)', fontSize: 11 }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(160px, 1fr))', gap: 6 }}>
          <div><span style={{ color: 'var(--c-muted)' }}>Réponse : </span>{c.answer_time ? new Date(c.answer_time).toLocaleString('fr-CA') : '—'}</div>
          <div><span style={{ color: 'var(--c-muted)' }}>Fin : </span>{c.end_time ? new Date(c.end_time).toLocaleString('fr-CA') : '—'}</div>
          <div><span style={{ color: 'var(--c-muted)' }}>Durée totale : </span>{c.duration != null ? `${c.duration}s` : '—'}</div>
          <div><span style={{ color: 'var(--c-muted)' }}>Nom afficheur : </span>{c.clid || '—'}</div>
          <div><span style={{ color: 'var(--c-muted)' }}>Coût : </span>{c.cost != null ? `${c.cost} $` : '—'}</div>
          <div><span style={{ color: 'var(--c-muted)' }}>Taux/min : </span>{c.rate_per_minute != null ? `${c.rate_per_minute} $` : '—'}</div>
          <div style={{ gridColumn: '1 / -1' }}><span style={{ color: 'var(--c-muted)' }}>ID appel : </span><code>{c.uniqueid || '—'}</code></div>
        </div>
      </td>
    </tr>
  )
}

// Onglet CDR de la fiche contact (TASK-032.4) -- toujours visible (pas caché
// derrière la présence d'un poste SIP, même logique que CompanyDetail.jsx qui
// affiche l'onglet même sans tenant SIPV actif, juste avec un état vide clair).
function ContactCdrTab({ id, companyId, sipExt, sipExtLoading }) {
  const [cdrItems, setCdrItems] = useState([])
  const [cdrTotal, setCdrTotal] = useState(0)
  const [cdrPage, setCdrPage] = useState(1)
  const [cdrLoading, setCdrLoading] = useState(false)
  const cdrPageSize = 10
  const [expandedCdrId, setExpandedCdrId] = useState(null)

  // Filtres texte/date (TASK-032.5) -- appliqués seulement au clic sur
  // "Appliquer", même mécanique que CdrSection (CompanyDetail.jsx).
  const [pendingSearch, setPendingSearch] = useState('')
  const [pendingDateFrom, setPendingDateFrom] = useState('')
  const [pendingDateTo, setPendingDateTo] = useState('')
  const [search, setSearch] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')

  function applyFilters() {
    setSearch(pendingSearch); setDateFrom(pendingDateFrom); setDateTo(pendingDateTo)
    setCdrPage(1)
  }
  function resetFilters() {
    setPendingSearch(''); setPendingDateFrom(''); setPendingDateTo('')
    setSearch(''); setDateFrom(''); setDateTo('')
    setCdrPage(1)
  }

  // Ne recharge que si le numero de poste change reellement (pas a chaque
  // poll de statut du parent, qui renvoie un nouvel objet sipExt toutes les 5s).
  useEffect(() => {
    if (!sipExt?.extension) { setCdrItems([]); setCdrTotal(0); return }
    setCdrLoading(true)
    api.get(`/v1/contacts/${id}/sip-extension/cdr`, {
      params: {
        page: cdrPage, page_size: cdrPageSize,
        search: search || undefined,
        date_from: dateFrom ? new Date(dateFrom).toISOString() : undefined,
        date_to: dateTo ? new Date(dateTo).toISOString() : undefined,
      },
    })
      .then(r => { setCdrItems(r.data.items); setCdrTotal(r.data.total) })
      .finally(() => setCdrLoading(false))
  }, [id, sipExt?.extension, cdrPage, search, dateFrom, dateTo])

  if (sipExtLoading) return <div style={{ fontSize: 13, color: 'var(--c-muted)' }}>Chargement...</div>
  if (!sipExt) return <div className="empty-tab">Ce contact n'a pas de poste SIP associé -- aucun historique d'appels possible.</div>

  return (
    <div>
      <div style={{ fontWeight: 700, fontSize: 13, color: 'var(--c-text-2)', textTransform: 'uppercase', letterSpacing: '0.5px', marginBottom: 10 }}>
        Historique d'appels — poste {sipExt.extension} ({cdrTotal})
      </div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 14, padding: '10px 12px', background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8 }}>
        <div className="form-group" style={{ margin: 0 }}>
          <label style={{ fontSize: 11 }}>Recherche (numéro)</label>
          <input value={pendingSearch} onChange={e => setPendingSearch(e.target.value)} placeholder="ex: 514" style={{ fontSize: 12, padding: '4px 8px', width: 130 }}
            onKeyDown={e => e.key === 'Enter' && applyFilters()} />
        </div>
        <div className="form-group" style={{ margin: 0 }}>
          <label style={{ fontSize: 11 }}>Du</label>
          <input type="datetime-local" value={pendingDateFrom} onChange={e => setPendingDateFrom(e.target.value)} style={{ fontSize: 12, padding: '4px 8px' }} />
        </div>
        <div className="form-group" style={{ margin: 0 }}>
          <label style={{ fontSize: 11 }}>Au</label>
          <input type="datetime-local" value={pendingDateTo} onChange={e => setPendingDateTo(e.target.value)} style={{ fontSize: 12, padding: '4px 8px' }} />
        </div>
        <button className="btn-primary" style={{ fontSize: 12, padding: '5px 12px', alignSelf: 'flex-end' }} onClick={applyFilters}>Appliquer</button>
        {(search || dateFrom || dateTo) && (
          <button className="btn-secondary" style={{ fontSize: 12, padding: '5px 12px', alignSelf: 'flex-end' }} onClick={resetFilters}>Réinitialiser</button>
        )}
      </div>
      {!cdrLoading && cdrItems.length === 0 && (
        <div className="empty-tab">Aucun appel enregistré.</div>
      )}
      {cdrItems.length > 0 && (
        <>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
            <thead>
              <tr style={{ background: 'var(--c-surface-2)' }}>
                {['Date', 'De', 'Vers', 'Direction', 'Durée', 'Statut'].map(h => (
                  <th key={h} style={{ textAlign: 'left', padding: '8px 12px', borderBottom: '1px solid var(--c-border)', fontSize: 12, fontWeight: 600, color: 'var(--c-muted)' }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {cdrItems.map(c => (
                <Fragment key={c.id}>
                  <tr style={{ borderBottom: '1px solid var(--c-surface-3)', cursor: 'pointer' }} onClick={() => setExpandedCdrId(expandedCdrId === c.id ? null : c.id)}>
                    <td style={{ padding: '8px 12px' }}>{c.start_time ? new Date(c.start_time).toLocaleString('fr-CA') : ''}</td>
                    <td style={{ padding: '8px 12px' }}>{c.src || ''}</td>
                    <td style={{ padding: '8px 12px' }}>{c.dst || ''}</td>
                    <td style={{ padding: '8px 12px' }}>{c.direction === 'inbound' ? 'Entrant' : c.direction === 'outbound' ? 'Sortant' : (c.direction || '')}</td>
                    <td style={{ padding: '8px 12px' }}>{c.billsec != null ? `${Math.floor(c.billsec / 60)}:${String(c.billsec % 60).padStart(2, '0')}` : ''}</td>
                    <td style={{ padding: '8px 12px' }}>{c.disposition || ''}</td>
                  </tr>
                  {expandedCdrId === c.id && <CdrDetailRow c={c} colSpan={6} />}
                </Fragment>
              ))}
            </tbody>
          </table>
          <div style={{ display: 'flex', justifyContent: 'center', gap: 10, marginTop: 10, alignItems: 'center' }}>
            <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} disabled={cdrPage <= 1} onClick={() => setCdrPage(p => p - 1)}>← Précédent</button>
            <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>Page {cdrPage} / {Math.max(1, Math.ceil(cdrTotal / cdrPageSize))}</span>
            <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} disabled={cdrPage >= Math.max(1, Math.ceil(cdrTotal / cdrPageSize))} onClick={() => setCdrPage(p => p + 1)}>Suivant →</button>
          </div>
        </>
      )}
      {companyId && <CdrReportsSection companyId={companyId} fixedExtension={sipExt.extension} />}
    </div>
  )
}

const CONTACT_TABS = ['Général', 'Téléphonie', 'Courriels', 'Textos', 'Provisionnement', 'Conversations', 'Portail client']
const CONTACT_TAB_KEYS = ['general', 'telephonie', 'courriels', 'textos', 'provisionnement', 'conversations', 'portail']   // core/contact_tabs.py
// ordre d'affichage (TASK-017.3 : Portail client après Textos ; index gardés pour ne pas déplacer les autres onglets)
const CONTACT_TAB_DISPLAY = [0, 1, 2, 3, 6, 4, 5]

// ── Main ──────────────────────────────────────────────────────────────────────
export default function ContactDetail({ isNew }) {
  const { id } = useParams()
  const navigate = useNavigate()
  const goBack = useBack('/contacts')
  const [searchParams] = useSearchParams()
  const fromCompanyId = searchParams.get('fromCompanyId')
  const fromCompanyName = searchParams.get('fromCompanyName')
  const fromTab = searchParams.get('fromTab')
  const [contact, setContact] = useState(null)
  const [loading, setLoading] = useState(!isNew)
  const [statuses, setStatuses] = useState([])
  const [showTicket, setShowTicket] = useState(false)
  const [showInvoice, setShowInvoice] = useState(false)
  const [showTask, setShowTask] = useState(false)
  const [showAssist, setShowAssist] = useState(false)   // TASK-060 : assistance a distance
  const [showMerge, setShowMerge] = useState(false)      // fusionner avec une autre fiche (TASK-003.4)
  const [twins, setTwins] = useState([])                  // fiches semblables : le bouton Fusionner n'apparaît que s'il y en a
  useEffect(() => { if (id && !isNew) api.get(`/v1/contacts/${id}/merge-suggestions`).then(r => setTwins(r.data)).catch(() => setTwins([])) }, [id])
  const [showJournal, setShowJournal] = useState(false)
  const [sipExt, setSipExt] = useState(null)
  const [sipExtLoading, setSipExtLoading] = useState(false)
  const [connInfo, setConnInfo] = useState(null)
  const [connInfoLoading, setConnInfoLoading] = useState(false)
  const [phone, setPhone] = useState(null)
  const [phoneModels, setPhoneModels] = useState([])
  const [e911Addresses, setE911Addresses] = useState([])
  const [e911Assignment, setE911Assignment] = useState(null)
  const [e911Form, setE911Form] = useState({ e911_address_id: '', emergency_location: '', floor: '', office: '', alert_email: '' })
  const [companyDids, setCompanyDids] = useState([])
  const [showNewSuccursale, setShowNewSuccursale] = useState(false)
  const emptySuccursaleForm = { label: '', civic_number: '', street_name: '', unit: '', city: '', province: '', postal_code: '', country: 'CA', billing_contact_id: null, billing_contact_label: '', billing_email: '', notes: '' }
  const [newSuccursaleForm, setNewSuccursaleForm] = useState(emptySuccursaleForm)
  const [newSuccursaleSaving, setNewSuccursaleSaving] = useState(false)
  const [newSuccursaleError, setNewSuccursaleError] = useState('')
  const [allContactsForSite, setAllContactsForSite] = useState([])
  const [quickContactName, setQuickContactName] = useState(null)
  const [voicemailBox, setVoicemailBox] = useState(null)
  const [vmForm, setVmForm] = useState({ email: '', email_on_new: true, attach_message: true, skip_instructions: false, password: '' })
  const [uploadingGreeting, setUploadingGreeting] = useState(false)
  // Indice visuel de sauvegarde (meme demande/pattern que PhoneOptionsEditor,
  // 2026-08-04) -- Philippe a clique "Enregistrer" sans retour visuel et a cru
  // que ca ne partait pas au serveur (verifie : ca partait bien, juste aucun
  // indice). Chaque champ sauvegarde maintenant lui-meme des qu'on le quitte
  // (plus de bouton "Enregistrer" groupe, source de confusion), en bleu tant
  // que la sauvegarde est en cours.
  const [vmSavingFields, setVmSavingFields] = useState(new Set())
  const [ringsSaving, setRingsSaving] = useState(false)
  const [showAttribute, setShowAttribute] = useState(false)
  const [attributeForm, setAttributeForm] = useState({ brand: null, model: null, mac_address: '', serial_number: '' })
  const [showButtons, setShowButtons] = useState(false)
  // TASK-033 : popup de confirmation "Synchroniser avec SIPV" -- parite avec
  // le popup "Tenant telephonique SIPV" de CompanyDetail.jsx (meme structure).
  const [confirmSipv, setConfirmSipv] = useState(false)
  const [sipvError, setSipvError] = useState('')
  const [sipvCreating, setSipvCreating] = useState(false)
  const [billingStartDate, setBillingStartDate] = useState(() => todayIso())
  const [billingFrequency, setBillingFrequency] = useState('mensuel')
  const [extensionNumber, setExtensionNumber] = useState('')
  // Demande de Philippe (2026-08-19) : un vrai onglet CDR (pas un bouton
  // enfoui au milieu de la fiche) -- meme pattern detail-tabs/tab-btn que
  // CompanyDetail.jsx.
  const [tab, setTab] = useState(0)
  // TASK-002.17 : onglets selon les pastilles du contact (Administration -> Pastilles) ; tous tant que ce n'est pas lu
  const [shownTabs, setShownTabs] = useState(null)
  const loadTabs = () => !isNew && api.get(`/v1/contacts/${id}/tabs`).then(r => setShownTabs(r.data.tabs)).catch(() => setShownTabs(null))
  useEffect(() => { loadTabs() }, [id, isNew])
  // Pastilles des compagnies du contact, en petit à droite des onglets (lecture seule ; 2026-11-02)
  const [coStatuses, setCoStatuses] = useState([])
  useEffect(() => { if (!isNew) api.get(`/v1/contacts/${id}/company-statuses`).then(r => setCoStatuses(r.data)).catch(() => setCoStatuses([])) }, [id, isNew])
  useEffect(() => { if (shownTabs && !shownTabs.includes(CONTACT_TAB_KEYS[tab])) setTab(0) }, [shownTabs])
  const [showOtherEmail, setShowOtherEmail] = useState(false)   // TASK-003.5

  const companyId = contact?.companies?.find(x => x.is_primary)?.company_id || contact?.companies?.[0]?.company_id

  useEffect(() => {
    api.get('/v1/ref/statuses', { params: { for: 'contacts' } }).then(r => setStatuses(r.data))   // TASK-002.14
    if (!isNew) load()
  }, [id, isNew])
  // TASK-058 : fiche changee sur le serveur (carte d'affaires lue par Zeko, courriel, autre poste) -> relue sans « Chargement… »
  useLiveRefresh(isNew ? [] : ['contacts', 'entities', 'contact_companies', 'contact_company_functions', 'addresses', 'communication_channels', 'entity_statuses'],
    () => { load(true); loadTabs() })

  // Statut en direct (registered/call_state) pousse toutes les 5s -- pas de vrai
  // push serveur (WebSocket) en place, mais un poll cible sur ce seul endpoint
  // (silencieux, sans spinner) au lieu de recharger toute la fiche contact.
  useEffect(() => {
    if (isNew || !contact?.sipv_sync) return
    const timer = setInterval(() => loadSipExtension(true), 5000)
    return () => clearInterval(timer)
  }, [id, isNew, contact?.sipv_sync])


  // Relire la fiche sans l'écran de chargement (spécialisations changées, TASK-002.18)
  async function reloadQuiet() { const r = await api.get(`/v1/contacts/${id}`); setContact(r.data) }

  async function load(silent) {
    if (!silent) setLoading(true)
    const r = await api.get(`/v1/contacts/${id}`)
    setContact(r.data)
    setLoading(false)
    if (r.data.sipv_sync) {
      const primary = r.data.companies?.find(x => x.is_primary) || r.data.companies?.[0]
      loadSipExtension(false, primary?.company_id)
    }
  }

  async function loadSipExtension(silent, companyIdOverride) {
    if (!silent) setSipExtLoading(true)
    try {
      const r = await api.get(`/v1/contacts/${id}/sip-extension`)
      setSipExt(r.data)
      if (r.data && !silent) {
        loadPhone()
        loadE911(r.data.extension, companyIdOverride || companyId)
        loadVoicemail()
      }
    } finally {
      if (!silent) setSipExtLoading(false)
    }
  }

  async function loadE911(extNumber, cIdOverride) {
    const [addrRes, assignRes] = await Promise.all([
      api.get(`/v1/contacts/${id}/sip-extension/911/addresses`),
      api.get(`/v1/contacts/${id}/sip-extension/911`),
    ])
    setE911Addresses(addrRes.data)
    if (assignRes.data) {
      setE911Assignment(assignRes.data)
      setE911Form({
        e911_address_id: assignRes.data.e911_address_id,
        emergency_location: assignRes.data.emergency_location || '',
        floor: assignRes.data.floor || '',
        office: assignRes.data.office || '',
        alert_email: assignRes.data.alert_email || '',
      })
    } else {
      // Aucune assignation propre a ce poste -- auto-assigne la succursale
      // principale de la compagnie par defaut (demande Philippe 2026-08-05,
      // pour ne pas avoir a le faire poste par poste). Reel enregistrement
      // (pas juste un defaut visuel) : le 911 doit avoir une vraie adresse
      // cote SIPV pour chaque poste actif, pas juste une valeur d'affichage.
      const primary = addrRes.data.find(a => a.is_primary)
      if (primary) {
        const r = await api.put(`/v1/contacts/${id}/sip-extension/911`, { e911_address_id: primary.id })
        setE911Assignment(r.data)
        setE911Form(p => ({ ...p, e911_address_id: r.data.e911_address_id }))
      }
    }
    const cid = cIdOverride || companyId
    if (cid) {
      const didsRes = await api.get(`/v1/telephony/company/${cid}/dids`)
      setCompanyDids(didsRes.data)
    }
  }

  // Choisir un DID en Caller ID (externe) suggere la succursale liee a ce DID
  // (site_id, gere dans Compagnie -- Téléphonie) si le poste n'a pas deja sa
  // propre assignation 911 (TASK-S010.5, remplace le lien DID/SIPV separe).
  function onCallerIdExternalChange(number) {
    saveSipExtField('caller_id_external_number', number)
    if (e911Assignment) return
    const did = companyDids.find(d => d.number === number)
    if (did?.site_id) {
      setE911Form(p => ({ ...p, e911_address_id: did.site_id }))
    }
  }

  async function saveE911() {
    if (!e911Form.e911_address_id) return
    const r = await api.put(`/v1/contacts/${id}/sip-extension/911`, e911Form)
    setE911Assignment(r.data)
  }

  async function removeE911() {
    if (!await askConfirm('Retirer la localisation 911 de ce poste ?')) return
    await api.delete(`/v1/contacts/${id}/sip-extension/911`)
    setE911Assignment(null)
    setE911Form({ e911_address_id: '', emergency_location: '', floor: '', office: '', alert_email: '' })
  }

  function openNewSuccursale() {
    setNewSuccursaleForm(emptySuccursaleForm)
    setNewSuccursaleError('')
    setShowNewSuccursale(true)
    if (allContactsForSite.length === 0) api.get('/v1/contacts').then(r => setAllContactsForSite(r.data))
  }

  function afterSiteContactCreated(contact) {
    setAllContactsForSite(prev => [...prev, contact])
    setQuickContactName(null)
    setNewSuccursaleForm(p => ({ ...p, billing_contact_id: contact.id, billing_contact_label: `${contact.first_name} ${contact.last_name}`.trim() }))
  }

  async function createSuccursale() {
    const f = newSuccursaleForm
    const required = { label: 'Nom', civic_number: 'N° civique', street_name: 'Rue', city: 'Ville', province: 'Province', postal_code: 'Code postal' }
    const missing = Object.entries(required).filter(([k]) => !f[k]?.trim()).map(([, label]) => label)
    if (missing.length) { setNewSuccursaleError(`Champs requis manquants : ${missing.join(', ')}`); return }
    setNewSuccursaleError('')
    setNewSuccursaleSaving(true)
    try {
      const r = await api.post(`/v1/companies/${companyId}/sites`, f)
      setE911Addresses(prev => [...prev, r.data])
      setE911Form(p => ({ ...p, e911_address_id: r.data.id }))
      setShowNewSuccursale(false)
    } catch (e) {
      setNewSuccursaleError(e.response?.data?.detail || 'Erreur lors de la création')
    } finally {
      setNewSuccursaleSaving(false)
    }
  }

  async function loadVoicemail() {
    const r = await api.get(`/v1/contacts/${id}/sip-extension/voicemail`)
    setVoicemailBox(r.data)
    if (r.data) {
      setVmForm({
        email: r.data.email || '', email_on_new: r.data.email_on_new,
        attach_message: r.data.attach_message, skip_instructions: r.data.skip_instructions, password: r.data.password,
      })
    }
  }

  async function toggleVoicemail(enabled) {
    await saveSipExtField('voicemail_enabled', enabled)
    if (enabled && !voicemailBox) await saveVoicemail() // cree la boite tout de suite avec les valeurs par defaut du formulaire
  }

  async function saveVoicemail() {
    const r = await api.put(`/v1/contacts/${id}/sip-extension/voicemail`, vmForm)
    setVoicemailBox(r.data)
    setVmForm(p => ({ ...p, password: r.data.password }))
  }

  async function saveVmField(key, value) {
    const next = { ...vmForm, [key]: value }
    setVmForm(next)
    setVmSavingFields(p => new Set(p).add(key))
    const start = Date.now()
    try {
      const r = await api.put(`/v1/contacts/${id}/sip-extension/voicemail`, next)
      setVoicemailBox(r.data)
      setVmForm(p => ({ ...p, password: r.data.password }))
    } finally {
      // Reseau local = souvent <50ms -- l'indice bleu disparaissait avant meme
      // d'etre visible (signale par Philippe, 2026-08-04). Duree minimum garantie.
      const elapsed = Date.now() - start
      if (elapsed < 400) await new Promise(r => setTimeout(r, 400 - elapsed))
      setVmSavingFields(p => { const n = new Set(p); n.delete(key); return n })
    }
  }

  // "Le moindre changement doit faire apparaitre le save" (Philippe, 2026-08-04) :
  // onBlur ne suffit pas -- s'il ne quitte jamais le champ (change puis regarde
  // l'ecran sans cliquer ailleurs), rien ne se declenche. Sauvegarde 600ms apres
  // la derniere frappe (pas a chaque caractere -- eviterait de spammer le
  // serveur), mais sans jamais attendre un blur.
  const vmDebounceRef = useRef({})
  function saveVmFieldDebounced(key, value) {
    setVmForm(p => ({ ...p, [key]: value }))
    setVmSavingFields(p => new Set(p).add(key)) // bleu tout de suite, meme avant l'envoi reel
    clearTimeout(vmDebounceRef.current[key])
    vmDebounceRef.current[key] = setTimeout(() => saveVmField(key, value), 600)
  }

  // "Nombre de sonneries avant messagerie" -- Philippe pensait en sonneries,
  // pas en secondes. Conversion basee sur la cadence REELLE configuree sur ce
  // serveur (vars.xml, us-ring=%(2000,4000,...) = 2s son + 4s silence = 6s par
  // sonnerie), pas un chiffre invente. Champ existant (forward_no_answer_
  // delay_seconds, SIPExtension) -- son UI n'apparaissait qu'avec un renvoi
  // explicite configure, jamais dans la portion Boîte vocale ou il l'attendait.
  const RING_SECONDS = 6
  async function saveRings(rings) {
    setRingsSaving(true)
    const start = Date.now()
    try {
      await saveSipExtField('forward_no_answer_delay_seconds', Math.max(1, rings) * RING_SECONDS)
    } finally {
      const elapsed = Date.now() - start
      if (elapsed < 400) await new Promise(r => setTimeout(r, 400 - elapsed))
      setRingsSaving(false)
    }
  }
  const ringsDebounceRef = useRef(null)
  function saveRingsDebounced(rings) {
    setRingsSaving(true) // bleu tout de suite -- meme principe que saveVmFieldDebounced
    clearTimeout(ringsDebounceRef.current)
    ringsDebounceRef.current = setTimeout(() => saveRings(rings), 600)
  }

  async function uploadGreeting(file) {
    if (!file) return
    setUploadingGreeting(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const r = await api.post(`/v1/contacts/${id}/sip-extension/voicemail/greeting`, formData)
      setVoicemailBox(r.data)
    } finally {
      setUploadingGreeting(false)
    }
  }

  async function downloadGreeting() {
    const r = await api.get(`/v1/contacts/${id}/sip-extension/voicemail/greeting`, { responseType: 'blob' })
    const url = window.URL.createObjectURL(r.data)
    const a = document.createElement('a')
    a.href = url
    a.download = 'accueil.wav'
    a.click()
    window.URL.revokeObjectURL(url)
  }

  async function removeGreeting() {
    if (!await askConfirm("Supprimer le message d'accueil ?")) return
    const r = await api.delete(`/v1/contacts/${id}/sip-extension/voicemail/greeting`)
    setVoicemailBox(r.data)
  }

  async function loadPhone() {
    const r = await api.get(`/v1/contacts/${id}/sip-extension/phone`)
    setPhone(r.data)
  }

  async function loadPhoneModels() {
    if (phoneModels.length) return
    const r = await api.get('/v1/ref/phone-models')
    setPhoneModels(r.data)
  }

  async function attributePhone() {
    if (!attributeForm.model || !attributeForm.mac_address.trim()) return
    const r = await api.post(`/v1/contacts/${id}/sip-extension/phone`, {
      phone_model_id: attributeForm.model.id,
      mac_address: attributeForm.mac_address.trim(),
      serial_number: attributeForm.serial_number.trim() || null,
    })
    setPhone(r.data)
    setShowAttribute(false)
  }

  async function toggleConnInfo() {
    if (connInfo) { setConnInfo(null); return }
    setConnInfoLoading(true)
    try {
      const r = await api.get(`/v1/contacts/${id}/sip-extension/connection-info`)
      setConnInfo(r.data)
    } finally {
      setConnInfoLoading(false)
    }
  }

  async function saveSipExtField(field, value) {
    await api.put(`/v1/contacts/${id}/sip-extension`, { [field]: value })
    setSipExt(prev => ({ ...prev, [field]: value }))
  }

  async function savePhoneField(field, value) {
    await api.put(`/v1/contacts/${id}/sip-extension/phone/${phone.id}`, { [field]: value })
    setPhone(prev => ({ ...prev, [field]: value }))
  }

  async function saveField(field, value) {
    await api.put(`/v1/contacts/${id}`, { [field]: value })
    setContact(prev => ({ ...prev, [field]: value }))
  }

  async function activateSipv() {
    setSipvError('')
    setSipvCreating(true)
    try {
      const r = await api.post(`/v1/contacts/${id}/sip-extension`, {
        billing_start_date: billingStartDate,
        billing_frequency: billingFrequency,
        extension_number: extensionNumber.trim() || null,
      })
      setContact(r.data)
      setConfirmSipv(false)
      loadSipExtension()
    } catch (e) {
      setSipvError(e.response?.data?.detail || 'Erreur de communication avec SIPV')
    } finally {
      setSipvCreating(false)
    }
  }

  async function deleteContact() {
    if (!await askConfirm(`Êtes-vous sûr de vouloir supprimer le contact « ${c.first_name} ${c.last_name} » ? Cette action est irréversible.`)) return
    try {
      await api.delete(`/v1/contacts/${id}`)
      navigate('/contacts')
    } catch (e) {
      showAlert(e.response?.data?.detail || 'Suppression impossible')
    }
  }

  async function savePhone(value) {
    const officeCompany = contact.companies?.find(x => x.is_primary) || contact.companies?.[0]
    if (officeCompany) {
      if (!await askConfirm(`Attention, vous allez changer le téléphone bureau de « ${officeCompany.company_name} ». Êtes-vous sûr ?`)) return
      await api.put(`/v1/contacts/${id}/office-phone`, { value })
      await load()
    } else {
      await saveField('phone', value)
    }
  }

  // "|| (!isNew && !contact)" -- pas juste `loading` : ce composant n'est pas
  // remonte en passant de /contacts/new a /contacts/:id apres creation (React
  // reutilise la meme instance, `loading` reste bloque a sa valeur initiale
  // `!isNew` du tout premier montage) -- sans ce garde-fou, un rendu peut
  // arriver avec `contact` encore null avant que `load()` (async) ait fini,
  // provoquant un crash sur `c.first_name` plus bas.
  if (loading || (!isNew && !contact)) return <div className="detail-loading">Chargement...</div>

  const c = contact

  return (
    <div className="detail-page">
      <div className="detail-header">
        <div className="detail-breadcrumb">
          {(() => {
            // Priorite au fromCompanyId (arrivee depuis l'onglet Contacts d'une
            // compagnie -- garde le fromTab pour revenir au bon endroit), sinon
            // retombe sur la compagnie reellement liee au contact (toujours
            // affichee si elle existe, peu importe comment on est arrive ici --
            // demande explicite de l'utilisateur pour naviguer facilement vers
            // la config de la compagnie).
            const primary = !isNew && c ? (c.companies?.find(x => x.is_primary) || c.companies?.[0]) : null
            const companyId = fromCompanyId || primary?.company_id
            const companyName = fromCompanyName || primary?.company_name
            return companyId ? (
              <>
                <button className="back-btn" onClick={goBack}>← Retour</button>
                <span className="breadcrumb-sep">›</span>
                <button className="back-btn" title="Ouvrir la compagnie (onglet Contacts)" onClick={() => navigate(`/companies/${companyId}?tab=contacts`)}>{companyName || 'Compagnie'}</button>
              </>
            ) : (
              <button className="back-btn" onClick={goBack}>← Retour</button>
            )
          })()}
          <span className="breadcrumb-sep">›</span>
          <span className="breadcrumb-name">
            {isNew ? 'Nouveau contact' : `${c.first_name} ${c.last_name}`.trim()}
          </span>
        </div>
        {!isNew && c && (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn-secondary" onClick={() => setShowTicket(true)}>+ Ticket</button>
            <button className="btn-secondary" onClick={() => setShowInvoice(true)}>+ Facture</button>
            <button className="btn-secondary" onClick={() => setShowTask(true)}>+ Tâche</button>
            <button className="btn-secondary" onClick={() => setShowAssist(true)}>💻 Assistance</button>
            <button className="btn-secondary" onClick={() => setShowJournal(v => !v)}>Journal</button>
          </div>
        )}
      </div>
      {showTicket && c && (() => {
        const primary = c.companies?.find(x => x.is_primary) || c.companies?.[0]
        return (
          <NewTicketModal
            prefillContact={{ id: c.id, label: `${c.first_name} ${c.last_name}`.trim(), companies: c.companies || [] }}
            prefillCompany={primary ? { id: primary.company_id, label: primary.company_name } : null}
            onClose={() => setShowTicket(false)}
            onCreated={t => navigate(`/tickets/${t.id}`)}
          />
        )
      })()}
      {showInvoice && c && (() => {
        const primary = c.companies?.find(x => x.is_primary) || c.companies?.[0]
        return (
          <NewInvoiceModal
            prefillCompany={primary ? { id: primary.company_id, label: primary.company_name } : null}
            onClose={() => setShowInvoice(false)}
          />
        )
      })()}
      {showAssist && c && <AssistModal contactId={c.id} companies={c.companies || []} onClose={() => setShowAssist(false)} />}
      {showTask && c && (() => {
        const primary = c.companies?.find(x => x.is_primary) || c.companies?.[0]
        return (
          <NewTaskModal
            prefillContact={{ id: c.id, label: `${c.first_name} ${c.last_name}`.trim() }}
            prefillCompany={primary ? { id: primary.company_id, label: primary.company_name } : null}
            onClose={() => setShowTask(false)}
            onCreated={() => setShowTask(false)}
          />
        )
      })()}
      {showNewSuccursale && (
        <div className="modal-overlay">
          <div className="modal-box" style={{ width: 640 }} onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Nouvelle succursale</h3>
            {newSuccursaleError && <div className="form-error">{newSuccursaleError}</div>}
            <div className="form-group"><label>Nom *</label><input value={newSuccursaleForm.label} onChange={e => setNewSuccursaleForm(p => ({ ...p, label: e.target.value }))} placeholder="Ex: Siège social, Succursale Laval" autoFocus /></div>
            <div className="ifields-grid">
              <div className="form-group"><label>N° civique *</label><input value={newSuccursaleForm.civic_number} onChange={e => setNewSuccursaleForm(p => ({ ...p, civic_number: e.target.value }))} /></div>
              <div className="form-group"><label>Rue *</label><input value={newSuccursaleForm.street_name} onChange={e => setNewSuccursaleForm(p => ({ ...p, street_name: e.target.value }))} /></div>
              <div className="form-group"><label>Unité / local</label><input value={newSuccursaleForm.unit || ''} onChange={e => setNewSuccursaleForm(p => ({ ...p, unit: e.target.value }))} /></div>
              <div className="form-group"><label>Ville *</label><input value={newSuccursaleForm.city} onChange={e => setNewSuccursaleForm(p => ({ ...p, city: e.target.value }))} /></div>
              <div className="form-group"><label>Province *</label><input value={newSuccursaleForm.province} onChange={e => setNewSuccursaleForm(p => ({ ...p, province: e.target.value.toUpperCase() }))} placeholder="QC" maxLength={2} /></div>
              <div className="form-group"><label>Code postal *</label><input value={newSuccursaleForm.postal_code} onChange={e => setNewSuccursaleForm(p => ({ ...p, postal_code: e.target.value }))} /></div>
              <Autocomplete
                label="Contact facturation"
                items={allContactsForSite.map(c => ({ id: c.id, label: `${c.first_name} ${c.last_name}`.trim() }))}
                value={newSuccursaleForm.billing_contact_id ? { id: newSuccursaleForm.billing_contact_id, label: newSuccursaleForm.billing_contact_label } : null}
                onSelect={item => setNewSuccursaleForm(p => ({
                  ...p, billing_contact_id: item?.id || null, billing_contact_label: item?.label || '',
                  billing_email: item ? (allContactsForSite.find(c => c.id === item.id)?.email || p.billing_email) : p.billing_email,
                }))}
                onCreate={name => setQuickContactName(name)}
                placeholder="Rechercher un contact..."
              />
              <div className="form-group"><label>Courriel facturation</label><input type="email" value={newSuccursaleForm.billing_email || ''} onChange={e => setNewSuccursaleForm(p => ({ ...p, billing_email: e.target.value }))} /></div>
            </div>
            <div className="form-group"><label>Notes</label><textarea rows={3} value={newSuccursaleForm.notes || ''} onChange={e => setNewSuccursaleForm(p => ({ ...p, notes: e.target.value }))} /></div>
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setShowNewSuccursale(false)}>Annuler</button>
              <button className="btn-primary" onClick={createSuccursale} disabled={newSuccursaleSaving}>{newSuccursaleSaving ? '...' : 'Créer'}</button>
            </div>
          </div>
        </div>
      )}
      {quickContactName != null && (
        <QuickNewContact initialName={quickContactName} onCreated={afterSiteContactCreated} onClose={() => setQuickContactName(null)} />
      )}
      {confirmSipv && c && (
        <div className="modal-overlay">
          <div className="modal-box" style={{ width: 460 }} onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Créer un poste SIP pour {c.first_name} {c.last_name} ?</h3>
            <p>
              Ceci va créer un vrai poste téléphonique dans SIPV pour ce contact.
              {!contact.companies?.length && ' ⚠️ Ce contact n\'est lié à aucune compagnie — l\'activation échouera.'}
            </p>
            <div className="form-group">
              <label>Numéro de poste (optionnel — auto-assigné au prochain disponible si vide)</label>
              <input value={extensionNumber} onChange={e => setExtensionNumber(e.target.value)} placeholder="ex: 104" />
            </div>
            <div className="form-group">
              <label>Date de départ de la facturation (ou date de portabilité si numéro porté)</label>
              <input type="date" value={billingStartDate} onChange={e => setBillingStartDate(e.target.value)} />
            </div>
            <div className="form-group">
              <label>Fréquence (utilisée seulement si la compagnie n'a pas encore de facturation récurrente active)</label>
              <select value={billingFrequency} onChange={e => setBillingFrequency(e.target.value)}>
                <option value="mensuel">Mensuelle</option>
                <option value="bimestriel">Bimestrielle (2 mois)</option>
                <option value="trimestriel">Trimestrielle (3 mois)</option>
                <option value="biannuel">Biannuelle (6 mois)</option>
                <option value="annuel">Annuelle</option>
              </select>
            </div>
            <p style={{ fontSize: 12, color: 'var(--c-muted)' }}>
              Si la compagnie n'a pas encore de tenant SIPV actif, il sera activé automatiquement.
              La facturation récurrente ajoute la ligne de ce poste automatiquement (prorata si en cours de cycle).
            </p>
            {sipvError && <div className="adm-form-error">{sipvError}</div>}
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => { setConfirmSipv(false); setSipvError('') }}>Annuler</button>
              <button className="btn-primary" onClick={activateSipv} disabled={sipvCreating}>{sipvCreating ? 'Création...' : 'Activer'}</button>
            </div>
          </div>
        </div>
      )}

      {!isNew && (
        <div className="detail-tabs" style={{ display: 'flex', alignItems: 'center' }}>
          {CONTACT_TAB_DISPLAY.map(i => [CONTACT_TABS[i], i]).map(([t, i]) => (!shownTabs || shownTabs.includes(CONTACT_TAB_KEYS[i])) && (
            <button key={t} className={`tab-btn${tab === i ? ' active' : ''}`} onClick={() => setTab(i)}>{t}</button>
          ))}
          {coStatuses.some(co => co.statuses.length) && (
            <div style={{ marginLeft: 'auto', display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', justifyContent: 'flex-end', paddingLeft: 12 }}>
              {coStatuses.filter(co => co.statuses.length).map(co => (
                <span key={co.company_id} style={{ display: 'inline-flex', gap: 4, alignItems: 'center', cursor: 'pointer' }}
                  title={`Pastilles de la compagnie ${co.company_name} (elles se changent dans sa fiche)`} onClick={() => navigate(`/companies/${co.company_id}`)}>
                  {coStatuses.filter(x => x.statuses.length).length > 1 && <span style={{ fontSize: 11, color: 'var(--c-faint)' }}>{co.company_name}</span>}
                  {co.statuses.map(st => (
                    <span key={st.name} style={{ background: st.color || '#6B7280', color: contrastText(st.color || '#6B7280'), borderRadius: 10, padding: '1px 7px',
                      fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.3, whiteSpace: 'nowrap' }}>{st.name}</span>
                  ))}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="detail-body">
        {isNew ? <NewContactForm /> : tab === 6 ? (
          <PortalTab contact={c} />
        ) : tab === 5 ? (
          <ConversationsSection contactId={id} />
        ) : tab === 4 ? (
          phone ? <PhoneProvisioningTab contactId={id} phone={phone} account={sipExt?.username?.split('-')[0] || null} onPhoneChange={setPhone} />
            : <div className="empty-tab">Aucun téléphone attribué à ce poste (bouton « Bouton » dans l'onglet Général pour en attribuer un).</div>
        ) : tab === 3 ? (
          <ContactSms contactId={id} />
        ) : tab === 2 ? (
          <MailBrowser filter={{ contact_id: id }} height="calc(100vh - 260px)"
            composeDefaults={{ to: c.email ? `${`${c.first_name || ''} ${c.last_name || ''}`.trim()} <${c.email}>`.trim() : '' }} />
        ) : tab === 1 ? (
          <div>
            <div className="ifield-section-title" style={{ marginTop: 20 }}>Voix</div>
            <VoiceSection contactId={c.id} name={`${c.first_name} ${c.last_name}`.trim()} />

            <div className="ifield-section-title" style={{ marginTop: 20 }}>Synchronisation SIPV</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '10px 0' }}>
              <input
                type="checkbox"
                id="sipv_sync"
                checked={c.sipv_sync || false}
                onChange={async e => {
                  const val = e.target.checked
                  if (val) { setConfirmSipv(true); return }
                  if (!await askConfirm('Désactiver le poste SIP de ce contact dans SIPV ? (réversible — le poste n\'est pas supprimé)')) return
                  try {
                    const r = await api.put(`/v1/contacts/${id}/sip-extension/deactivate`)
                    setContact(r.data)
                    setSipExt(null)
                  } catch (e) {
                    showAlert(e.response?.data?.detail || 'Désactivation impossible')
                  }
                }}
                style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
              />
              <label htmlFor="sipv_sync" style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer', userSelect: 'none' }}>
                Synchroniser avec SIPV
              </label>
              {c.sipv_sync && (
                <span style={{ fontSize: 11, background: 'var(--brand-bg)', color: 'var(--brand-hover)', borderRadius: 4, padding: '2px 8px', fontWeight: 600 }}>
                  SIP actif
                </span>
              )}
              {c.sipv_sync && (
                <button
                  className="btn-secondary"
                  style={{ fontSize: 11, padding: '3px 8px' }}
                  onClick={async () => {
                    const next = !showButtons
                    setShowButtons(next)
                    if (next) {
                      if (!phone) { await loadPhoneModels(); setShowAttribute(true) }
                    }
                  }}
                >
                  Bouton
                </button>
              )}
            </div>

            {c.sipv_sync && (
              <div style={{ background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: '12px 16px', marginBottom: 10 }}>
                {sipExtLoading && <div style={{ fontSize: 13, color: 'var(--c-muted)' }}>Chargement du poste SIP...</div>}
                {!sipExtLoading && !sipExt && (
                  <div style={{ fontSize: 13, color: 'var(--c-muted)' }}>
                    Aucun poste SIP lié à ce contact pour l'instant (sera lié automatiquement à la création d'un poste dans SIPV, ou hors ligne si SIPV est injoignable).
                  </div>
                )}
                {!sipExtLoading && sipExt && (
                  <>
                    <div className="ifields-grid">
                      <div className="ifield">
                        <div className="ifield-label">Statut en direct</div>
                        <div className="ifield-value" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <span title={sipExt.registered ? 'En ligne (enregistré)' : 'Hors ligne'} style={{
                            display: 'inline-block', width: 10, height: 10, borderRadius: '50%',
                            background: sipExt.registered ? '#22C55E' : '#EF4444',
                          }} />
                          {sipExt.registered ? 'Enregistré' : 'Hors ligne'}
                          {sipExt.call_state === 'active' && <span title="Appel en cours" style={{ color: '#DC2626' }}>📞</span>}
                          {sipExt.call_state === 'ringing' && <span title="Sonne" style={{ color: '#D97706' }}>🔔</span>}
                          <RebootButton sipExtId={sipExt.id} extension={sipExt.extension} registered={sipExt.registered} />
                          <PushConfigButton sipExtId={sipExt.id} extension={sipExt.extension} registered={sipExt.registered} takenAt={sipExt.config_taken_at} />
                          <FactoryResetButton sipExtId={sipExt.id} extension={sipExt.extension} registered={sipExt.registered} />
                        </div>
                      </div>
                      <div className="ifield"><div className="ifield-label">Poste</div><div className="ifield-value">{sipExt.extension}</div></div>
                      <div className="ifield"><div className="ifield-label">Nom SIP</div><div className="ifield-value">{sipExt.name}</div></div>
                      <div className="ifield"><div className="ifield-label">Username SIP</div><div className="ifield-value" style={{ fontSize: 16, fontWeight: 400 }}>{sipExt.username}</div></div>
                      <div className="ifield"><div className="ifield-label">Actif</div><div className="ifield-value">{sipExt.is_active ? 'Oui' : 'Non'}</div></div>
                      <div className="ifield" style={{ textAlign: 'center' }}>
                        <div className="ifield-label">Connexion serveur SIPV</div>
                        <div className="ifield-value">
                          <button className="btn-secondary" onClick={toggleConnInfo} disabled={connInfoLoading} style={{ fontSize: 11, padding: '3px 8px' }}>
                            {connInfoLoading ? 'Chargement...' : connInfo ? 'Masquer les infos de connexion' : 'Afficher les infos de connexion'}
                          </button>
                        </div>
                      </div>
                    </div>
                    <div style={{ marginTop: 10 }}>
                      {connInfo && (
                        <div className="ifields-grid">
                          <div className="ifield"><div className="ifield-label">Serveur</div><div className="ifield-value"><code style={{ userSelect: 'all' }}>{connInfo.outbound_proxy}</code></div></div>
                          <div className="ifield"><div className="ifield-label">Port</div><div className="ifield-value"><code style={{ userSelect: 'all' }}>{connInfo.port}</code></div></div>
                          <div className="ifield"><div className="ifield-label">Transport</div><div className="ifield-value"><code style={{ userSelect: 'all' }}>{connInfo.transport.toUpperCase()}</code></div></div>
                          <div className="ifield"><div className="ifield-label">User / Auth ID</div><div className="ifield-value"><code style={{ userSelect: 'all' }}>{connInfo.username}</code></div></div>
                          <div className="ifield"><div className="ifield-label">Mot de passe</div><div className="ifield-value"><code style={{ userSelect: 'all' }}>{connInfo.password}</code></div></div>
                          <div className="ifield"><div className="ifield-label">Domaine (si champ séparé requis)</div><div className="ifield-value"><code style={{ userSelect: 'all' }}>{connInfo.sip_server}</code></div></div>
                        </div>
                      )}
                    </div>

                    <div style={{ marginTop: 16, borderTop: '1px solid var(--c-border)', paddingTop: 10 }}>
                      <div style={{ display: 'flex', gap: 20, alignItems: 'flex-start' }}>
                        <div style={{ flex: 1 }}>
                          <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 6 }}>Caller ID — externe</div>
                          <InlineField label="Nom (externe)" value={sipExt.caller_id_external_name} onSave={v => saveSipExtField('caller_id_external_name', v)} />
                          <div className="form-group">
                            <label>Numéro (externe)</label>
                            <select value={sipExt.caller_id_external_number || ''} onChange={e => onCallerIdExternalChange(e.target.value)}>
                              <option value="">— Choisir —</option>
                              {companyDids.map(d => <option key={d.id} value={d.number}>{d.number}{d.label ? ` — ${d.label}` : ''}</option>)}
                            </select>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 }}>
                            <input
                              type="checkbox"
                              id="hide_caller_id"
                              checked={sipExt.hide_caller_id || false}
                              onChange={e => saveSipExtField('hide_caller_id', e.target.checked)}
                              style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                            />
                            <label htmlFor="hide_caller_id" style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer' }}>
                              Masquer le Caller ID (appels externes seulement)
                            </label>
                          </div>
                        </div>
                        <div style={{ flex: 1 }}>
                          <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 6 }}>Caller ID — interne</div>
                          <InlineField label="Nom (interne)" value={sipExt.caller_id_internal_name} onSave={v => saveSipExtField('caller_id_internal_name', v)} />
                          <InlineField label="Numéro (interne)" value={sipExt.caller_id_internal_number} onSave={v => saveSipExtField('caller_id_internal_number', v)} />
                        </div>
                        <div style={{ flex: 1 }}>
                          <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 6 }}>911 — localisation d'urgence</div>
                          <div className="form-group">
                            <label>Adresse 911 *</label>
                            <select value={e911Form.e911_address_id} onChange={e => setE911Form(p => ({ ...p, e911_address_id: e.target.value }))} disabled={e911Addresses.length === 0}>
                              <option value="">— Choisir —</option>
                              {e911Addresses.map(a => <option key={a.id} value={a.id}>{a.label}</option>)}
                            </select>
                          </div>
                          <div style={{ fontSize: 11, color: 'var(--c-faint)', marginBottom: 8 }}>
                            {e911Addresses.length === 0 ? 'Aucune adresse 911 pour ce tenant. ' : ''}Une autre adresse = une compagnie succursale : cochez « Succursale » dans sa fiche.
                          </div>
                          <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                            <button className="btn-primary" style={{ fontSize: 12, padding: '5px 12px' }} onClick={saveE911} disabled={!e911Form.e911_address_id}>
                              {e911Assignment ? 'Enregistrer' : 'Assigner'}
                            </button>
                            {e911Assignment && <button className="btn-secondary" style={{ fontSize: 12, padding: '5px 12px' }} onClick={removeE911}>Retirer</button>}
                          </div>
                        </div>
                      </div>
                    </div>

                    <div style={{ marginTop: 16, borderTop: '1px solid var(--c-border)', paddingTop: 10 }}>
                      <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 6 }}>Renvois</div>
                      {[
                        { key: 'forward_immediate', label: 'Renvoi immédiat', live: true },
                        { key: 'forward_busy', label: 'Renvoi si occupé', live: false },
                        { key: 'forward_no_answer', label: 'Renvoi si non répondu', live: false },
                        { key: 'forward_offline', label: 'Renvoi si hors ligne', live: false },
                      ].map(({ key, label, live }) => (
                        <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                          <input
                            type="checkbox"
                            id={key}
                            checked={sipExt[`${key}_enabled`] || false}
                            onChange={e => saveSipExtField(`${key}_enabled`, e.target.checked)}
                            style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                          />
                          <label htmlFor={key} style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer', minWidth: 160 }}>
                            {label}{!live && sipExt[`${key}_enabled`] ? ' ⚠' : ''}
                          </label>
                          {sipExt[`${key}_enabled`] && (
                            <>
                              <select
                                defaultValue={sipExt[`${key}_destination_type`] || 'extension'}
                                onBlur={e => saveSipExtField(`${key}_destination_type`, e.target.value)}
                                onChange={e => saveSipExtField(`${key}_destination_type`, e.target.value)}
                                style={{ fontSize: 12, padding: '3px 6px' }}
                              >
                                <option value="extension">Poste</option>
                                <option value="voicemail">Boîte vocale</option>
                                <option value="external">Numéro externe</option>
                                <option value="ring_group">Groupe d'appel</option>
                                <option value="queue">File d'attente</option>
                                <option value="ivr">IVR</option>
                                <option value="message">Message enregistré</option>
                              </select>
                              <input
                                type="text"
                                placeholder="Destination (ex: poste ou numéro)"
                                defaultValue={sipExt[`${key}_destination`] || ''}
                                onBlur={e => saveSipExtField(`${key}_destination`, e.target.value)}
                                style={{ fontSize: 12, padding: '3px 6px', width: 140 }}
                              />
                            </>
                          )}
                          {key === 'forward_no_answer' && sipExt.forward_no_answer_enabled && (
                            <input
                              type="number"
                              defaultValue={sipExt.forward_no_answer_delay_seconds ?? 20}
                              onBlur={e => saveSipExtField('forward_no_answer_delay_seconds', parseInt(e.target.value, 10))}
                              style={{ fontSize: 12, padding: '3px 6px', width: 60 }}
                              title="Délai en secondes"
                            />
                          )}
                        </div>
                      ))}
                      <div style={{ fontSize: 11, color: 'var(--c-faint)', marginTop: 4 }}>
                        ⚠ = configuré mais pas encore appliqué par le serveur (renvoi si occupé / non répondu / hors ligne — voir TASKSIPV S023.6). Seul le renvoi immédiat (poste/boîte vocale/groupe d'appel) agit réellement sur les appels pour l'instant.
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10 }}>
                        <input
                          type="checkbox"
                          id="dnd_enabled"
                          checked={sipExt.dnd_enabled || false}
                          onChange={e => saveSipExtField('dnd_enabled', e.target.checked)}
                          style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                        />
                        <label htmlFor="dnd_enabled" style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer' }}>Ne pas déranger (DND)</label>
                      </div>
                    </div>

                    <div style={{ marginTop: 16, borderTop: '1px solid var(--c-border)', paddingTop: 10 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                        <input
                          type="checkbox"
                          id="voicemail_enabled"
                          checked={sipExt.voicemail_enabled || false}
                          onChange={e => toggleVoicemail(e.target.checked)}
                          style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                        />
                        <label htmlFor="voicemail_enabled" style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, cursor: 'pointer' }}>
                          Boîte vocale activée
                        </label>
                      </div>
                      {sipExt.voicemail_enabled && (
                        <>
                          <div style={{ display: 'flex', gap: 20, alignItems: 'flex-start' }}>
                            <div style={{ display: 'flex', gap: 12, alignItems: 'flex-end' }}>
                              <div className="form-group" style={{ width: 64, flex: '0 0 auto' }}>
                                <label>Sonneries</label>
                                <input type="number" min="1" max="20"
                                  value={Math.round((sipExt.forward_no_answer_delay_seconds ?? 20) / RING_SECONDS)}
                                  onChange={e => {
                                    setSipExt(prev => ({ ...prev, forward_no_answer_delay_seconds: (parseInt(e.target.value, 10) || 3) * RING_SECONDS }))
                                    saveRingsDebounced(parseInt(e.target.value, 10) || 3)
                                  }}
                                  style={{ width: '100%', borderColor: ringsSaving ? '#3B82F6' : undefined, background: ringsSaving ? 'var(--c-tint-blue)' : undefined }} />
                              </div>
                              <div className="form-group" style={{ width: 120, flex: '0 0 auto' }}>
                                <label>NIP</label>
                                <input value={vmForm.password} maxLength={20} onChange={e => saveVmFieldDebounced('password', e.target.value)}
                                  style={{ width: '100%', borderColor: vmSavingFields.has('password') ? '#3B82F6' : undefined, background: vmSavingFields.has('password') ? 'var(--c-tint-blue)' : undefined }} />
                              </div>
                              <div className="form-group" style={{ width: '45ch', flex: '0 0 auto' }}>
                                <label>Courriel</label>
                                <input value={vmForm.email} onChange={e => saveVmFieldDebounced('email', e.target.value)}
                                  style={{ width: '100%', borderColor: vmSavingFields.has('email') ? '#3B82F6' : undefined, background: vmSavingFields.has('email') ? 'var(--c-tint-blue)' : undefined }} />
                              </div>
                            </div>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, paddingTop: 18 }}>
                              {[
                                { key: 'email_on_new', label: 'Envoyer un courriel à chaque nouveau message' },
                                { key: 'attach_message', label: 'Joindre le fichier audio au courriel' },
                                { key: 'skip_instructions', label: "Sauter les instructions parlées (aller direct au bip)" },
                              ].map(({ key, label }) => (
                                <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, background: vmSavingFields.has(key) ? 'var(--c-tint-blue)' : undefined, borderRadius: 6, padding: '2px 4px' }}>
                                  <input type="checkbox" id={`vm_${key}`} checked={vmForm[key]}
                                    onChange={e => saveVmField(key, e.target.checked)}
                                    style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }} />
                                  <label htmlFor={`vm_${key}`} style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer' }}>{label}</label>
                                </div>
                              ))}
                            </div>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginLeft: 'auto', paddingTop: 18 }}>
                              <label className="btn-secondary" style={{ fontSize: 11, padding: '3px 8px', cursor: 'pointer', textAlign: 'center' }}>
                                {uploadingGreeting ? 'Envoi...' : voicemailBox?.has_greeting_unavailable ? 'Remplacer' : 'Envoyer un fichier'}
                                <input type="file" accept="audio/*" style={{ display: 'none' }} disabled={uploadingGreeting || !voicemailBox}
                                  onChange={e => uploadGreeting(e.target.files[0])} />
                              </label>
                              {voicemailBox?.has_greeting_unavailable && (
                                <button className="btn-secondary" style={{ fontSize: 11, padding: '3px 8px' }} onClick={downloadGreeting}>Télécharger</button>
                              )}
                            </div>
                          </div>
                          <div style={{ marginTop: 10, fontSize: 12, color: 'var(--c-text-2)' }}>
                            <span style={{ fontWeight: 600 }}>Message d'accueil : </span>
                            {voicemailBox?.has_greeting_unavailable ? (
                              <>
                                <span style={{ color: '#059669' }}>✓ Enregistré</span>
                                <button className="inv-del-btn" onClick={removeGreeting} style={{ marginLeft: 8 }}>✕</button>
                              </>
                            ) : (
                              <span style={{ color: 'var(--c-faint)' }}>Aucun (annonce générique par défaut)</span>
                            )}
                          </div>
                        </>
                      )}
                    </div>

                    <div style={{ marginTop: 16, borderTop: '1px solid var(--c-border)', paddingTop: 10 }}>
                      <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 6 }}>Enregistrement des appels</div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                        <input
                          type="checkbox"
                          id="record_all"
                          checked={['record_internal_incoming', 'record_internal_outgoing', 'record_external_incoming', 'record_external_outgoing'].every(k => sipExt[k])}
                          onChange={async e => {
                            const val = e.target.checked
                            for (const k of ['record_internal_incoming', 'record_internal_outgoing', 'record_external_incoming', 'record_external_outgoing']) {
                              await saveSipExtField(k, val)
                            }
                          }}
                          style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                        />
                        <label htmlFor="record_all" style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer', fontWeight: 600 }}>Tout</label>
                      </div>
                      {[
                        { key: 'record_internal_incoming', label: 'Interne entrant' },
                        { key: 'record_internal_outgoing', label: 'Interne sortant' },
                        { key: 'record_external_incoming', label: 'Externe entrant' },
                        { key: 'record_external_outgoing', label: 'Externe sortant' },
                      ].map(({ key, label }) => (
                        <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4, marginLeft: 20 }}>
                          <input
                            type="checkbox"
                            id={key}
                            checked={sipExt[key] || false}
                            onChange={e => saveSipExtField(key, e.target.checked)}
                            style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                          />
                          <label htmlFor={key} style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer' }}>{label}</label>
                        </div>
                      ))}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 }}>
                        <input
                          type="checkbox"
                          id="record_calls"
                          checked={sipExt.record_calls || false}
                          onChange={e => saveSipExtField('record_calls', e.target.checked)}
                          style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                        />
                        <label htmlFor="record_calls" style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer' }}>
                          Manuel (déclenché par l'agent — pas encore actif, en attente de configuration du bouton sur le téléphone)
                        </label>
                      </div>
                    </div>

                    {phone && (
                      <div style={{ marginTop: 16, borderTop: '1px solid var(--c-border)', paddingTop: 10, fontSize: 13 }}>
                        <span style={{ fontWeight: 600, color: 'var(--c-text-2)' }}>Provisionnement : </span>
                        <a style={{ cursor: 'pointer' }} onClick={() => setTab(4)}>modèle, options, touches et boutons sous l'écran →</a>
                      </div>
                    )}

                    <div style={{ marginTop: 16, borderTop: '1px solid var(--c-border)', paddingTop: 10 }}>
                      <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 6 }}>Plan d'appel</div>
                      {[
                        { key: 'allow_canada', label: 'Canada' },
                        { key: 'allow_us', label: 'États-Unis' },
                        { key: 'allow_international', label: 'International' },
                        { key: 'allow_premium', label: 'Numéros payants (900)' },
                      ].map(({ key, label }) => (
                        <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                          <input
                            type="checkbox"
                            id={key}
                            checked={!!sipExt[key]}
                            ref={el => { if (el) el.indeterminate = sipExt[key] === null || sipExt[key] === undefined }}
                            onChange={e => saveSipExtField(key, e.target.checked)}
                            style={{ width: 16, height: 16, accentColor: 'var(--brand)', cursor: 'pointer' }}
                          />
                          <label htmlFor={key} style={{ fontSize: 13, color: 'var(--c-text-2)', cursor: 'pointer', minWidth: 160 }}>{label}</label>
                          <span style={{ fontSize: 11, color: 'var(--c-faint)' }}>
                            {(sipExt[key] === null || sipExt[key] === undefined) ? '(hérite du défaut compagnie)' : ''}
                          </span>
                        </div>
                      ))}
                      <div className="ifields-grid" style={{ marginTop: 6 }}>
                        <InlineField label="Pays bloqués (indicatifs, séparés par virgule)" value={sipExt.blocked_countries} onSave={v => saveSipExtField('blocked_countries', v)} />
                        <InlineField label="Préfixes bloqués (séparés par virgule)" value={sipExt.blocked_prefixes} onSave={v => saveSipExtField('blocked_prefixes', v)} />
                        <InlineField label="Limite mensuelle ($)" value={sipExt.ld_monthly_limit ?? ''} onSave={v => saveSipExtField('ld_monthly_limit', v === '' ? null : parseFloat(v))} />
                        <InlineField label={`NIP d'autorisation *80<NIP><numéro> — laisser vide pour ne pas changer${sipExt.has_ld_pin ? ' (déjà configuré)' : ''}`} value="" onSave={v => saveSipExtField('ld_pin', v)} />
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}

            {c.sipv_sync && showButtons && (
              <div style={{ background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: '12px 16px', marginBottom: 10 }}>
                {!phone && (
                  <>
                    <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600, marginBottom: 8 }}>Attribuer un appareil</div>
                    <div className="ifields-grid">
                      <Autocomplete
                        label="Marque"
                        items={[...new Set(phoneModels.map(m => m.brand))].map(b => ({ id: b, label: b }))}
                        value={attributeForm.brand ? { id: attributeForm.brand, label: attributeForm.brand } : null}
                        onSelect={item => setAttributeForm(p => ({ ...p, brand: item?.id || null, model: null }))}
                        openOnFocus
                      />
                      <Autocomplete
                        label="Modèle"
                        items={phoneModels.filter(m => !attributeForm.brand || m.brand === attributeForm.brand).map(m => ({ id: m.id, label: m.model, sub: m.device_type }))}
                        value={attributeForm.model ? { id: attributeForm.model.id, label: attributeForm.model.model } : null}
                        onSelect={item => {
                          const m = phoneModels.find(x => x.id === item?.id) || null
                          setAttributeForm(p => ({ ...p, model: m, brand: m ? m.brand : p.brand }))
                        }}
                        openOnFocus
                      />
                      <div className="form-group">
                        <label>Adresse MAC</label>
                        <input value={attributeForm.mac_address} onChange={e => setAttributeForm(p => ({ ...p, mac_address: e.target.value }))} placeholder="AA:BB:CC:DD:EE:FF" />
                      </div>
                      <div className="form-group">
                        <label>Numéro de série</label>
                        <input value={attributeForm.serial_number} onChange={e => setAttributeForm(p => ({ ...p, serial_number: e.target.value }))} />
                      </div>
                    </div>
                    <button className="btn-primary" style={{ fontSize: 12, padding: '5px 12px', marginTop: 8 }} onClick={attributePhone}>Attribuer</button>
                  </>
                )}

                {phone && (
                  <>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                      <div style={{ fontSize: 13, color: 'var(--c-text-2)', fontWeight: 600 }}>
                        Appareil : {phone.mac_address} {phoneModels.length > 0 && phoneModels.find(m => m.id === phone.phone_model_id) && `(${phoneModels.find(m => m.id === phone.phone_model_id).brand} ${phoneModels.find(m => m.id === phone.phone_model_id).model})`}
                      </div>
                    </div>

                    <div style={{ marginBottom: 12 }}>
                      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--c-text-2)', textTransform: 'uppercase', letterSpacing: '0.5px', marginBottom: 6 }}>Réseau</div>
                      <div className="form-group" style={{ maxWidth: 220 }}>
                        <label>Protocole de provisioning</label>
                        <select value={phone.provisioning_protocol || 'https'} onChange={e => savePhoneField('provisioning_protocol', e.target.value)}>
                          {['tftp', 'http', 'https', 'ftp', 'ftps'].map(p => (
                            <option key={p} value={p}>{p.toUpperCase()}</option>
                          ))}
                        </select>
                      </div>
                    </div>

                    <div style={{ fontSize: 13, marginTop: 8 }}>
                      Touches, options et boutons sous l'écran : <a style={{ cursor: 'pointer' }} onClick={() => setTab(4)}>onglet Provisionnement →</a>
                    </div>
                  </>
                )}
              </div>
            )}

            <div className="ifield-section-title" style={{ marginTop: 20 }}>CDR</div>
            <ContactCdrTab id={id} companyId={companyId} sipExt={sipExt} sipExtLoading={sipExtLoading} />
          </div>
        ) : (
          <div>
            <div className="ifield-section-title">Pastilles contact</div>
            <SpecialtySelector contactId={id} companies={c.companies} onChanged={async () => { await reloadQuiet(); loadTabs() }} />
            {(statuses.length > 0 || (c.statuses || []).length > 0) && <>
              <div className="ifield-section-title" style={{ marginTop: 14 }}>Pastilles</div>
              <StatusSelector entityId={id} statuses={c.statuses} allStatuses={statuses} apiPath="/v1/contacts"
                onChange={list => { setContact(x => ({ ...x, statuses: list })); loadTabs() }} />
            </>}

            <div className="ifield-section-title" style={{ marginTop: 20 }}>Coordonnées</div>
            <div className="ifields-grid">
              <InlineField label="Prénom" value={c.first_name} onSave={v => saveField('first_name', v)} />
              <InlineField label="Nom" value={c.last_name} onSave={v => saveField('last_name', v)} />
              <ContactCompaniesField contact={c} onChanged={data => { setContact(data); loadTabs() }} />
              {(c.office_phone_options || []).length > 1 ? (
                <div className="ifield">
                  <div className="ifield-label">Téléphone bureau</div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <select value={c.office_phone_choice || ''} title="Numéro de la compagnie lié à ce contact (modifiable dans la fiche de la compagnie)"
                      onChange={async e => { const r = await api.put(`/v1/contacts/${id}/office-phone-link`, { channel_id: e.target.value || null }); setContact(r.data) }}
                      style={{ border: '1px solid var(--c-border-strong)', borderRadius: 4, padding: '4px 6px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)' }}>
                      {c.office_phone_options.map(o => <option key={o.id || 'main'} value={o.id || ''}>{o.value} — {o.label}</option>)}
                    </select>
                    {c.phone && <CallButton number={c.phone} />}
                  </div>
                </div>
              ) : <InlineField label="Téléphone bureau" value={c.phone} onSave={v => savePhone(v)} call />}
              <InlineField label="Poste SIP" value={c.extension} onSave={v => saveField('extension', v)} />
              <InlineField label="Cellulaire" value={c.mobile} onSave={v => saveField('mobile', v)} call />
              <InlineField label="Autre numéro" value={c.phone_other} onSave={v => saveField('phone_other', v)} call />
              <div>
                <InlineField label="Courriel" value={c.email} onSave={v => saveField('email', v)} />
                {/* TASK-003.5 : courriel supplementaire (contacts.email_other) juste sous le courriel */}
                {(c.email_other || showOtherEmail)
                  ? <InlineField label="Autre courriel" type="email" value={c.email_other} onSave={v => { saveField('email_other', v || null); if (!v) setShowOtherEmail(false) }} />
                  : <button className="btn-link" style={{ fontSize: 12, background: 'none', border: 'none', padding: '2px 0', color: 'var(--brand)', cursor: 'pointer' }} onClick={() => setShowOtherEmail(true)}>+ Ajouter un courriel</button>}
              </div>
              <div className="ifield-full">
                <InlineField label="Notes internes" value={c.notes_internal} multiline onSave={v => saveField('notes_internal', v)} />
              </div>
            </div>
            {/* TASK-026.9 : case discrete -- le client peut aussi la decocher lui-meme par le lien au bas des courriels de Zeko */}
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--c-muted)', marginTop: 8, cursor: 'pointer' }}
              title="Décochée : Zéko n'écrit jamais à ce contact (le client peut la décocher lui-même par le lien au bas des courriels de Zéko)">
              <input type="checkbox" checked={!c.zeko_replies_off} onChange={e => saveField('zeko_replies_off', !e.target.checked)} style={{ width: 13, height: 13 }} />
              Zéko peut répondre à ce contact
            </label>
            <div className="ifield-section-title" style={{ marginTop: 20 }}>Anciennes coordonnées</div>
            <FormerInfoSection entityId={c.id} kinds={['email', 'phone', 'name']} />


            {c.companies.length > 0 && (
              <>
                <div className="ifield-section-title" style={{ marginTop: 20 }}>Compagnies</div>
                {c.companies.map(co => (
                  <div key={co.contact_company_id} className="comm-row">
                    <button className="contact-name-link" onClick={() => navigate(`/companies/${co.company_id}`)}>{co.company_name}</button>
                    <ContactFunctionsEditor companyId={co.company_id} contactId={id} current={co.functions} onSaved={async () => { await reloadQuiet(); loadTabs() }} />
                    {co.is_primary && <span className="primary-badge">Principal</span>}
                  </div>
                ))}
              </>
            )}


            <div className="record-meta">
              Créé le {new Date(c.created_at).toLocaleString('fr-CA')}
              {c.updated_at !== c.created_at && <> · Modifié le {new Date(c.updated_at).toLocaleString('fr-CA')}</>}
            </div>

            <ContactTachesSection contactId={id} onNewTask={() => setShowTask(true)} />

            {showJournal && (
              <>
                <div className="ifield-section-title" style={{ marginTop: 24 }}>Journal</div>
                <JournalFeed entityId={id} />
              </>
            )}

            <div style={{ marginTop: 32, paddingTop: 16, borderTop: '1px solid var(--c-border)' }}>
              <button className="inv-del-btn" onClick={deleteContact}>Supprimer le contact</button>
              {twins.length > 0 && <button className="btn-secondary" style={{ marginLeft: 10 }} onClick={() => setShowMerge(true)}
                title={`Semblable : ${twins.map(t => t.nom).join(', ')}`}>Fusionner ({twins.length === 1 ? `semblable : ${twins[0].nom}` : `${twins.length} fiches semblables`})</button>}
            </div>
            {showMerge && <MergeModal kind="contact" id={id} name={`${c.first_name} ${c.last_name}`.trim()} onClose={() => setShowMerge(false)}
              onDone={keep => { setShowMerge(false); setTwins([]); if (keep === id) load(); else navigate(`/contacts/${keep}`) }} />}
          </div>
        )}
      </div>
    </div>
  )
}

function ContactTachesSection({ contactId, onNewTask }) {
  const [tasks, setTasks] = useState([])
  const [loading, setLoading] = useState(true)
  const [showCompleted, setShowCompleted] = useState(false)

  useEffect(() => {
    api.get(`/v1/tasks?contact_id=${contactId}`).then(r => { setTasks(r.data); setLoading(false) })
  }, [contactId])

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
  if (loading) return null

  return (
    <div style={{ marginTop: 24 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <div className="ifield-section-title" style={{ margin: 0 }}>Tâches & Suivi</div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 12, color: 'var(--c-muted)', cursor: 'pointer' }}>
            <input type="checkbox" checked={showCompleted} onChange={e => setShowCompleted(e.target.checked)} style={{ accentColor: 'var(--brand)' }} />
            Complétées
          </label>
          <button className="btn-secondary" onClick={onNewTask} style={{ fontSize: 12, padding: '4px 10px' }}>+ Tâche</button>
        </div>
      </div>
      {filtered.length === 0 ? (
        <div style={{ fontSize: 13, color: 'var(--c-faint)', padding: '12px 0' }}>Aucune tâche en cours.</div>
      ) : filtered.map(t => {
        const overdue = t.due_date && !t.completed && parseDay(t.due_date) < new Date(new Date().toDateString())
        return (
          <div key={t.id} style={{ display: 'flex', gap: 8, padding: '10px 12px', borderRadius: 8, border: '1px solid var(--c-border)', marginBottom: 6, background: t.completed ? 'var(--c-surface-2)' : 'var(--c-surface)', alignItems: 'flex-start' }}>
            <input type="checkbox" checked={t.completed} onChange={() => toggleComplete(t)} style={{ width: 14, height: 14, accentColor: 'var(--brand)', marginTop: 2, cursor: 'pointer', flexShrink: 0 }} />
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: t.completed ? 'var(--c-faint)' : 'var(--c-text)', textDecoration: t.completed ? 'line-through' : 'none' }}>{t.title}</div>
              <div style={{ fontSize: 11, color: overdue ? '#DC2626' : 'var(--c-faint)', marginTop: 2 }}>
                {t.due_date && <span>{overdue ? '⚠ ' : ''}{new Date(t.due_date + 'T12:00:00').toLocaleDateString('fr-CA')}{t.due_time ? ` ${t.due_time}` : ''}</span>}
                {t.assigned_name && <span style={{ marginLeft: 8 }}>· {t.assigned_name}</span>}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}

// ── Accès portail client ───────────────────────────────────────────────────────

function generatePassword() {
  const chars = 'ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789!@#$%'
  let pw = ''
  for (let i = 0; i < 12; i++) pw += chars[Math.floor(Math.random() * chars.length)]
  return pw
}

const PORTAL_PERM_GROUPS = [
  {
    title: 'ACCÈS GÉNÉRAL',
    fields: [
      ['can_view_invoices', 'Voir les factures'],
      ['can_view_tickets', 'Voir les tickets'],
      ['can_create_tickets', 'Créer des tickets'],
      ['can_view_equipment', "Voir l'inventaire"],
    ],
  },
  {
    title: 'GESTION DES ACCÈS (TASK-001.2)',
    fields: [
      ['can_unlock_access', 'Débloquer les accès de sa compagnie (collègues bloqués après des mauvais mots de passe)'],
    ],
  },
  {
    title: 'TÉLÉPHONIE — MON POSTE',
    fields: [
      ['can_view_own_extension', 'Voir son propre poste (statut, extension)'],
      ['can_edit_extension_name', 'Modifier le nom affiché de son poste'],
      ['can_edit_call_forward', "Gérer ses renvois d'appel"],
      ['can_edit_dnd', 'Activer/désactiver Ne pas déranger'],
      ['can_edit_voicemail', 'Gérer ses options de messagerie vocale'],
      ['can_view_own_cdr', "Voir son historique d'appels personnel"],
      ['can_view_voicemail_messages', 'Écouter ses messages vocaux'],
      ['can_receive_alerts', 'Recevoir les alertes (poste hors ligne, etc.)'],
    ],
  },
  {
    title: 'TÉLÉPHONIE — GESTIONNAIRE (toute la compagnie)',
    warn: true,
    fields: [
      ['can_manage_telephony', 'Gérer les postes de la compagnie (nom, voicemail, renvois)'],
      ['can_manage_ivr', 'Gérer les menus IVR'],
      ['can_manage_groups', "Gérer les groupes d'appel / ring groups"],
      ['can_manage_audio_prompts', "Gérer les messages audio / musique d'attente (téléverser, renommer, supprimer)"],
      ['can_listen_audio_prompts', 'Écouter les messages audio / musique d\'attente'],
      ['can_generate_voice_prompts', 'Générer une phrase par synthèse vocale (IA)'],
      ['can_view_company_cdr', "Voir l'historique d'appels de toute la compagnie"],
    ],
  },
]


// TASK-017.3 (Philippe, 2026-12-04) : onglet « Portail client » de la fiche contact -- privilèges cochés directement, mot de
// passe jamais affiché (réinitialiser), connexions, et ce que le client a regardé au portail (voir ce qui est utile).
const PORTAL_WHAT = {
  invoices: 'Onglet Factures', devis: 'Onglet Devis', tickets: 'Onglet Tickets', equipment: 'Onglet Équipements',
  extension: 'Onglet Mon poste', telephony: 'Onglet Gestion téléphonique', access: 'Onglet Accès bloqués',
  devis_doc: 'Devis ouvert', facture_pdf: 'Facture (PDF)', portal_home: 'Portail ouvert',
}
const PORTAL_METHOD = { code_email: 'Code par courriel', code_sms: 'Code par texto', password: 'Mot de passe' }
const fmtAt = iso => iso ? new Date(iso).toLocaleString('fr-CA', { dateStyle: 'short', timeStyle: 'short' }) : ''

function PortalTab({ contact }) {
  const [portalUser, setPortalUser] = useState(undefined)
  const [activity, setActivity] = useState(null)
  const [showModal, setShowModal] = useState(false)
  const [msg, setMsg] = useState('')

  const [perms, setPerms] = useState(null)
  const loadActivity = id => {
    api.get(`/v1/portal/users/${id}/activity`).then(r => setActivity(r.data)).catch(() => setActivity(null))
    api.get(`/v1/portal/users/${id}/perms`).then(r => setPerms(r.data)).catch(() => setPerms(null))   // TASK-017.4
    api.get(`/v1/track/portal/${id}/opens`).then(r => setInviteOpens(r.data)).catch(() => setInviteOpens([]))   // invitation lue ?
  }
  const [inviteOpens, setInviteOpens] = useState(null)
  useEffect(() => {
    api.get(`/v1/portal/users?contact_id=${contact.id}`).then(r => {
      const u = r.data[0] || null
      setPortalUser(u)
      if (u) loadActivity(u.id)
    })
  }, [contact.id])

  async function put(data) {
    try { const r = await api.put(`/v1/portal/users/${portalUser.id}`, data); setPortalUser(r.data) }
    catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }
  async function del() {
    if (!await askConfirm(`Supprimer l'accès portail de ${contact.first_name} ${contact.last_name} ? Son journal de connexions sera effacé aussi.`)) return
    await api.delete(`/v1/portal/users/${portalUser.id}`)
    setPortalUser(null); setActivity(null)
  }
  async function invite() {
    setMsg('')
    try { const r = await api.post(`/v1/portal/users/${portalUser.id}/invite`); setMsg(`Invitation envoyée à ${r.data.to}`) }
    catch (e) { setMsg(e.response?.data?.detail || 'Invitation impossible') }
  }
  async function resetPassword() {
    if (!await askConfirm('Réinitialiser le mot de passe ? Il sera effacé : le client se connectera avec un code reçu par courriel ou texto, et il en sera avisé.')) return
    try {
      const r = await api.post(`/v1/portal/users/${portalUser.id}/reset-password`)
      setPortalUser(u => ({ ...u, has_password: false }))
      setMsg(r.data.told ? `Mot de passe réinitialisé ; avis envoyé à ${r.data.told}.` : 'Mot de passe réinitialisé (aucun avis n\'a pu partir).')
    } catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }

  if (portalUser === undefined) return <div className="loading">Chargement...</div>
  const box = { background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: '12px 16px', marginBottom: 14 }
  const ident = contact.email || contact.mobile

  if (!portalUser) return (
    <div style={{ paddingTop: 16 }}>
      <div style={box}>
        <div style={{ fontSize: 14, marginBottom: 10 }}>{contact.first_name} n'a pas d'accès au portail client.</div>
        {ident ? <>
          <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 10 }}>Il se connectera avec {contact.email ? <>son courriel <strong>{contact.email}</strong></> : <>son cellulaire <strong>{contact.mobile}</strong> (code par texto)</>}.</div>
          <button className="btn-primary" onClick={() => setShowModal(true)}>+ Activer l'accès portail</button>
        </> : <div style={{ fontSize: 13, color: '#B45309' }}>Pour l'activer, ajoutez un courriel ou un cellulaire dans l'onglet Général : il sert à se connecter (code par courriel ou par texto).</div>}
      </div>
      {showModal && <PortalAccessModal contact={contact} existing={null} onClose={() => setShowModal(false)}
        onSaved={u => { setPortalUser(u); setShowModal(false); loadActivity(u.id) }} />}
    </div>
  )

  const locked = portalUser.lock?.banned || portalUser.lock?.locked_until
  return (
    <div style={{ paddingTop: 16 }}>
      <div style={{ ...box, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 13 }}>Se connecte avec <strong>{contact.email || contact.mobile || '—'}</strong>{contact.email && contact.mobile ? <span style={{ color: 'var(--c-muted)' }}> ou {contact.mobile}</span> : null}</span>
        <span style={{ fontSize: 12, color: 'var(--c-faint)' }}>Dernière connexion : {portalUser.last_login ? fmtAt(portalUser.last_login) : 'jamais'}</span>
        <button onClick={() => put({ is_active: !portalUser.is_active })}
          style={{ fontSize: 11, fontWeight: 600, padding: '2px 10px', borderRadius: 10, border: 'none', cursor: 'pointer', background: portalUser.is_active ? 'var(--c-tint-green)' : 'var(--c-tint-red)', color: portalUser.is_active ? '#059669' : '#DC2626' }}>
          {portalUser.is_active ? 'Actif' : 'Inactif'}</button>
        {locked && <>
          <span style={{ fontSize: 12, fontWeight: 600, color: '#DC2626' }}>{portalUser.lock.banned ? 'Bloqué (trop d\'essais)' : `Bloqué jusqu'à ${new Date(portalUser.lock.locked_until).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })}`}</span>
          <button className="btn-secondary" style={{ fontSize: 12, padding: '2px 10px' }} onClick={async () => setPortalUser((await api.put(`/v1/portal/users/${portalUser.id}/unlock`)).data)}>Débloquer</button>
        </>}
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
          <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} onClick={invite}>📧 Inviter</button>
          <button onClick={del} style={{ fontSize: 12, padding: '4px 10px', background: 'none', border: '1px solid #FCA5A5', color: '#DC2626', borderRadius: 6, cursor: 'pointer' }}>Supprimer l'accès</button>
        </div>
      </div>
      {msg && <div style={{ fontSize: 13, margin: '0 0 12px' }}>{msg}</div>}
      {inviteOpens && <div style={{ fontSize: 12, margin: '-6px 0 12px', color: inviteOpens.length ? '#059669' : 'var(--c-faint)' }}
        title={inviteOpens.map(o => fmtAt(o.opened_at)).join('\n')}>
        {inviteOpens.length ? `👁 Courriel d'invitation (ou de mot de passe) ouvert ${inviteOpens.length} fois · dernière fois le ${fmtAt(inviteOpens[0].opened_at)}` : 'Courriel d\'invitation : pas encore ouvert'}
      </div>}

      <div style={{ ...box, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 13, fontWeight: 600 }}>Mot de passe</span>
        <span style={{ fontSize: 13, letterSpacing: portalUser.has_password ? 2 : 0 }}>{portalUser.has_password ? '••••••••' : 'aucun — connexion par code (courriel ou texto)'}</span>
        {portalUser.has_password && <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} onClick={resetPassword}>Réinitialiser le mot de passe</button>}
      </div>

      {/* TASK-017.4 : privilèges = pastilles contact (une seule source) -- lecture seule ici */}
      <div className="ifield-section-title" style={{ marginBottom: 8 }}>Privilèges au portail</div>
      {perms && <div style={box}>
        {perms.items.map(p => (
          <div key={p.key} style={{ display: 'flex', gap: 10, alignItems: 'baseline', fontSize: 13, padding: '3px 0' }}>
            <span style={{ width: 18, color: p.by.length ? '#059669' : 'var(--c-faint)', fontWeight: 700 }}>{p.by.length ? '✓' : '—'}</span>
            <span style={{ minWidth: 260, color: p.by.length ? 'var(--c-text)' : 'var(--c-faint)' }}>{p.label}</span>
            {p.by.length > 0 && <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>par {p.by.join(', ')}</span>}
          </div>
        ))}
        <div style={{ display: 'flex', gap: 10, fontSize: 13, padding: '3px 0' }}><span style={{ width: 18, color: '#059669', fontWeight: 700 }}>✓</span><span style={{ minWidth: 260 }}>Créer des tickets</span><span style={{ fontSize: 12, color: 'var(--c-muted)' }}>tout le monde</span></div>
        <div style={{ display: 'flex', gap: 10, fontSize: 13, padding: '3px 0' }}><span style={{ width: 18, color: perms.poste ? '#059669' : 'var(--c-faint)', fontWeight: 700 }}>{perms.poste ? '✓' : '—'}</span><span style={{ minWidth: 260, color: perms.poste ? 'var(--c-text)' : 'var(--c-faint)' }}>Mon poste (renvois, messagerie, ses appels)</span><span style={{ fontSize: 12, color: 'var(--c-muted)' }}>{perms.poste ? 'il a un poste' : 'aucun poste'}</span></div>
      </div>}
      <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 18 }}>Pour changer ces privilèges, change ses <strong>pastilles contact</strong> (onglet Général) ; ce que chaque pastille donne se règle dans Administration → Configuration générale → Pastilles contact.</div>

      <div className="ifield-section-title" style={{ marginBottom: 8 }}>Connexions</div>
      {!activity ? <div className="loading">Chargement...</div> : activity.logins.length === 0 ? <div style={{ fontSize: 13, color: 'var(--c-faint)', marginBottom: 18 }}>Aucune connexion enregistrée (le journal existe depuis le 2026-12-04).</div> : (
        <table className="data-table" style={{ width: '100%', marginBottom: 18 }}>
          <thead><tr><th>Date</th><th>Façon</th><th>IP</th><th>D'où</th></tr></thead>
          <tbody>{activity.logins.map((e, i) => <tr key={i}><td>{fmtAt(e.at)}</td><td>{PORTAL_METHOD[e.method] || e.method}</td><td style={{ fontFamily: 'monospace' }}>{e.ip || ''}</td><td>{e.geo || ''}</td></tr>)}</tbody>
        </table>
      )}

      <div className="ifield-section-title" style={{ marginBottom: 8 }}>Ce qui a été vu au portail</div>
      {activity && (activity.views.length === 0 ? <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Rien encore.</div> : <>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
          {activity.summary.map(x => <span key={x.what} style={{ ...box, marginBottom: 0, padding: '6px 12px', fontSize: 13 }} title={`Dernière fois : ${fmtAt(x.last)}`}>
            {PORTAL_WHAT[x.what] || x.what} : <strong>{x.count}</strong></span>)}
        </div>
        <table className="data-table" style={{ width: '100%' }}>
          <thead><tr><th>Date</th><th>Quoi</th><th>Détail</th></tr></thead>
          <tbody>{activity.views.slice(0, 100).map((e, i) => <tr key={i}><td>{fmtAt(e.at)}</td><td>{PORTAL_WHAT[e.what] || e.what}</td><td>{e.label || ''}</td></tr>)}</tbody>
        </table>
      </>)}
    </div>
  )
}

function PortalAccessModal({ contact, existing, onClose, onSaved }) {
  const isEdit = !!existing
  const primaryCompany = contact.companies?.find(x => x.is_primary) || contact.companies?.[0]
  const [companyId, setCompanyId] = useState(existing?.company_id || primaryCompany?.company_id || '')
  // Nom et courriel : ceux de la fiche (lies, jamais copies -- TASK-014.2) ; le client change son courriel dans sa fiche
  const fullName = `${contact.first_name || ''} ${contact.last_name || ''}`.trim()
  const email = contact.email || ''
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [form, setForm] = useState(() => {
    const base = {}
    PORTAL_PERM_GROUPS.forEach(g => g.fields.forEach(([k]) => { base[k] = existing ? existing[k] : (k === 'can_view_invoices' || k === 'can_view_tickets') }))
    return base
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  function genPassword() {
    const pw = generatePassword()
    setPassword(pw)
    setShowPassword(true)
  }

  async function save() {
    if (!email && !contact.mobile) { setError('Ce contact n’a ni courriel ni cellulaire : ajoutez-en un dans sa fiche, il sert à se connecter au portail'); return }
    if (!companyId) {          // TASK-017.2 : mot de passe facultatif (connexion par code)
      setError('Compagnie requise')
      return
    }
    setSaving(true)
    setError('')
    try {
      let r
      if (isEdit) {
        const payload = { ...form }
        if (password) payload.password = password
        r = await api.put(`/v1/portal/users/${existing.id}`, payload)
      } else {
        r = await api.post('/v1/portal/users', {
          contact_id: contact.id, company_id: companyId,
          password: password || null, ...form,
        })
      }
      onSaved(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur')
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 460, maxHeight: '85vh', overflowY: 'auto' }} onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">{isEdit ? "Modifier l'accès portail" : 'Nouvel accès portail'}</h3>
        {error && <div className="form-error">{error}</div>}
        <div className="form-group">
          <label>Compagnie *</label>
          <select value={companyId} onChange={e => setCompanyId(e.target.value)} disabled={isEdit}>
            <option value="">— Sélectionner —</option>
            {(contact.companies || []).map(co => <option key={co.company_id} value={co.company_id}>{co.company_name}</option>)}
          </select>
        </div>
        <div className="form-group">
          <label>Se connecte avec</label>
          <div style={{ fontSize: 14 }}>{fullName} · {email || contact.mobile || <span style={{ color: '#DC2626' }}>ni courriel ni cellulaire dans la fiche</span>}</div>
          <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 2 }}>Le courriel de la fiche : s’il change dans la fiche, sa connexion suit.</div>
        </div>
        <div className="form-group">
          <label>{isEdit ? 'Nouveau mot de passe (laisser vide pour ne pas changer)' : 'Mot de passe (facultatif : le client se connecte avec un code reçu par courriel ou texto)'}</label>
          <div style={{ display: 'flex', gap: 8 }}>
            <input type={showPassword ? 'text' : 'password'} value={password} onChange={e => setPassword(e.target.value)} style={{ flex: 1 }} />
            <button type="button" className="btn-secondary" style={{ fontSize: 12, whiteSpace: 'nowrap' }} onClick={genPassword}>Générer</button>
          </div>
          {showPassword && password && <div style={{ fontSize: 12, color: '#059669', marginTop: 4 }}>Copie ce mot de passe pour le transmettre au client — il ne sera plus affiché après.</div>}
        </div>
        <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 12 }}>Ses privilèges au portail viennent de ses pastilles contact dans cette compagnie (TASK-017.4).</div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : isEdit ? 'Enregistrer' : 'Créer'}</button>
        </div>
      </div>
    </div>
  )
}
