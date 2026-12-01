import PrivilegesAdmin from '../components/PrivilegesAdmin'
import { useState, useEffect } from 'react'
import { useSearchParams } from 'react-router-dom'
import api from '../services/api'
import { playReminder, notificationState, askNotificationPermission, showNotification } from '../components/ticketReminder'
import KnowledgeGraphViewer from '../components/KnowledgeGraphViewer'
import './Admin.css'
import { parseDay } from '../utils/date'
import { invalidateFeatures } from '../hooks/useFeatures'
import MailboxesPanel from '../components/MailboxesPanel'
import MailRulesPanel from '../components/MailRules'
import CompanySettingsPanel from '../components/CompanySettingsPanel'
import JournalPanel from '../components/JournalPanel'
import PastillesPanel from '../components/PastillesPanel'
import SpecialtiesPanel from '../components/SpecialtiesPanel'
import { askConfirm } from '../components/Dialog'
import BankRulesPanel from '../components/BankRulesPanel'
import AudioDevicesPanel from '../components/AudioDevicesPanel'
import ZekoProposals from '../components/ZekoProposals'

const ROLES = ['admin', 'manager', 'tech', 'billing', 'readonly']
const ROLE_LABELS = { admin: 'Admin', manager: 'Gérant', tech: 'Technicien', billing: 'Facturation', readonly: 'Lecture seule' }
const ROLE_COLORS = { admin: '#DC2626', manager: '#7C3AED', tech: 'var(--brand)', billing: '#059669', readonly: 'var(--c-muted)' }

const fmtDate = s => s ? parseDay(s).toLocaleDateString('fr-CA', { year:'numeric', month:'short', day:'numeric' }) : '—'

// Arbre de privilèges (TASK-S053) : cocher le "maître" d'une branche coche/décoche
// aussi tous ses sous-items en un clic (cascade), révèle/cache la branche
// (progressive disclosure — "un scroll down avec l'arbre d'option"), et chaque
// sous-item reste éditable individuellement après coup sans affecter les autres.
function PermissionBranch({ masterKey, masterLabel, items, form, onChange, headerBg, headerColor }) {
  const [expanded, setExpanded] = useState(!!form[masterKey])
  useEffect(() => { if (form[masterKey]) setExpanded(true) }, [form[masterKey]])
  const checkedCount = items.filter(([k]) => form[k]).length

  function toggleMaster(checked) {
    onChange(masterKey, checked)
    items.forEach(([k]) => onChange(k, checked))
    setExpanded(checked)
  }

  return (
    <div style={{ background: headerBg || 'var(--c-surface-2)', border: `1px solid ${headerColor ? headerColor + '55' : 'var(--c-border)'}`, borderRadius: 8, padding: '12px 16px', marginBottom: 12 }}>
      <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 600, color: headerColor || 'var(--c-text-2)', cursor: 'pointer' }}>
        <input type="checkbox" checked={!!form[masterKey]} onChange={e => toggleMaster(e.target.checked)} />
        <span style={{ flex: 1 }} onClick={e => { e.preventDefault(); setExpanded(v => !v) }}>{masterLabel}</span>
        <span style={{ fontSize: 11, fontWeight: 400, color: 'var(--c-faint)' }}>
          {checkedCount}/{items.length} · {expanded ? '▾' : '▸'}
        </span>
      </label>
      {expanded && (
        <div style={{ marginLeft: 26, marginTop: 8 }}>
          {items.map(([key, label]) => (
            <label key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 14, marginBottom: 6, cursor: 'pointer' }}>
              <input type="checkbox" checked={!!form[key]} onChange={e => onChange(key, e.target.checked)} />
              {label}
            </label>
          ))}
        </div>
      )}
    </div>
  )
}

const TABS = ['Utilisateurs', 'Portail client', 'Intégrations', 'Zéko', 'Backup cloud', 'Configuration générale', 'Deuxième cerveau', 'Entreprise', 'Journal', 'Privilèges']
// Slugs stables (pas l'index) pour que l'URL survive un reordonnancement de TABS.
const TAB_SLUGS = ['utilisateurs', 'portail-client', 'integrations', 'zeko', 'backup-cloud', 'configuration', 'graphe-connaissance', 'entreprise', 'journal', 'privileges']
// anciens onglets regroupes dans Configuration generale (2026-10-16)
const OLD_TABS = { tickets: 'tickets', 'methodes-paiement': 'paiements', pastilles: 'pastilles' }

export default function Admin() {
  const [searchParams, setSearchParams] = useSearchParams()
  // google_calendar/backup restent prioritaires -- ce sont des callbacks OAuth qui
  // doivent atterrir sur le bon onglet meme sans ?tab= (IntegrationsPanel/BackupPanel
  // les effacent eux-memes une fois le message affiche, voir plus bas).
  const initialTab = searchParams.get('google_calendar') ? 2
    : searchParams.get('backup') ? 4
    : Math.max(0, TAB_SLUGS.indexOf(OLD_TABS[searchParams.get('tab')] ? 'configuration' : searchParams.get('tab')))
  const [tab, setTab] = useState(initialTab)

  // Persiste l'onglet actif dans l'URL -- sinon un refresh retombe toujours sur
  // le premier onglet (Utilisateurs), meme si on etait sur un autre.
  function selectTab(i) {
    setTab(i)
    const next = new URLSearchParams(searchParams)
    next.set('tab', TAB_SLUGS[i])
    setSearchParams(next, { replace: true })
  }

  return (
    <div className="adm-page">
      <div className="adm-header">
        <h1 className="adm-title">Administration</h1>
      </div>
      <div className="adm-tabs">
        {TABS.map((t, i) => (
          <button key={t} className={`adm-tab${tab === i ? ' active' : ''}`} onClick={() => selectTab(i)}>{t}</button>
        ))}
      </div>
      <div className="adm-body">
        {tab === 0 && <UsersPanel />}
        {tab === 1 && <PortalUsersPanel />}
        {tab === 2 && <><MailboxesPanel /><IntegrationsPanel /><SmsSettingsPanel /><VoipServersPanel /></>}
        {tab === 3 && <ZekoAdmin initial={searchParams.get('section')} />}
        {tab === 4 && <BackupPanel />}
        {tab === 5 && <ConfigPanel initial={OLD_TABS[searchParams.get('tab')] || searchParams.get('section')} />}
        {tab === 6 && <KnowledgeGraphViewer />}
        {tab === 7 && <CompanySettingsPanel only="entreprise" />}
        {tab === 8 && <JournalPanel />}
        {tab === 9 && <PrivilegesAdmin />}
      </div>
    </div>
  )
}

// Agenda (TASK-026.10, Philippe : « mets les options d'agenda là ») : heures d'ouverture, plages de RDV et ce que Zeko
// propose quand un client veut deplacer un RDV. Valeurs par defaut = celles d'avant (codees en dur jusque-la).
const AGENDA_DAYS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
function AgendaSettingsPanel() {
  const [c, setC] = useState(null)
  const [msg, setMsg] = useState('')
  const [saving, setSaving] = useState(false)
  useEffect(() => { api.get('/v1/settings/agenda').then(r => setC(r.data)) }, [])
  if (!c) return null
  const set = (k, v) => { setC(p => ({ ...p, [k]: v })); setMsg('') }
  const setDay = (i, v) => setC(p => ({ ...p, hours: { ...p.hours, [i]: v }, lunch: v ? p.lunch : { ...p.lunch, [i]: null } }))
  const setLunch = (i, v) => set('lunch', { ...c.lunch, [i]: v })
  const setDur = (kind, k, v) => set('durations', { ...c.durations, [kind]: { ...c.durations[kind], [k]: v } })
  async function save() {
    setSaving(true); setMsg('')
    try { const r = await api.put('/v1/settings/agenda', { ...c, demo_months: Number(c.demo_months), demo_techs: (c.demo_techs || []).map(n => n.trim()).filter(Boolean) }); setC(p => ({ ...r.data, defaults: p.defaults })); setMsg('Enregistré') }
    catch (e) { setMsg(e.response?.data?.detail || 'Refusé') } finally { setSaving(false) }
  }
  const card = { background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 24, marginBottom: 20 }
  const h3 = { fontSize: 15, fontWeight: 700, color: 'var(--c-text)', margin: '0 0 6px' }
  const note = { fontSize: 13, color: 'var(--c-muted)', margin: '0 0 14px' }
  const num = (value, onChange, w = 80) => <input type="number" value={value} onChange={e => onChange(parseInt(e.target.value, 10) || 0)} style={{ width: w }} />
  const field = (label, input) => <div className="form-group" style={{ marginBottom: 0 }}><label>{label}</label>{input}</div>
  const row = { display: 'flex', gap: 16, alignItems: 'flex-end', flexWrap: 'wrap' }
  return (
    <div>
      <div style={card}>
        <h3 style={h3}>Heures d'ouverture</h3>
        <p style={note}>Les plages de RDV et d'appel (page de prise de RDV, propositions de Zéko) sont prises dans ces heures. Les fériés du Québec (8 congés statutaires) sont fermés automatiquement. Pendant le dîner, aucune plage n'est offerte. La marge de chaque technicien (Employés → Agenda) s'applique aussi à l'ouverture, au dîner et à la fermeture.</p>
        {AGENDA_DAYS.map((d, i) => {
          const h = c.hours[i]
          return (
            <div key={d} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '6px 0', borderTop: i ? '1px solid var(--c-surface-3)' : 'none', flexWrap: 'wrap' }}>
              <span style={{ width: 90, fontWeight: 600, fontSize: 14 }}>{d}</span>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, width: 90 }}>
                <input type="checkbox" checked={!!h} onChange={e => setDay(i, e.target.checked ? ['08:00', '16:00'] : null)} /> {h ? 'Ouvert' : 'Fermé'}
              </label>
              {h && <>
                <input type="time" value={h[0]} onChange={e => setDay(i, [e.target.value, h[1]])} />
                <span style={{ color: 'var(--c-muted)' }}>à</span>
                <input type="time" value={h[1]} onChange={e => setDay(i, [h[0], e.target.value])} />
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, marginLeft: 12 }}>
                  <input type="checkbox" checked={!!c.lunch?.[i]} onChange={e => setLunch(i, e.target.checked ? ['12:00', '13:00'] : null)} /> Dîner
                </label>
                {c.lunch?.[i] && <>
                  <input type="time" value={c.lunch[i][0]} onChange={e => setLunch(i, [e.target.value, c.lunch[i][1]])} />
                  <span style={{ color: 'var(--c-muted)' }}>à</span>
                  <input type="time" value={c.lunch[i][1]} onChange={e => setLunch(i, [c.lunch[i][0], e.target.value])} />
                </>}
              </>}
            </div>
          )
        })}
      </div>

      <div style={card}>
        <h3 style={h3}>Plages de RDV et d'appel</h3>
        <p style={note}>Un appel peut commencer dès l'ouverture ; un RDV (visite) pas avant la première heure ci-dessous.</p>
        <div style={row}>
          {field('Première heure d\'un RDV', <input type="time" value={c.rdv_earliest_start} onChange={e => set('rdv_earliest_start', e.target.value)} />)}
          {field('Pas entre deux plages (min)', num(c.slot_minutes, v => set('slot_minutes', v)))}
          {field('Chercher sur (jours)', num(c.lookahead_days, v => set('lookahead_days', v)))}
          {field('Appel au plus tôt dans (heures)', num(c.appel_min_delay_hours, v => set('appel_min_delay_hours', v)))}
          {field('RDV au plus tôt dans (jours)', num(c.rdv_min_delay_days, v => set('rdv_min_delay_days', v)))}
        </div>
        {[['appel', 'Durée d\'un appel (min)'], ['distance', 'Assistance à distance (min)'], ['rdv', 'Durée d\'un RDV (min)']].map(([k, l]) => (
          <div key={k} style={{ ...row, marginTop: 14 }}>
            <span style={{ width: 170, fontSize: 13, fontWeight: 600, alignSelf: 'center' }}>{l}</span>
            {field('Par défaut', num(c.durations[k].default, v => setDur(k, 'default', v)))}
            {field('Minimum', num(c.durations[k].min, v => setDur(k, 'min', v)))}
            {field('Maximum', num(c.durations[k].max, v => setDur(k, 'max', v)))}
            {field('Par tranche de', num(c.durations[k].step, v => setDur(k, 'step', v)))}
          </div>
        ))}
      </div>

      <div style={card}>
        <h3 style={h3}>Page de prise de RDV (portail.simpleip.tel/rdv)</h3>
        <p style={note}>Le client choisit le technicien, puis une ou plusieurs plages qui se suivent (le « pas entre deux plages » ci-dessus, 30 min par défaut), puis le type (appel, assistance à distance, rendez-vous sur place) et ses coordonnées. Les heures libres tiennent compte de la marge de chaque technicien (Employés → Agenda).</p>
        <div style={row}>
          {field('« Aucune disponibilité » pendant (mois)', <input type="number" step="0.1" value={c.demo_months} onChange={e => set('demo_months', e.target.value)} style={{ width: 80 }} />)}
        </div>
        <div className="form-group" style={{ marginTop: 14, marginBottom: 0 }}>
          <label>Techniciens affichés, jamais disponibles (un nom par ligne)</label>
          <textarea rows={3} value={(c.demo_techs || []).join('\n')} onChange={e => set('demo_techs', e.target.value.split('\n'))} style={{ maxWidth: 360 }} />
          <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>Choisis par le client : « Aucune disponibilité avant le » aujourd'hui + le nombre de mois ci-dessus. Vide = aucun.</div>
        </div>
        <div className="form-group" style={{ marginTop: 14, marginBottom: 0 }}>
          <label>Message au client qui accepte l'urgence</label>
          <textarea rows={3} value={c.urgent_notice || ''} onChange={e => set('urgent_notice', e.target.value)} style={{ maxWidth: 560 }} />
          <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>Affiché en rouge dès que le client répond Oui à l'avertissement d'urgence, jusqu'à la confirmation. Vide = aucun message.</div>
        </div>
      </div>

      <div style={card}>
        <h3 style={h3}>Plage proposée par Zéko</h3>
        <p style={note}>Quand un client demande de déplacer un RDV vers une plage qui n'est pas libre, Zéko cherche la prochaine plage libre avec ces règles (réponse au client : Administration → Zéko). La marge ci-dessous sert quand le RDV n'a pas de technicien ; sinon c'est celle du technicien (Employés → Agenda).</p>
        <div style={row}>
          {field('Libre avant, par défaut (min)', num(c.zeko_buffer_before, v => set('zeko_buffer_before', v)))}
          {field('Libre après, par défaut (min)', num(c.zeko_buffer_after, v => set('zeko_buffer_after', v)))}
        </div>
        <div style={{ display: 'flex', gap: 18, alignItems: 'center', marginTop: 14, flexWrap: 'wrap', fontSize: 14 }}>
          <label style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input type="radio" checked={c.zeko_same_duration} onChange={() => set('zeko_same_duration', true)} /> Même durée que le RDV
          </label>
          <label style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input type="radio" checked={!c.zeko_same_duration} onChange={() => set('zeko_same_duration', false)} /> Durée fixe :
          </label>
          {!c.zeko_same_duration && <>{num(c.zeko_fixed_duration, v => set('zeko_fixed_duration', v))}<span style={{ fontSize: 13, color: 'var(--c-muted)' }}>min</span></>}
        </div>
      </div>

      <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
        <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : 'Enregistrer'}</button>
        <button className="btn-secondary" onClick={() => { setC(p => ({ ...p.defaults, defaults: p.defaults })); setMsg('Valeurs d\'origine remises : « Enregistrer » pour les garder') }}>Valeurs d'origine</button>
        {msg && <span style={{ fontSize: 13, color: msg === 'Enregistré' ? '#059669' : msg.startsWith('Valeurs') ? 'var(--c-muted)' : '#DC2626' }}>{msg}</span>}
      </div>
    </div>
  )
}

// ── Tickets (TASK-015.12) ────────────────────────────────────────────────────

// Configuration generale (2026-10-16, Philippe : « on a des options générales pour ticket aussi, on pourrait les
// rassembler dans un onglet config générale ») -- factures : conditions de paiement
// Configuration generale (2026-10-16, Philippe) : tous les reglages generaux au meme endroit, en sous-onglets
const CONFIG_TABS = [['general', 'Général'], ['factures', 'Factures'], ['paiements', 'Méthodes de paiement'], ['tickets', 'Tickets'], ['pastilles', 'Pastilles'], ['specialisations', 'Spécialisations'], ['audio', 'Appareils audio'], ['agenda', 'Agenda'], ['notifications', 'Notifications'], ['securite', 'Sécurité']]
function ConfigPanel({ initial }) {
  const [sub, setSub] = useState(CONFIG_TABS.some(([k]) => k === initial) ? initial : 'general')
  return (
    <div>
      <div className="filter-tabs" style={{ marginBottom: 18, flexWrap: 'wrap' }}>
        {CONFIG_TABS.map(([k, l]) => <button key={k} className={`filter-tab${sub === k ? ' active' : ''}`} onClick={() => setSub(k)}>{l}</button>)}
      </div>
      {sub === 'general' && <CompanySettingsPanel only="general" />}
      {sub === 'factures' && <><InvoiceSettingsPanel /><div style={{ height: 24 }} /><CompanySettingsPanel only="factures" /></>}
      {sub === 'paiements' && <PaymentMethodsPanel />}
      {sub === 'tickets' && <TicketsSettingsPanel />}
      {sub === 'pastilles' && <PastillesPanel />}
      {sub === 'specialisations' && <SpecialtiesPanel />}
      {sub === 'audio' && <AudioDevicesPanel />}
      {sub === 'agenda' && <AgendaSettingsPanel />}
      {sub === 'notifications' && <><NotificationsSettingsPanel /><div style={{ height: 24 }} /><AlertsSettingsPanel /></>}
      {sub === 'securite' && <><LoginSecurityPanel />
        <div style={{ height: 28 }} />
        <LoginSecurityPanel url="/v1/portal/login-security" title="Portail client : mauvais mots de passe"
          note={<>Mêmes paliers, réglés à part pour les accès des clients au portail. Durée 0 : l'accès reste bloqué jusqu'au déblocage,
            par Simple IP (fiche du contact → accès portail → Débloquer) ou par le gestionnaire du client s'il a la permission
            « Débloquer les accès de sa compagnie ». Une connexion réussie remet tout à zéro.</>} /></>}
    </div>
  )
}

// Blocage après des mauvais mots de passe (TASK-001.1) : paliers réglables ; durée 0 = débloqué par un administrateur
// TASK-001.2 : le même panneau pour le portail client (paliers réglés à part, url = /v1/portal/login-security)
function LoginSecurityPanel({ url = '/v1/admin/login-security', title = 'Mauvais mots de passe', note }) {
  const [steps, setSteps] = useState(null)
  const [msg, setMsg] = useState('')
  useEffect(() => { api.get(url).then(r => setSteps(r.data.steps)).catch(e => setMsg(e.response?.data?.detail || 'Accès refusé')) }, [url])
  if (!steps) return msg ? <div className="adm-error">{msg}</div> : <div className="loading">Chargement...</div>
  const set = (i, k, v) => setSteps(p => p.map((st, j) => j === i ? { ...st, [k]: v } : st))
  async function save() {
    setMsg('')
    try { setSteps((await api.put(url, { steps })).data.steps); setMsg('Enregistré') }
    catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }
  const input = { width: 70, border: '1px solid var(--c-border-strong)', borderRadius: 4, padding: '4px 6px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)' }
  return (
    <div style={{ maxWidth: 680 }}>
      <div className="ifield-section-title">{title}</div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13 }}>
        {note || <>Après le nombre d'essais ratés d'un palier, le compte est bloqué pour la durée indiquée, puis le palier suivant
        s'applique. Durée 0 : le compte reste bloqué jusqu'à ce qu'un administrateur le débloque (Administration →
        Utilisateurs). Une connexion réussie remet tout à zéro. Pendant un blocage, même le bon mot de passe est refusé.</>}
      </p>
      {steps.map((st, i) => (
        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '8px 0', flexWrap: 'wrap' }}>
          <b style={{ width: 80 }}>Palier {i + 1}</b>
          <input type="number" min={1} max={20} value={st.attempts} onChange={e => set(i, 'attempts', e.target.value)} style={input} /> essais ratés →
          <input type="number" min={0} value={st.minutes} onChange={e => set(i, 'minutes', e.target.value)} style={input} /> minutes
          {Number(st.minutes) === 0 && <span style={{ color: '#DC2626', fontSize: 13 }}>(bloqué jusqu'au déblocage)</span>}
          {steps.length > 1 && <button className="adm-del-btn" onClick={() => setSteps(p => p.filter((_, j) => j !== i))} title="Retirer ce palier">✕</button>}
        </div>
      ))}
      <div style={{ display: 'flex', gap: 8, marginTop: 12, alignItems: 'center' }}>
        <button className="btn-secondary" onClick={() => setSteps(p => [...p, { attempts: 3, minutes: 0 }])}>+ Palier</button>
        <button className="btn-primary" onClick={save}>Enregistrer</button>
        {msg && <span style={{ fontSize: 13, color: msg === 'Enregistré' ? '#059669' : '#DC2626' }}>{msg}</span>}
      </div>
    </div>
  )
}

// Alertes (TASK-047.12) : un service tombe ou une sauvegarde échoue -> cloche + courriel + Slack + texto (TASK-047.20)
function AlertsSettingsPanel() {
  const [c, setC] = useState(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const load = () => api.get('/v1/settings/alerts').then(r => setC({ ...r.data, emails: (r.data.emails || []).join(', '), sms_numbers: (r.data.sms_numbers || []).join(', ') }))
  useEffect(() => { load() }, [])
  if (!c) return null
  const set = (k, v) => { setC(p => ({ ...p, [k]: v })); setMsg('') }
  const body = () => ({ enabled: c.enabled, checks: c.checks, backup_max_hours: Number(c.backup_max_hours), disk_min_pct: Number(c.disk_min_pct),
                        emails: c.emails, slack_webhook: c.slack_webhook, sms_numbers: c.sms_numbers })
  async function save() {
    setBusy(true); setMsg('')
    try { await api.put('/v1/settings/alerts', body()); await load(); setMsg('Enregistré') }
    catch (e) { setMsg(e.response?.data?.detail || 'Refusé') } finally { setBusy(false) }
  }
  async function test() {
    setBusy(true); setMsg('')
    try { await api.put('/v1/settings/alerts', body()); const r = await api.post('/v1/settings/alerts/test'); await load(); setMsg('Essai : ' + r.data.sent.join(' ; ')) }
    catch (e) { setMsg(e.response?.data?.detail || 'Refusé') } finally { setBusy(false) }
  }
  const card = { background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 24 }
  const input = { border: '1px solid var(--c-border-strong)', borderRadius: 4, padding: '4px 8px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)' }
  return (
    <div style={card}>
      <h3 style={{ fontSize: 15, fontWeight: 700, color: 'var(--c-text)', margin: '0 0 6px' }}>Alertes : service en panne, sauvegarde ratée</h3>
      <p style={{ fontSize: 13, color: 'var(--c-muted)', margin: '0 0 14px' }}>
        Vérifié toutes les 2 minutes. Une panne = 2 vérifications ratées de suite ; une seule alerte par panne (cloche, courriel, Slack, texto), puis un avis quand c'est rétabli.
        Textos : réglés dans Administration → Intégrations.
      </p>
      <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 14, marginBottom: 10 }}>
        <input type="checkbox" checked={!!c.enabled} onChange={e => set('enabled', e.target.checked)} /> Alertes activées
      </label>
      {Object.entries(c.labels || {}).map(([k, l]) => {
        const st = (c.state || {})[k]
        return (
          <label key={k} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 14, marginBottom: 6, marginLeft: 22 }}>
            <input type="checkbox" checked={!!c.checks[k]} onChange={e => set('checks', { ...c.checks, [k]: e.target.checked })} /> {l}
            {st && <span style={{ fontSize: 12, color: st.ok ? '#059669' : '#DC2626' }}>— {st.ok ? 'OK' : 'EN PANNE'} : {st.detail}</span>}
          </label>
        )
      })}
      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', margin: '10px 0', fontSize: 14 }}>
        <label>Sauvegarde réussie depuis moins de <input type="number" min={1} value={c.backup_max_hours} onChange={e => set('backup_max_hours', e.target.value)} style={{ ...input, width: 70 }} /> h</label>
        <label>Alerte sous <input type="number" min={1} max={50} value={c.disk_min_pct} onChange={e => set('disk_min_pct', e.target.value)} style={{ ...input, width: 60 }} /> % d'espace disque libre</label>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: '170px 1fr', gap: 8, alignItems: 'center', fontSize: 14, maxWidth: 760 }}>
        <span>Courriels</span><input value={c.emails} onChange={e => set('emails', e.target.value)} placeholder="ex. philippe@simpleip.tel, autre@exemple.com" style={input} />
        <span>Webhook Slack</span><input value={c.slack_webhook} onChange={e => set('slack_webhook', e.target.value)} placeholder="https://hooks.slack.com/services/…" style={input} />
        <span>Textos (cellulaires)</span><input value={c.sms_numbers} onChange={e => set('sms_numbers', e.target.value)} placeholder="ex. 514 555-1234, 450 555-9876" style={input} />
      </div>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 14, flexWrap: 'wrap' }}>
        <button className="btn-primary" onClick={save} disabled={busy}>Enregistrer</button>
        <button className="btn-secondary" onClick={test} disabled={busy} title="Enregistre, envoie un essai aux canaux réglés et refait les vérifications">Envoyer un essai</button>
        {msg && <span style={{ fontSize: 13, color: msg === 'Enregistré' || msg.startsWith('Essai') ? '#059669' : '#DC2626' }}>{msg}</span>}
      </div>
    </div>
  )
}

// Cloche (TASK-047.6) : tout est réglable (Philippe : « j'aime quand tout est modifiable, je pense à si quelqu'un achète
// le programme et qu'il n'a pas les mêmes goûts que moi »)
function NotificationsSettingsPanel() {
  const [c, setC] = useState(null)
  const [msg, setMsg] = useState('')
  const [saving, setSaving] = useState(false)
  const [perm, setPerm] = useState(typeof Notification === 'undefined' ? 'indisponible' : Notification.permission)
  useEffect(() => { api.get('/v1/settings/notifications').then(r => setC(r.data)) }, [])
  if (!c) return null
  const set = (k, v) => { setC(p => ({ ...p, [k]: v })); setMsg('') }
  async function save() {
    setSaving(true); setMsg('')
    try {
      const r = await api.put('/v1/settings/notifications', { ...c, bank_days: Number(c.bank_days), mail_review_days: Number(c.mail_review_days) })
      setC(p => ({ ...r.data, defaults: p.defaults, ticket_status_labels: p.ticket_status_labels })); setMsg('Enregistré')
    } catch (e) { setMsg(e.response?.data?.detail || 'Refusé') } finally { setSaving(false) }
  }
  async function askPerm() {
    if (typeof Notification === 'undefined') return
    try { setPerm(await Notification.requestPermission()) } catch { /* refusé */ }
  }
  const card = { background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 24, marginBottom: 20 }
  const h3 = { fontSize: 15, fontWeight: 700, color: 'var(--c-text)', margin: '0 0 6px' }
  const note = { fontSize: 13, color: 'var(--c-muted)', margin: '0 0 14px' }
  const check = (k, label) => (
    <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 14, marginBottom: 8 }}>
      <input type="checkbox" checked={!!c[k]} onChange={e => set(k, e.target.checked)} /> {label}
    </label>)
  const statuses = Object.entries(c.ticket_status_labels || {})
  return (
    <div>
      <div style={card}>
        <h3 style={h3}>Cloche (à côté de Zéko)</h3>
        <p style={note}>La cloche montre ce qui reste à régler et lit toujours l'état réel : un courriel lu (dans ERPCRM ou ailleurs), une facture payée ou ignorée, un ticket fini ou un relevé importé en sortent d'eux-mêmes. Chaque personne ne voit que les sections permises par ses privilèges.</p>
        {check('mail', 'Courriels non lus (toutes les boîtes que la personne voit)')}
        {check('mail_review', 'Courriels à vérifier : classés par Zéko, contacts créés à partir d\'un courriel, courriels à classer')}
        {c.mail_review && <div style={{ margin: '0 0 12px 26px', fontSize: 13 }}>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            Courriels à classer reçus depuis <input type="number" min={1} max={365} value={c.mail_review_days} onChange={e => set('mail_review_days', e.target.value)} style={{ width: 70 }} /> jours
          </label>
          <div style={{ color: 'var(--c-muted)', marginTop: 4 }}>« C'est bon », « Changer », une règle ou un classement à la main les sortent de la cloche. « Revoir avec Zéko » : il regarde les courriels avec toi et propose des règles.</div>
        </div>}
        {check('invoices', 'Factures en retard (sauf celles « ignorées dans la cloche » sur la facture)')}
        {check('tickets', 'Tickets pas finis')}
        {c.tickets && <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', margin: '0 0 12px 26px' }}>
          {statuses.map(([k, l]) => (
            <label key={k} style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 13 }}>
              <input type="checkbox" checked={c.ticket_statuses.includes(k)}
                onChange={e => set('ticket_statuses', e.target.checked ? [...c.ticket_statuses, k] : c.ticket_statuses.filter(x => x !== k))} /> {l}
            </label>))}
        </div>}
        {check('bank', 'Relevé bancaire à importer')}
        {c.bank && <div style={{ margin: '0 0 12px 26px', fontSize: 13 }}>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            Rappel <input type="number" min={1} max={90} value={c.bank_days} onChange={e => set('bank_days', e.target.value)} style={{ width: 70 }} /> jours après le dernier import de chaque compte
          </label>
          <div style={{ color: 'var(--c-muted)', marginTop: 4 }}>Si ce jour est fermé selon les heures d'ouverture (Configuration → Agenda) ou férié, le rappel arrive le dernier jour ouvert d'avant. Importer un relevé fait repartir le décompte.</div>
        </div>}
      </div>
      <div style={card}>
        <h3 style={h3}>Notification du navigateur</h3>
        <p style={note}>En plus de la cloche, une petite fenêtre dans le coin de l'écran quand de nouveaux courriels arrivent (ERPCRM ouvert dans un onglet). Autorisation du navigateur : {perm === 'granted' ? 'accordée' : perm === 'denied' ? 'refusée (à changer dans le navigateur)' : perm === 'indisponible' ? 'non disponible ici' : 'pas encore demandée'}.</p>
        {check('browser', 'Activer la notification du navigateur')}
        {c.browser && perm === 'default' && <button className="btn-secondary" onClick={askPerm}>Autoriser dans ce navigateur</button>}
      </div>
      <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
        <button className="btn-primary" onClick={save} disabled={saving}>{saving ? 'Enregistrement…' : 'Enregistrer'}</button>
        {msg && <span style={{ fontSize: 13, color: msg === 'Enregistré' ? 'var(--c-on-green, #16a34a)' : '#DC2626' }}>{msg}</span>}
      </div>
    </div>
  )
}

function InvoiceSettingsPanel() {
  const [days, setDays] = useState('')
  const [saved, setSaved] = useState(false)
  const [saving, setSaving] = useState(false)
  useEffect(() => { api.get('/v1/settings').then(r => setDays(String(r.data.payment_terms_days))) }, [])
  async function save() {
    setSaving(true); setSaved(false)
    try { await api.put('/v1/settings', { payment_terms_days: parseInt(days) }); setSaved(true) } finally { setSaving(false) }
  }
  return (
    <div>
      <div className="adm-panel-header"><span className="adm-count">Factures</span></div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Conditions de paiement de toutes les factures, périodiques comprises : la facture est due ce nombre de jours après sa date. S'applique aux nouvelles factures ; celles déjà émises gardent leur échéance.
      </p>
      <div className="form-group" style={{ maxWidth: 260 }}>
        <label>Conditions de paiement (jours net)</label>
        <input type="number" min="0" max="365" value={days} onChange={e => { setDays(e.target.value); setSaved(false) }} />
      </div>
      <button className="btn-primary" onClick={save} disabled={saving || days === ''}>{saving ? '...' : saved ? '✓ Enregistré' : 'Enregistrer'}</button>
    </div>
  )
}

// Rappels de chrono de ticket actif (TASK-006.5, 2026-10-17 ; remplace le seuil de confirmation du temps)
function TicketsSettingsPanel() {
  const [f, setF] = useState(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [perm, setPerm] = useState(notificationState())

  useEffect(() => {
    api.get('/v1/settings').then(r => setF({
      minutes: String(r.data.ticket_reminder_minutes), sound: r.data.ticket_reminder_sound,
      volume: r.data.ticket_reminder_volume, visual: r.data.ticket_reminder_visual,
      support: String(r.data.support_minutes_per_service ?? 5),
    }))
  }, [])
  const set = (k, v) => { setF(x => ({ ...x, [k]: v })); setSaved(false) }

  async function save() {
    setSaving(true); setSaved(false)
    try {
      await api.put('/v1/settings', {
        ticket_reminder_minutes: parseInt(f.minutes) || 0, ticket_reminder_sound: f.sound,
        ticket_reminder_volume: f.volume, ticket_reminder_visual: f.visual,
        support_minutes_per_service: parseInt(f.support) || 0,
      })
      window.dispatchEvent(new Event('erpcrm-settings'))
      setSaved(true)
    } finally { setSaving(false) }
  }

  if (!f) return <div className="loading">Chargement...</div>
  const row = { display: 'flex', alignItems: 'center', gap: 10, fontSize: 14, marginBottom: 14 }
  return (
    <div>
      <div className="adm-panel-header"><span className="adm-count">Rappels de chrono actif</span></div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Tant qu'un chrono de ticket tourne, un rappel « Ticket #… — client — actif depuis X h Y » revient à cet intervalle. Le rappel n'arrête jamais le chrono.
        Sans écran ERPCRM ouvert depuis 5 minutes (navigateur fermé), les chronos se mettent en pause à l'heure de la dernière présence.
      </p>
      <div style={row}>
        <span style={{ minWidth: 150 }}>Rappel toutes les</span>
        <input type="number" min="0" value={f.minutes} onChange={e => set('minutes', e.target.value)} style={{ width: 90 }} />
        <span>minutes</span>
        <span style={{ color: 'var(--c-faint)', fontSize: 12 }}>0 = aucun rappel</span>
      </div>
      <div style={row}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 150, cursor: 'pointer' }}>
          <input type="checkbox" checked={f.sound} onChange={e => set('sound', e.target.checked)} /> Son
        </label>
        <input type="range" min="0" max="100" value={f.volume} disabled={!f.sound} onChange={e => set('volume', parseInt(e.target.value))} style={{ width: 180 }} />
        <span style={{ width: 40 }}>{f.volume} %</span>
        <button className="btn-secondary" style={{ fontSize: 12 }} disabled={!f.sound} onClick={() => playReminder(f.volume)}>Écouter</button>
      </div>
      <div style={row}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 150, cursor: 'pointer' }}>
          <input type="checkbox" checked={f.visual} onChange={e => set('visual', e.target.checked)} /> Notification
        </label>
        <span style={{ fontSize: 13, color: 'var(--c-muted)' }}>
          {perm === 'granted' ? 'Autorisée dans ce navigateur' : perm === 'denied' ? 'Refusée dans ce navigateur (à changer dans les réglages du navigateur)' : perm === 'indisponible' ? 'Non disponible dans ce navigateur' : 'Pas encore autorisée'}
        </span>
        {perm === 'default' && <button className="btn-secondary" style={{ fontSize: 12 }} onClick={async () => setPerm(await askNotificationPermission())}>Autoriser</button>}
        {perm === 'granted' && <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => showNotification('Ticket #ESSAI — Simple IP', 'Chrono actif depuis 30 min')}>Essayer</button>}
      </div>
      <div className="adm-panel-header" style={{ marginTop: 8 }}><span className="adm-count">Minutes de support incluses</span></div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 12 }}>
        Chaque unité d'un service coché « donne des minutes de support » (Catalogue) sur la facture récurrente d'un client donne ce nombre de minutes chaque mois,
        à partir du jour de sa facturation. Les tickets facturables les prennent en premier, avant l'arrondi. Rapport : menu Rapports.
      </p>
      <div style={row}>
        <span style={{ minWidth: 150 }}>Minutes par service</span>
        <input type="number" min="0" value={f.support} onChange={e => set('support', e.target.value)} style={{ width: 90 }} />
        <span>minutes par mois</span>
        <span style={{ color: 'var(--c-faint)', fontSize: 12 }}>0 = aucune</span>
      </div>
      <p style={{ color: 'var(--c-faint)', fontSize: 12, marginBottom: 16 }}>Le message apparaît aussi dans l'écran ERPCRM. Le son ne joue qu'après un premier clic dans la page (règle des navigateurs).</p>
      <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : saved ? '✓ Enregistré' : 'Enregistrer'}</button>
    </div>
  )
}

// ── Intégrations ──────────────────────────────────────────────────────────────

// Options du logiciel qu'un acheteur peut ne pas vouloir (2026-10-08, Philippe : « si un utilisateur ne la veut pas,
// inutile de l'achaler avec ces options »). Échanges (troc), décoché par défaut : décoché, l'onglet Échanges des
// compagnies, la marque « À régler en troc » des factures et le mode de paiement Troc disparaissent.
function OptionsPanel() {
  const [barter, setBarter] = useState(null)
  const [saving, setSaving] = useState(false)
  useEffect(() => { api.get('/v1/settings').then(r => setBarter(!!r.data.barter_enabled)) }, [])

  async function toggle(on) {
    if (!on && !await askConfirm("Retirer les options d'échange (troc) ? L'onglet Échanges des compagnies, la marque « À régler en troc » des factures et le mode de paiement Troc disparaîtront. Les échanges déjà enregistrés continuent de s'appliquer (une entente reste une entente) : ils sont seulement cachés.")) return
    setSaving(true)
    try {
      const r = await api.put('/v1/settings', { barter_enabled: on })
      setBarter(!!r.data.barter_enabled)
      invalidateFeatures()
    } finally { setSaving(false) }
  }

  if (barter === null) return null
  return (
    <div style={{ marginBottom: 28 }}>
      <div className="adm-panel-header">
        <span className="adm-count">Options</span>
      </div>
      <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start', fontSize: 14, cursor: 'pointer' }}>
        <input type="checkbox" checked={barter} disabled={saving} onChange={e => toggle(e.target.checked)} style={{ marginTop: 3 }} />
        <span>
          <strong>Échanges (troc)</strong>
          <span style={{ display: 'block', color: 'var(--c-muted)', fontSize: 13, marginTop: 2 }}>
            Un client vous donne un bien ou un service au lieu de payer : la valeur paie ses factures ouvertes puis ses mois de service. Ajoute l'onglet Échanges aux compagnies, la marque « À régler en troc » aux factures et le mode de paiement Troc.
          </span>
        </span>
      </label>
    </div>
  )
}

const GOOGLE_CALLBACK_MESSAGES = {
  connected: { text: '✓ Google Calendar connecté avec succès.', color: '#059669' },
  error: { text: "La connexion Google a été refusée ou annulée.", color: '#DC2626' },
  csrf: { text: "Échec de vérification de sécurité, veuillez réessayer.", color: '#DC2626' },
  no_refresh_token: { text: "Google n'a pas retourné de jeton — réessayez (déconnectez d'abord l'accès existant dans les paramètres de votre compte Google si le problème persiste).", color: '#DC2626' },
}

// Zéko, l'IA unique d'ERPCRM (TASK-006.5 étape 2) : un seul réglage pour la conversation ET les tâches de fond
// (dépôts bancaires, reçus, Interac, signatures) ; journal de chaque appel.
const ZEKO_PURPOSES = { ia_externe: 'IA externe', conversation: 'Conversation', depot_bancaire: 'Dépôt bancaire', recu: 'Reçu', interac: 'Interac', signature: 'Signature de courriel' }
// Ce que Zéko a appris (TASK-006.5 étape 3) : retenu seulement après un « oui » ; modifiable, désactivable, supprimable
function ZekoRulesPanel() {
  const [rules, setRules] = useState(null)
  const [edit, setEdit] = useState(null)
  const load = () => api.get('/v1/zeko/rules').then(r => setRules(r.data)).catch(() => setRules([]))
  useEffect(() => { load() }, [])
  async function save(r, fields) { await api.put(`/v1/zeko/rules/${r.id}`, fields); setEdit(null); load() }
  async function remove(r) { if (await askConfirm('Faire oublier ceci à Zéko ?')) { await api.delete(`/v1/zeko/rules/${r.id}`); load() } }
  if (!rules) return null
  return (
    <div>
      <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 6, color: 'var(--c-text)' }}>Ce que Zéko a appris</div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 10 }}>
        Zéko ne retient quelque chose qu'après votre « oui » dans une conversation. Ce qui est ici sert à l'aider les prochaines fois (ex. comment un client avise de ses paiements).
      </p>
      {rules.length === 0 && <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Rien d'appris pour l'instant.</div>}
      {rules.map(r => (
        <div key={r.id} style={{ border: '1px solid var(--c-border)', borderRadius: 8, padding: '8px 12px', marginBottom: 8, opacity: r.is_active ? 1 : 0.55 }}>
          <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 4 }}>
            {r.company_name || 'Général'}{r.sender_email ? ` · ${r.sender_email}` : ''} · {new Date(r.created_at).toLocaleDateString('fr-CA')}{r.created_by ? ` · confirmé par ${r.created_by}` : ''}
          </div>
          {edit?.id === r.id
            ? <div className="form-group" style={{ marginBottom: 0 }}>
                <textarea rows={3} value={edit.text} onChange={e => setEdit({ ...edit, text: e.target.value })} style={{ width: '100%' }} />
                <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
                  <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setEdit(null)}>Annuler</button>
                  <button className="btn-primary" style={{ fontSize: 12 }} onClick={() => save(r, { description: edit.text })}>Enregistrer</button>
                </div>
              </div>
            : <div style={{ fontSize: 14, color: 'var(--c-text)', whiteSpace: 'pre-wrap' }}>{r.description}</div>}
          {edit?.id !== r.id && (
            <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
              <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setEdit({ id: r.id, text: r.description })}>Modifier</button>
              <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => save(r, { is_active: !r.is_active })}>{r.is_active ? 'Mettre de côté' : 'Réactiver'}</button>
              <button className="btn-secondary" style={{ fontSize: 12, color: '#DC2626' }} onClick={() => remove(r)}>Oublier</button>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

// IA externe d'appoint de Zéko (TASK-006.5 étape 4) : un seul branchement, fournisseur au choix. Zéko local reste le chef :
// il ne lui envoie que des questions techniques, expurgées (noms, coordonnées, IP retirés) ; tout est gardé au journal.
const EXT_NOTES = {
  gemini: { key: 'https://aistudio.google.com/apikey', note: "Version gratuite : Google se sert de ce qui est envoyé pour améliorer ses produits et des employés peuvent le lire (d'où l'expurgation). Version payante : rien n'est réutilisé." },
  deepseek: { key: 'https://platform.deepseek.com/api_keys', note: 'Payant (très bon marché). Serveurs en Chine.' },
  mistral: { key: 'https://console.mistral.ai/api-keys', note: 'Entreprise française.' },
  openai: { key: 'https://platform.openai.com/api-keys', note: 'Payant.' },
  autre: { key: null, note: "Tout service compatible avec le format OpenAI : indiquer son adresse." },
}
function ExternalAiPanel() {
  const [f, setF] = useState(null)
  const [providers, setProviders] = useState([])
  const [models, setModels] = useState([])
  const [key, setKey] = useState('')
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const fromSettings = d => ({ enabled: d.zeko_ext_enabled, provider: d.zeko_ext_provider, url: d.zeko_ext_url, model: d.zeko_ext_model, keySet: d.zeko_ext_key_set })
  async function loadModels() {
    try { setModels((await api.get('/v1/zeko/external/models')).data) } catch { setModels([]) }
  }
  useEffect(() => {
    api.get('/v1/settings').then(r => { setF(fromSettings(r.data)); if (r.data.zeko_ext_key_set) loadModels() })
    api.get('/v1/zeko/external/providers').then(r => setProviders(r.data))
  }, [])
  async function save(extra = {}) {
    setBusy(true); setMsg(null)
    try {
      const body = { zeko_ext_enabled: f.enabled, zeko_ext_provider: f.provider, zeko_ext_model: f.model, zeko_ext_url: f.provider === 'autre' ? f.url : '', ...extra }
      if (key.trim()) body.zeko_ext_key = key.trim()
      const r = await api.put('/v1/settings', body)
      setF(fromSettings(r.data)); setKey('')
      if (r.data.zeko_ext_key_set) loadModels()
      setMsg({ ok: true, text: '✓ Enregistré' })
    } catch (e) { setMsg({ ok: false, text: e.response?.data?.detail || 'Erreur' }) } finally { setBusy(false) }
  }
  async function test() {
    setBusy(true); setMsg(null)
    try {
      const r = await api.post('/v1/zeko/external/test')
      setMsg({ ok: true, text: `✓ Répond en ${r.data.secondes} s : « ${r.data.reponse} »` })
    } catch (e) { setMsg({ ok: false, text: e.response?.data?.detail || 'Erreur' }) } finally { setBusy(false) }
  }
  if (!f) return null
  const note = EXT_NOTES[f.provider] || EXT_NOTES.autre
  const row = { display: 'flex', alignItems: 'center', gap: 10, fontSize: 14, marginBottom: 12, flexWrap: 'wrap' }
  return (
    <div style={{ marginTop: 22, paddingTop: 16, borderTop: '1px solid var(--c-border)' }}>
      <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 6, color: 'var(--c-text)' }}>IA externe d'appoint</div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 12 }}>
        Zéko peut demander l'avis d'une IA plus puissante pour une question technique. Avant l'envoi, il retire les noms des clients et des personnes, les courriels, téléphones, adresses, codes postaux, IP et MAC.
        Ce qui part et ce qui revient est gardé au journal. Si elle est en panne ou hors quota, Zéko continue seul.
      </p>
      <label style={{ ...row, cursor: 'pointer' }}><input type="checkbox" checked={f.enabled} onChange={e => setF(x => ({ ...x, enabled: e.target.checked }))} /> Utiliser une IA externe</label>
      <div style={row}><span style={{ minWidth: 170 }}>Fournisseur</span>
        <select value={f.provider} onChange={e => { setF(x => ({ ...x, provider: e.target.value, model: '', url: '' })); setModels([]) }} style={{ minWidth: 220 }}>
          {providers.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
        </select>
        <span style={{ fontSize: 12, color: 'var(--c-muted)', maxWidth: 640 }}>{note.note}</span>
      </div>
      {f.provider === 'autre' && (
        <div style={row}><span style={{ minWidth: 170 }}>Adresse</span><input value={f.url} onChange={e => setF(x => ({ ...x, url: e.target.value }))} placeholder="https://…/v1" style={{ width: 340 }} /></div>
      )}
      <div style={row}><span style={{ minWidth: 170 }}>Clé d'accès</span>
        <input type="password" value={key} onChange={e => setKey(e.target.value)} autoComplete="new-password"
          placeholder={f.keySet ? 'Clé enregistrée — laisser vide pour la garder' : 'Coller la clé ici'} style={{ width: 340 }} />
        {note.key && <a href={note.key} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>Obtenir une clé</a>}
        {f.keySet && <button className="btn-secondary" style={{ fontSize: 12 }} disabled={busy} onClick={async () => { if (await askConfirm("Effacer la clé enregistrée ?")) save({ zeko_ext_key: '-', zeko_ext_enabled: false }) }}>Effacer la clé</button>}
      </div>
      <div style={row}><span style={{ minWidth: 170 }}>Modèle</span>
        {models.length > 0
          ? <select value={f.model} onChange={e => setF(x => ({ ...x, model: e.target.value }))} style={{ minWidth: 260 }}>
              {!models.includes(f.model) && <option value={f.model}>{f.model || '—'}</option>}
              {models.map(m => <option key={m} value={m}>{m}</option>)}
            </select>
          : <input value={f.model} onChange={e => setF(x => ({ ...x, model: e.target.value }))} placeholder="(modèle conseillé par défaut)" style={{ width: 260 }} />}
      </div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <button className="btn-primary" disabled={busy} onClick={() => save()}>{busy ? '...' : 'Enregistrer'}</button>
        <button className="btn-secondary" disabled={busy || !f.keySet} onClick={test}>Essayer</button>
        {msg && <span style={{ fontSize: 13, color: msg.ok ? '#059669' : '#DC2626' }}>{msg.text}</span>}
      </div>
    </div>
  )
}

// Onglet Zeko (2026-10-22, Philippe : « dans admin j'aimerais un onglet Zéko, entre autres avec les associations de
// paiement, les règles qu'il a ») : reglages, ce qu'il a appris, regles de la banque, propositions de paiement.
const ZEKO_TABS = [['reglages', 'Réglages'], ['appris', 'Ce que Zéko a appris'], ['regles-courriels', 'Règles des courriels'], ['regles-banque', 'Règles de la banque'], ['propositions', 'Propositions de paiement']]
function ZekoAdmin({ initial }) {
  const [sub, setSub] = useState(ZEKO_TABS.some(([k]) => k === initial) ? initial : 'reglages')
  return (
    <div>
      <div className="filter-tabs" style={{ marginBottom: 16, flexWrap: 'wrap' }}>
        {ZEKO_TABS.map(([k, l]) => <button key={k} className={`filter-tab${sub === k ? ' active' : ''}`} onClick={() => setSub(k)}>{l}</button>)}
      </div>
      {sub === 'reglages' && <><ZekoClientRepliesSection /><ZekoSettingsPanel /></>}
      {sub === 'appris' && <ZekoRulesPanel />}
      {sub === 'regles-courriels' && <MailRulesPanel />}
      {sub === 'regles-banque' && <BankRulesPanel />}
      {sub === 'propositions' && <ZekoProposals />}
    </div>
  )
}

// Reponses de Zeko aux clients (TASK-026.9) : comme les frais de retard, eteint au depart. Allume, Zeko prepare un
// courriel au client quand un RDV demande n'est pas libre (envoye seulement apres ton clic) ; eteint, il te montre
// seulement la prochaine plage libre. Un client peut refuser (case de sa fiche ou lien au bas du courriel).
function ZekoClientRepliesSection() {
  const [on, setOn] = useState(null)
  const [msg, setMsg] = useState('')
  useEffect(() => { api.get('/v1/settings').then(r => setOn(!!r.data.zeko_client_replies_enabled)) }, [])
  async function set(v) {
    setMsg('')
    if (v && !await askConfirm('Allumer les réponses de Zéko aux clients ? Quand un client demande une plage de RDV qui n\'est pas libre, Zéko préparera un courriel signé « Zéko, l\'IA de Simple IP » (envoyé seulement après ton clic « Envoyer au client »).')) return
    try { await api.put('/v1/settings', { zeko_client_replies_enabled: v }); setOn(v); setMsg('Enregistré') }
    catch (e) { setMsg(e.response?.data?.detail || 'Refusé') }
  }
  if (on === null) return null
  return (
    <div style={{ background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 24, marginBottom: 20 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 8 }}>
        <h3 style={{ fontSize: 15, fontWeight: 700, color: 'var(--c-text)', margin: 0 }}>Réponses de Zéko aux clients</h3>
        <span style={{ fontSize: 13, fontWeight: 600, color: on ? '#059669' : 'var(--c-on-amber)' }}>
          {on ? 'Allumé' : 'Éteint — Zéko n\'écrit à aucun client'}
        </span>
      </div>
      <p style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 16 }}>
        Quand un client demande de déplacer un RDV vers une plage qui n'est pas libre, Zéko prépare un courriel qui propose la prochaine plage libre
        (même durée, 30 min avant et après) et le lien de prise de RDV ; il part seulement quand tu cliques « Envoyer au client ». Chaque courriel
        contient un lien personnel pour que le client refuse les réponses de Zéko (case « Zéko peut répondre » de sa fiche). Éteint : Zéko te montre
        seulement la prochaine plage libre.
      </p>
      <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
        {on
          ? <button className="btn-secondary" style={{ color: 'var(--c-on-amber)' }} onClick={() => set(false)}>Éteindre</button>
          : <button className="btn-primary" onClick={() => set(true)}>Allumer</button>}
        {msg && <span style={{ fontSize: 13, color: msg === 'Enregistré' ? '#059669' : '#DC2626' }}>{msg}</span>}
      </div>
    </div>
  )
}

function ZekoSettingsPanel() {
  const [f, setF] = useState(null)
  const [models, setModels] = useState([])
  const [modelsErr, setModelsErr] = useState(null)
  const [bModels, setBModels] = useState([])
  const [bModelsErr, setBModelsErr] = useState(null)
  const [active, setActive] = useState(null)
  const [journal, setJournal] = useState([])
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  async function loadModels() {
    setModelsErr(null)
    try { setModels((await api.get('/v1/zeko/models')).data) } catch (e) { setModels([]); setModelsErr(e.response?.data?.detail || 'Modèle injoignable') }
    setBModelsErr(null)
    try { setBModels((await api.get('/v1/zeko/models', { params: { secours: true } })).data) } catch (e) { setBModels([]); setBModelsErr(e.response?.data?.detail || 'Modèle injoignable') }
    api.get('/v1/zeko/active').then(r => setActive(r.data)).catch(() => setActive(null))
  }
  const fromSettings = d => ({ enabled: d.zeko_enabled, url: d.zeko_url, tasks: d.zeko_model_tasks, chat: d.zeko_model_chat, vision: d.zeko_model_vision || '',
    autoStatements: d.zeko_auto_statements !== false, autoDrops: d.zeko_auto_drops !== false,
    burl: d.zeko_url_backup, btasks: d.zeko_model_tasks_backup, bchat: d.zeko_model_chat_backup })
  useEffect(() => {
    api.get('/v1/settings').then(r => setF(fromSettings(r.data)))
    loadModels()
    api.get('/v1/zeko/journal?limit=15').then(r => setJournal(r.data)).catch(() => {})
  }, [])
  const set = (k, v) => { setF(x => ({ ...x, [k]: v })); setSaved(false) }
  async function save() {
    setSaving(true)
    try {
      const r = await api.put('/v1/settings', { zeko_enabled: f.enabled, zeko_url: f.url, zeko_model_tasks: f.tasks, zeko_model_chat: f.chat, zeko_model_vision: f.vision, zeko_auto_statements: f.autoStatements, zeko_auto_drops: f.autoDrops,
        zeko_url_backup: f.burl, zeko_model_tasks_backup: f.btasks, zeko_model_chat_backup: f.bchat })
      setF(fromSettings(r.data))
      setSaved(true)
      loadModels()
    } finally { setSaving(false) }
  }
  if (!f) return <div className="loading">Chargement...</div>
  const row = { display: 'flex', alignItems: 'center', gap: 10, fontSize: 14, marginBottom: 12, flexWrap: 'wrap' }
  const pick = (k, list = models, empty) => (
    <select value={f[k]} onChange={e => set(k, e.target.value)} style={{ minWidth: 220, maxWidth: '100%' }}>
      {empty && <option value="">{empty}</option>}
      {!list.includes(f[k]) && !(empty && !f[k]) && <option value={f[k]}>{f[k] || '—'}</option>}
      {list.map(m => <option key={m} value={m}>{m}</option>)}
    </select>
  )
  return (
    <div>
      <div className="adm-panel-header"><span className="adm-count">Zéko — l'IA d'ERPCRM</span></div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 14 }}>
        Une seule IA pour tout : la conversation (bouton Zéko en haut et dans chaque ticket) et les tâches automatiques (dépôts bancaires, reçus, Interac, signatures de courriels).
        Une conversation passe toujours avant les tâches automatiques. Zéko lit ERPCRM ; il ne modifie rien.
      </p>
      <label style={{ ...row, cursor: 'pointer' }}><input type="checkbox" checked={f.enabled} onChange={e => set('enabled', e.target.checked)} /> Zéko activé</label>
      <div style={row}><span style={{ minWidth: 170 }}>Adresse du modèle</span>
        <input value={f.url} onChange={e => set('url', e.target.value)} placeholder="http://…:11434/v1" style={{ width: 340, maxWidth: '100%' }} />
        {modelsErr ? <span style={{ color: '#DC2626', fontSize: 12 }}>{modelsErr}</span> : models.length > 0 && <span style={{ color: '#059669', fontSize: 12 }}>✓ joignable ({models.length} modèles)</span>}
      </div>
      <div style={row}><span style={{ minWidth: 170 }}>Modèle de conversation</span>{pick('chat')}</div>
      <div style={row}><span style={{ minWidth: 170 }}>Modèle des tâches</span>{pick('tasks')}</div>
      <div style={row}><span style={{ minWidth: 170 }}>Modèle des images</span>{pick('vision', models, '— aucun (pas d’images) —')}
        <span style={{ color: 'var(--c-muted)', fontSize: 12 }}>Répond quand une image est collée dans Zéko (un modèle qui voit les images, ex. gemma4). Vide = pas d'images.</span>
      </div>
      <label style={{ ...row, cursor: 'pointer' }}>
        <input type="checkbox" checked={f.autoStatements} onChange={e => set('autoStatements', e.target.checked)} />
        Importer sans demander un relevé bancaire déposé dont le compte est reconnu par son numéro
        <span style={{ color: 'var(--c-muted)', fontSize: 12 }}>(compte deviné ou numéro différent : Zéko demande quand même)</span>
      </label>
      <label style={{ ...row, cursor: 'pointer' }}>
        <input type="checkbox" checked={f.autoDrops} onChange={e => set('autoDrops', e.target.checked)} />
        Placer sans demander les factures, les cartes d'affaires, et les photos ou documents d'un client reconnu
        <span style={{ color: 'var(--c-muted)', fontSize: 12 }}>(client reconnu par son nom, un courriel connu, ou la fiche ou le ticket d'où il est déposé ; sinon Zéko demande)</span>
      </label>
      <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--c-muted)', textTransform: 'uppercase', margin: '16px 0 4px' }}>Serveur de secours</div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 10 }}>
        Utilisé seulement quand l'adresse ci-dessus ne répond pas (machine débranchée, déplacée, en panne). Zéko revient tout seul au serveur principal dès qu'il répond. Laisser vide = pas de secours.
      </p>
      <div style={row}><span style={{ minWidth: 170 }}>Adresse de secours</span>
        <input value={f.burl} onChange={e => set('burl', e.target.value)} placeholder="http://…:11434/v1" style={{ width: 340, maxWidth: '100%' }} />
        {f.burl && (bModelsErr ? <span style={{ color: '#DC2626', fontSize: 12 }}>{bModelsErr}</span> : bModels.length > 0 && <span style={{ color: '#059669', fontSize: 12 }}>✓ joignable ({bModels.length} modèles)</span>)}
      </div>
      {f.burl && <div style={row}><span style={{ minWidth: 170 }}>Modèle de conversation</span>{pick('bchat', bModels)}</div>}
      {f.burl && <div style={row}><span style={{ minWidth: 170 }}>Modèle des tâches</span>{pick('btasks', bModels)}</div>}
      {active && <p style={{ fontSize: 13, marginBottom: 12 }}>En ce moment, Zéko utilise <b>{active.serveur === 'secours' ? 'le serveur de secours' : 'le serveur principal'}</b> ({active.adresse}) : conversation {active.modele_conversation}, tâches {active.modele_taches}.</p>}
      <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : saved ? '✓ Enregistré' : 'Enregistrer'}</button>
      <ExternalAiPanel />
      {journal.length > 0 && (
        <div style={{ marginTop: 18 }}>
          <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--c-muted)', textTransform: 'uppercase', marginBottom: 6 }}>Derniers appels</div>
          <table className="tkt-entries-table" style={{ fontSize: 12 }}>
            <tbody>
              {journal.map((j, i) => (
                <tr key={i}>
                  <td>{new Date(j.created_at).toLocaleString('fr-CA')}</td>
                  <td>{ZEKO_PURPOSES[j.purpose] || j.purpose}</td>
                  <td style={{ color: j.status === 'ok' ? '#059669' : j.status === 'interrompu' ? '#D97706' : '#DC2626' }}>{j.status}</td>
                  <td style={{ textAlign: 'right' }}>{(j.duration_ms / 1000).toFixed(0)} s</td>
                  <td style={{ color: 'var(--c-muted)' }}>{j.error || ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

// Textos (TASK-047.20) : Philippe entre son utilisateur et son mot de passe ScopChat UNE fois ; ERPCRM crée lui-même la clé
// du canal (son numéro). Le mot de passe n'est pas gardé ; la clé n'est jamais renvoyée à l'écran.
function SmsSettingsPanel() {
  const [c, setC] = useState(null)
  const [user, setUser] = useState('')
  const [pass, setPass] = useState('')
  const [channels, setChannels] = useState(null)
  const [fromNumber, setFromNumber] = useState('')
  const [number, setNumber] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const load = () => api.get('/v1/settings/sms').then(r => setC(r.data))
  useEffect(() => { load() }, [])
  if (!c) return null
  const input = { border: '1px solid var(--c-border-strong)', borderRadius: 4, padding: '5px 8px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)' }
  async function connect(channel_id = null) {
    setBusy(true); setMsg('')
    try {
      if (advanced) await api.put('/v1/settings/sms', { provider: c.provider, base_url: c.base_url })
      const r = await api.post('/v1/settings/sms/connect', { username: user, password: pass, channel_id, number: fromNumber })
      if (r.data.channels) { setChannels(r.data.channels); setMsg('Choisis le numéro à utiliser') }
      else { setC(r.data); setChannels(null); setPass(''); setMsg('Connecté') }
    } catch (e) { setMsg(e.response?.data?.detail || 'Refusé') } finally { setBusy(false) }
  }
  async function test() {
    setBusy(true); setMsg('')
    try { await api.post('/v1/settings/sms/test', { number }); setMsg('Essai : texto envoyé à ' + number) }
    catch (e) { setMsg(e.response?.data?.detail || 'Refusé') } finally { setBusy(false) }
  }
  async function disconnect() {
    if (!await askConfirm('Déconnecter ScopChat ? Plus aucun texto ne partira.')) return
    setBusy(true)
    try { const r = await api.put('/v1/settings/sms', { provider: c.provider, base_url: c.base_url, remove_key: true }); setC(r.data); setMsg('') }
    finally { setBusy(false) }
  }
  const ok = msg === 'Connecté' || msg.startsWith('Essai')
  return (
    <div style={{ marginTop: 28 }}>
      <div className="adm-panel-header"><span className="adm-count">Textos (ScopChat)</span></div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Textos envoyés par ERPCRM (alertes). Entre ton utilisateur et ton mot de passe ScopChat : ERPCRM s'occupe du reste. Le mot de passe est gardé chiffré seulement si ScopChat ne permet pas de créer une clé.
      </p>
      {c.has_key ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 16, marginBottom: 14 }}>
          <span style={{ fontSize: 13, fontWeight: 700, padding: '5px 12px', borderRadius: 20, background: 'var(--c-tint-green)', color: '#059669' }}>
            ✓ Connecté{c.channel ? ` — ${c.channel}` : ''}
          </span>
          <button className="btn-secondary" onClick={disconnect} disabled={busy}>Déconnecter</button>
        </div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: '170px 1fr', gap: 8, alignItems: 'center', fontSize: 14, maxWidth: 760, marginBottom: 14 }}>
          <span>Utilisateur ScopChat</span>
          <input value={user} onChange={e => { setUser(e.target.value); setMsg('') }} autoComplete="off" placeholder="ton courriel ou ton nom d'utilisateur" style={{ ...input, width: 320 }} />
          <span>Mot de passe</span>
          <input type="password" value={pass} onChange={e => { setPass(e.target.value); setMsg('') }} autoComplete="new-password" style={{ ...input, width: 320 }} />
          <span>Ton numéro de textos</span>
          <input value={fromNumber} onChange={e => { setFromNumber(e.target.value); setMsg('') }} placeholder="ex. 514 282-2009 (vide = celui trouvé)" style={{ ...input, width: 320 }} />
          {channels && <>
            <span>Numéro</span>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {channels.map(ch => <button key={ch.id} className="btn-secondary" onClick={() => connect(ch.id)} disabled={busy}>{[ch.tenant, ch.name, ch.number].filter(Boolean).join(' — ')}</button>)}
            </div>
          </>}
          {advanced && <>
            <span>Adresse de l'API</span>
            <input value={c.base_url} onChange={e => setC(p => ({ ...p, base_url: e.target.value }))} style={input} />
          </>}
        </div>
      )}
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        {!c.has_key && !channels && <button className="btn-primary" onClick={() => connect()} disabled={busy || !user.trim() || !pass}>{busy ? 'Connexion…' : 'Connecter'}</button>}
        {c.has_key && <>
          <input value={number} onChange={e => { setNumber(e.target.value); setMsg('') }} placeholder="ton cellulaire, ex. 514 555-1234" style={{ ...input, width: 240 }} />
          <button className="btn-secondary" onClick={test} disabled={busy || !number.trim()}>Envoyer un texto d'essai</button>
        </>}
        {!c.has_key && <button onClick={() => setAdvanced(v => !v)} style={{ background: 'none', border: 'none', color: 'var(--c-muted)', cursor: 'pointer', fontSize: 12 }}>{advanced ? 'Masquer' : 'Avancé'}</button>}
        {msg && <span style={{ fontSize: 13, color: ok ? '#059669' : '#DC2626' }}>{msg}</span>}
      </div>
    </div>
  )
}

// Serveur VoIP : API d'un serveur téléphonique externe (ScopServ pour l'instant ; un autre type plus tard)
function VoipServersPanel() {
  const [c, setC] = useState(null)
  const [edit, setEdit] = useState(null)        // {id?, provider, name, base_url, username, password}
  const [msg, setMsg] = useState({})            // id -> {ok, text}
  const [busy, setBusy] = useState(false)
  const load = () => api.get('/v1/settings/voip-servers').then(r => setC(r.data))
  useEffect(() => { load() }, [])
  if (!c) return null
  const input = { border: '1px solid var(--c-border-strong)', borderRadius: 4, padding: '5px 8px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)' }
  const testText = t => t.ok ? `✓ Connecté${t.model ? ` — ${t.model}` : ''}${t.version ? ` — version ${t.version}` : ''}${t.tenants != null ? ` — ${t.tenants} tenant${t.tenants > 1 ? 's' : ''} visible${t.tenants > 1 ? 's' : ''}` : ''}${t.extensions != null ? ` — ${t.extensions} poste${t.extensions > 1 ? 's' : ''}` : ''}` : (t.error || 'Refusé')
  async function save() {
    setBusy(true)
    try {
      const r = await api.put('/v1/settings/voip-servers', edit)
      setEdit(null); await load()
      await test(r.data.id)
    } catch (e) { setMsg(m => ({ ...m, edit: { ok: false, text: e.response?.data?.detail || 'Refusé' } })) } finally { setBusy(false) }
  }
  async function test(id) {
    setBusy(true); setMsg(m => ({ ...m, [id]: { ok: true, text: 'Connexion…' } }))
    try { const r = await api.post(`/v1/settings/voip-servers/${id}/test`); setMsg(m => ({ ...m, [id]: { ok: r.data.ok, text: testText(r.data) } })); load() }
    catch (e) { setMsg(m => ({ ...m, [id]: { ok: false, text: e.response?.data?.detail || 'Refusé' } })) } finally { setBusy(false) }
  }
  async function remove(s) {
    if (!await askConfirm(`Retirer le serveur ${s.name} ? ERPCRM ne le lira plus (rien n'est changé sur le serveur).`)) return
    await api.delete(`/v1/settings/voip-servers/${s.id}`); load()
  }
  return (
    <div style={{ marginTop: 28 }}>
      <div className="adm-panel-header"><span className="adm-count">Serveur VoIP</span></div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Serveurs téléphoniques d'un fournisseur (pas SIPV) lus par leur API : tenants, postes, numéros, appels. Lecture seulement : rien n'est changé sur le serveur. Le mot de passe est gardé chiffré.
      </p>
      {c.servers.map(s => {
        const t = msg[s.id] || (s.last_test ? { ok: s.last_test.ok, text: testText(s.last_test) } : null)
        return (
          <div key={s.id} style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', padding: '10px 0', borderBottom: '1px solid var(--c-border)' }}>
            <div style={{ minWidth: 260 }}>
              <div style={{ fontWeight: 600 }}>{s.name}</div>
              <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>{s.provider_label} · {s.base_url} · {s.username}</div>
            </div>
            {t && <span style={{ fontSize: 13, color: t.ok ? '#059669' : '#DC2626' }}>{t.text}</span>}
            <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
              <button className="btn-secondary" onClick={() => test(s.id)} disabled={busy}>Tester</button>
              <button className="btn-secondary" onClick={() => setEdit({ id: s.id, provider: s.provider, name: s.name, base_url: s.base_url, username: s.username, password: '', has_phone_password: s.has_phone_password })} disabled={busy}>Modifier</button>
              <button className="btn-secondary" onClick={() => remove(s)} disabled={busy}>Retirer</button>
            </div>
          </div>
        )
      })}
      {edit ? (
        <div style={{ display: 'grid', gridTemplateColumns: '170px 1fr', gap: 8, alignItems: 'center', fontSize: 14, maxWidth: 760, marginTop: 14 }}>
          <span>Type de serveur</span>
          <select value={edit.provider} onChange={e => setEdit(p => ({ ...p, provider: e.target.value }))} style={{ ...input, width: 320 }}>
            {Object.entries(c.providers).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <span>Nom</span>
          <input value={edit.name} onChange={e => setEdit(p => ({ ...p, name: e.target.value }))} placeholder={edit.provider === 'ucm' ? 'ex. UCM bureau' : 'ex. ScopServ vgw1'} style={{ ...input, width: 320 }} />
          <span>Adresse</span>
          <input value={edit.base_url} onChange={e => setEdit(p => ({ ...p, base_url: e.target.value }))} placeholder={edit.provider === 'ucm' ? 'ex. https://adresse-du-ucm:8089' : 'ex. https://vgw1.simpleip.scopcloud.com:5955'} style={{ ...input, width: 420 }} />
          <span>Utilisateur API</span>
          <input value={edit.username} onChange={e => setEdit(p => ({ ...p, username: e.target.value }))} autoComplete="off" style={{ ...input, width: 320 }} />
          <span>Mot de passe</span>
          <input type="password" value={edit.password} onChange={e => setEdit(p => ({ ...p, password: e.target.value }))} autoComplete="new-password" placeholder={edit.id ? 'vide = inchangé' : ''} style={{ ...input, width: 320 }} />
          {edit.provider === 'ucm' && <>
            <span>Mot de passe des téléphones</span>
            <input type="password" value={edit.phone_password || ''} onChange={e => setEdit(p => ({ ...p, phone_password: e.target.value }))} autoComplete="new-password"
              placeholder={edit.has_phone_password ? 'vide = inchangé' : 'admin des téléphones, pour « Répondre »'} style={{ ...input, width: 420 }} />
          </>}
          <span />
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <button className="btn-secondary" onClick={() => { setEdit(null); setMsg(m => ({ ...m, edit: null })) }} disabled={busy}>Annuler</button>
            <button className="btn-primary" onClick={save} disabled={busy || !edit.base_url.trim() || !edit.username.trim() || (!edit.id && !edit.password)}>{busy ? 'Connexion…' : 'Enregistrer et tester'}</button>
            {msg.edit && <span style={{ fontSize: 13, color: '#DC2626' }}>{msg.edit.text}</span>}
          </div>
        </div>
      ) : (
        <button className="btn-primary" style={{ marginTop: 14 }} onClick={() => setEdit({ provider: Object.keys(c.providers)[0], name: '', base_url: '', username: '', password: '' })}>+ Ajouter un serveur</button>
      )}
    </div>
  )
}

function IntegrationsPanel() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [disconnecting, setDisconnecting] = useState(false)

  const callbackMsg = GOOGLE_CALLBACK_MESSAGES[searchParams.get('google_calendar')]

  useEffect(() => { load() }, [])

  async function load() {
    setLoading(true)
    try {
      const r = await api.get('/v1/google-calendar/status')
      setStatus(r.data)
    } finally { setLoading(false) }
  }

  function connect() {
    window.location.href = '/api/v1/google-calendar/connect'
  }

  async function disconnect() {
    if (!await askConfirm('Déconnecter Google Calendar ? Le module RDV continuera de fonctionner avec seulement les rendez-vous locaux comme contrainte.')) return
    setDisconnecting(true)
    try {
      await api.post('/v1/google-calendar/disconnect')
      await load()
    } finally { setDisconnecting(false) }
  }

  function dismissMsg() {
    searchParams.delete('google_calendar')
    setSearchParams(searchParams)
  }

  return (
    <div>
      <div className="adm-panel-header">
        <span className="adm-count">Synchronisation Google Calendar</span>
      </div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Synchronise le module de prise de RDV en ligne avec un agenda Google : lecture des plages occupées, écriture des rendez-vous réservés.
      </p>

      {callbackMsg && (
        <div style={{ background: 'var(--c-surface-2)', border: `1px solid ${callbackMsg.color}`, color: callbackMsg.color, borderRadius: 8, padding: '10px 14px', marginBottom: 16, fontSize: 13, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>{callbackMsg.text}</span>
          <button onClick={dismissMsg} style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', fontSize: 16 }}>×</button>
        </div>
      )}

      {loading ? <div className="loading">Chargement...</div> : !status ? <div style={{ fontSize: 13, color: '#DC2626' }}>État de Google Agenda illisible pour le moment (F5 pour réessayer).</div> : (
        <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <span style={{
            fontSize: 13, fontWeight: 700, padding: '5px 12px', borderRadius: 20,
            background: status.connected ? 'var(--c-tint-green)' : 'var(--c-tint-red)',
            color: status.connected ? '#059669' : '#DC2626',
          }}>
            {status.connected ? '✓ Connecté' : 'Non connecté'}
          </span>
          {!status.client_configured && (
            <span style={{ fontSize: 12, color: 'var(--c-faint)' }}>
              GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET pas encore configurés sur le serveur.
            </span>
          )}
          {status.client_configured && !status.connected && (
            <button className="btn-primary" onClick={connect}>Connecter Google Calendar</button>
          )}
          {status.connected && (
            <button className="btn-secondary" onClick={disconnect} disabled={disconnecting}>{disconnecting ? '...' : 'Déconnecter'}</button>
          )}
        </div>
      )}
    </div>
  )
}

// ── Backup cloud (TASK-035) ──────────────────────────────────────────────────
// Backup de notre propre infra ERPCRM (DB + uploads) vers Dropbox/Google Drive,
// PAS le stockage cloud client pour enregistrements d'appel (TASK-034, séparé).

const PROVIDER_LABELS = { dropbox: 'Dropbox', google_drive: 'Google Drive' }
const FREQUENCY_LABELS = { daily: 'Journalier', weekly: 'Hebdomadaire', monthly: 'Mensuel', yearly: 'Annuel' }
const WEEKDAY_LABELS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
const TIMEZONES = ['America/Toronto', 'America/Winnipeg', 'America/Edmonton', 'America/Vancouver', 'America/Halifax']
const BACKUP_STATUS_SUFFIXES = ['_no_refresh_token', '_connected', '_error', '_csrf']

function parseBackupCallback(value) {
  if (!value) return null
  for (const suffix of BACKUP_STATUS_SUFFIXES) {
    if (value.endsWith(suffix)) {
      const provider = value.slice(0, -suffix.length)
      return { provider, status: suffix.slice(1) }
    }
  }
  return null
}

const BACKUP_CALLBACK_MESSAGES = {
  connected: { text: p => `✓ ${PROVIDER_LABELS[p] || p} connecté avec succès.`, color: '#059669' },
  error: { text: p => `La connexion ${PROVIDER_LABELS[p] || p} a été refusée ou annulée.`, color: '#DC2626' },
  csrf: { text: () => "Échec de vérification de sécurité, veuillez réessayer.", color: '#DC2626' },
  no_refresh_token: { text: p => `${PROVIDER_LABELS[p] || p} n'a pas retourné de jeton — réessayez.`, color: '#DC2626' },
}

function BackupPanel() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [connections, setConnections] = useState([])
  const [cycles, setCycles] = useState([])
  const [logs, setLogs] = useState([])
  const [loading, setLoading] = useState(true)
  const [runningNow, setRunningNow] = useState(false)
  const [runMsg, setRunMsg] = useState('')
  const [showCycleModal, setShowCycleModal] = useState(false)
  const [editingCycle, setEditingCycle] = useState(null)

  const callback = parseBackupCallback(searchParams.get('backup'))
  const callbackMsg = callback && BACKUP_CALLBACK_MESSAGES[callback.status]

  useEffect(() => { load() }, [])

  async function load() {
    setLoading(true)
    try {
      const [c, cy, lg] = await Promise.all([
        api.get('/v1/backup/connections'),
        api.get('/v1/backup/cycles'),
        api.get('/v1/backup/logs'),
      ])
      setConnections(c.data)
      setCycles(cy.data)
      setLogs(lg.data)
    } finally { setLoading(false) }
  }

  function dismissMsg() {
    searchParams.delete('backup')
    setSearchParams(searchParams)
  }

  function connect(provider) {
    window.location.href = `/api/v1/backup/connections/${provider}/connect`
  }

  async function disconnect(provider) {
    if (!await askConfirm(`Déconnecter ${PROVIDER_LABELS[provider]} ? Le backup vers ce cloud sera suspendu.`)) return
    await api.post(`/v1/backup/connections/${provider}/disconnect`)
    await load()
  }

  async function updateConnection(provider, patch) {
    await api.put(`/v1/backup/connections/${provider}`, patch)
    setConnections(p => p.map(c => c.provider === provider ? { ...c, ...patch } : c))
  }

  async function deleteCycle(cycle) {
    if (!await askConfirm(`Supprimer le cycle ${FREQUENCY_LABELS[cycle.frequency_type]} ?`)) return
    await api.delete(`/v1/backup/cycles/${cycle.id}`)
    setCycles(p => p.filter(c => c.id !== cycle.id))
  }

  async function toggleCycle(cycle) {
    const r = await api.put(`/v1/backup/cycles/${cycle.id}`, { enabled: !cycle.enabled })
    setCycles(p => p.map(c => c.id === cycle.id ? r.data : c))
  }

  async function runNow() {
    setRunningNow(true)
    setRunMsg('')
    try {
      const r = await api.post('/v1/backup/run')
      const ran = r.data.ran
      if (!ran.length) {
        setRunMsg('Aucune connexion/cycle actif — rien à envoyer.')
      } else {
        const okCount = ran.filter(x => x.success).length
        const failCount = ran.length - okCount
        setRunMsg(
          failCount === 0 ? `✓ Backup envoyé (${okCount} copies).`
          : okCount === 0 ? `✗ Échec des ${failCount} copies — voir l'historique ci-dessous pour le détail.`
          : `⚠ ${okCount} copie(s) envoyée(s), ${failCount} échec(s) — voir l'historique ci-dessous.`
        )
      }
      const lg = await api.get('/v1/backup/logs')
      setLogs(lg.data)
    } catch (e) {
      setRunMsg(e.response?.data?.detail || 'Échec du backup')
    } finally { setRunningNow(false) }
  }

  const cycleLabel = c => {
    if (c.frequency_type === 'weekly') return `${FREQUENCY_LABELS[c.frequency_type]} — ${WEEKDAY_LABELS[c.day_of_week] ?? '?'}`
    if (c.frequency_type === 'monthly') return `${FREQUENCY_LABELS[c.frequency_type]} — le ${c.day_of_month}`
    if (c.frequency_type === 'yearly') return `${FREQUENCY_LABELS[c.frequency_type]} — ${c.day_of_month}/${c.month_of_year}`
    return FREQUENCY_LABELS[c.frequency_type]
  }

  if (loading) return <div className="loading">Chargement...</div>

  return (
    <div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Backup automatique de notre propre infra ERPCRM (base de données + fichiers uploadés) vers Dropbox et/ou Google Drive. Distinct du stockage cloud offert aux clients pour leurs enregistrements d'appel.
      </p>

      {callbackMsg && (
        <div style={{ background: 'var(--c-surface-2)', border: `1px solid ${callbackMsg.color}`, color: callbackMsg.color, borderRadius: 8, padding: '10px 14px', marginBottom: 16, fontSize: 13, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span>{callbackMsg.text(callback.provider)}</span>
          <button onClick={dismissMsg} style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', fontSize: 16 }}>×</button>
        </div>
      )}

      <div className="adm-panel-header">
        <span className="adm-count">Connexions cloud</span>
      </div>
      <div style={{ display: 'flex', gap: 16, marginBottom: 24, flexWrap: 'wrap' }}>
        {connections.map(c => (
          <div key={c.provider} style={{ flex: '1 1 320px', border: '1px solid var(--c-border)', borderRadius: 8, padding: 16 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
              <strong>{PROVIDER_LABELS[c.provider]}</strong>
              <span style={{
                fontSize: 12, fontWeight: 700, padding: '3px 10px', borderRadius: 20,
                background: c.connected ? 'var(--c-tint-green)' : 'var(--c-tint-red)',
                color: c.connected ? '#059669' : '#DC2626',
              }}>
                {c.connected ? '✓ Connecté' : 'Non connecté'}
              </span>
            </div>
            {c.connected && c.account_label && (
              <div style={{ fontSize: 12, color: 'var(--c-faint)', marginBottom: 10 }}>{c.account_label}</div>
            )}
            {!c.connected ? (
              <>
                <CredentialsForm provider={c.provider} initialClientId={c.client_id} onSaved={load} />
                <button className="btn-primary" onClick={() => connect(c.provider)} disabled={!c.has_credentials}>
                  Connecter {PROVIDER_LABELS[c.provider]}
                </button>
                {!c.has_credentials && (
                  <div style={{ fontSize: 12, color: 'var(--c-faint)', marginTop: 6 }}>Entrez et enregistrez les identifiants ci-dessus avant de connecter.</div>
                )}
              </>
            ) : (
              <>
                <div className="form-group">
                  <label>Fuseau horaire</label>
                  <select value={c.timezone} onChange={e => updateConnection(c.provider, { timezone: e.target.value })}>
                    {TIMEZONES.map(tz => <option key={tz} value={tz}>{tz}</option>)}
                  </select>
                </div>
                <div className="form-group">
                  <label>Heure de déclenchement</label>
                  <input type="time" value={c.backup_hour} onChange={e => updateConnection(c.provider, { backup_hour: e.target.value })} />
                </div>
                <div className="form-group">
                  <label>Limite de bande passante (kbps, vide = illimité)</label>
                  <input type="number" min="0" value={c.bandwidth_limit_kbps ?? ''}
                    onChange={e => updateConnection(c.provider, { bandwidth_limit_kbps: e.target.value === '' ? null : parseInt(e.target.value) })} />
                </div>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, marginBottom: 10, cursor: 'pointer' }}>
                  <input type="checkbox" checked={c.enabled} onChange={e => updateConnection(c.provider, { enabled: e.target.checked })} />
                  Actif (participe au backup)
                </label>
                <button className="btn-secondary" onClick={() => disconnect(c.provider)}>Déconnecter</button>
              </>
            )}
          </div>
        ))}
      </div>

      <div className="adm-panel-header">
        <span className="adm-count">{cycles.length} cycle{cycles.length !== 1 ? 's' : ''} de rotation</span>
        <button className="btn-primary" onClick={() => { setEditingCycle(null); setShowCycleModal(true) }}>+ Ajouter un cycle</button>
      </div>
      <table className="adm-table">
        <thead><tr><th>Cycle</th><th>Générations gardées</th><th>Actif</th><th></th></tr></thead>
        <tbody>
          {cycles.map(c => (
            <tr key={c.id} className={c.enabled ? '' : 'adm-row-inactive'}>
              <td className="adm-name">{cycleLabel(c)}</td>
              <td>{c.retention_enabled ? c.retention_count : '1 (toujours écrasé)'}</td>
              <td>
                <button className={`adm-toggle ${c.enabled ? 'active' : 'inactive'}`} onClick={() => toggleCycle(c)}>
                  {c.enabled ? 'Actif' : 'Inactif'}
                </button>
              </td>
              <td>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button className="adm-edit-btn" onClick={() => { setEditingCycle(c); setShowCycleModal(true) }}>Modifier</button>
                  <button className="adm-del-btn" onClick={() => deleteCycle(c)}>✕</button>
                </div>
              </td>
            </tr>
          ))}
          {cycles.length === 0 && <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun cycle configuré.</td></tr>}
        </tbody>
      </table>

      <div style={{ marginTop: 24, display: 'flex', alignItems: 'center', gap: 12 }}>
        <button className="btn-primary" onClick={runNow} disabled={runningNow}>{runningNow ? '...' : 'Backup maintenant'}</button>
        {runMsg && <span style={{ fontSize: 13, color: 'var(--c-muted)' }}>{runMsg}</span>}
      </div>

      {logs.length > 0 && (
        <div style={{ marginTop: 24 }}>
          <div className="adm-panel-header"><span className="adm-count">Historique récent</span></div>
          <table className="adm-table">
            <thead><tr><th>Date</th><th>Fournisseur</th><th>Fichier</th><th>Résultat</th></tr></thead>
            <tbody>
              {logs.map(l => (
                <tr key={l.id}>
                  <td style={{ fontSize: 12, color: 'var(--c-faint)' }}>{fmtDate(l.started_at)}{l.triggered_manually ? ' (manuel)' : ''}</td>
                  <td>{PROVIDER_LABELS[l.provider] || l.provider}</td>
                  <td style={{ fontSize: 12, color: 'var(--c-muted)' }}>{l.filename || '—'}</td>
                  <td>
                    <span style={{ fontSize: 12, fontWeight: 600, color: l.success ? '#059669' : '#DC2626' }}>
                      {l.success ? 'Succès' : (l.error_message || 'Échec')}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {showCycleModal && (
        <CycleModal cycle={editingCycle} onClose={() => setShowCycleModal(false)}
          onSaved={c => {
            setCycles(p => editingCycle ? p.map(x => x.id === c.id ? c : x) : [...p, c])
            setShowCycleModal(false)
          }} />
      )}
    </div>
  )
}

function CredentialsForm({ provider, initialClientId, onSaved }) {
  const [clientId, setClientId] = useState(initialClientId || '')
  const [clientSecret, setClientSecret] = useState('')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)

  async function save() {
    if (!clientId.trim() || !clientSecret.trim()) return
    setSaving(true)
    try {
      await api.put(`/v1/backup/connections/${provider}/credentials`, { client_id: clientId.trim(), client_secret: clientSecret.trim() })
      setSaved(true)
      setClientSecret('')
      await onSaved()
    } finally { setSaving(false) }
  }

  return (
    <div style={{ background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: 12, marginBottom: 12 }}>
      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--c-muted)', marginBottom: 8 }}>
        IDENTIFIANTS API {provider === 'dropbox' ? '(App Key / App Secret Dropbox)' : '(Client ID / Client Secret Google)'}
      </div>
      <div className="form-group">
        <label>{provider === 'dropbox' ? 'App Key' : 'Client ID'}</label>
        <input value={clientId} onChange={e => { setClientId(e.target.value); setSaved(false) }} />
      </div>
      <div className="form-group">
        <label>{provider === 'dropbox' ? 'App Secret' : 'Client Secret'}</label>
        <input type="password" value={clientSecret} onChange={e => { setClientSecret(e.target.value); setSaved(false) }}
          placeholder={initialClientId ? 'laisser vide pour ne pas changer' : ''} />
      </div>
      <button className="btn-secondary" onClick={save} disabled={saving || !clientId.trim() || !clientSecret.trim()}>
        {saving ? '...' : saved ? '✓ Enregistré' : 'Enregistrer les identifiants'}
      </button>
    </div>
  )
}

function CycleModal({ cycle, onClose, onSaved }) {
  const [form, setForm] = useState({
    frequency_type: cycle?.frequency_type || 'daily',
    day_of_week: cycle?.day_of_week ?? 6,
    day_of_month: cycle?.day_of_month ?? 1,
    month_of_year: cycle?.month_of_year ?? 1,
    retention_enabled: cycle?.retention_enabled ?? true,
    retention_count: cycle?.retention_count ?? 3,
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  async function save() {
    setSaving(true)
    setError('')
    try {
      let r
      if (cycle) {
        r = await api.put(`/v1/backup/cycles/${cycle.id}`, form)
      } else {
        r = await api.post('/v1/backup/cycles', { ...form, enabled: true })
      }
      onSaved(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur')
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">{cycle ? 'Modifier le cycle' : 'Ajouter un cycle'}</h3>
        {error && <div className="adm-form-error">{error}</div>}
        <div className="form-group">
          <label>Fréquence</label>
          <select value={form.frequency_type} onChange={e => f('frequency_type', e.target.value)} disabled={!!cycle}>
            {Object.entries(FREQUENCY_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        {form.frequency_type === 'weekly' && (
          <div className="form-group">
            <label>Jour de la semaine</label>
            <select value={form.day_of_week} onChange={e => f('day_of_week', parseInt(e.target.value))}>
              {WEEKDAY_LABELS.map((label, i) => <option key={i} value={i}>{label}</option>)}
            </select>
          </div>
        )}
        {(form.frequency_type === 'monthly' || form.frequency_type === 'yearly') && (
          <div className="form-group">
            <label>Jour du mois</label>
            <input type="number" min="1" max="31" value={form.day_of_month} onChange={e => f('day_of_month', parseInt(e.target.value))} />
          </div>
        )}
        {form.frequency_type === 'yearly' && (
          <div className="form-group">
            <label>Mois</label>
            <input type="number" min="1" max="12" value={form.month_of_year} onChange={e => f('month_of_year', parseInt(e.target.value))} />
          </div>
        )}
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 14, marginBottom: 10, cursor: 'pointer' }}>
          <input type="checkbox" checked={form.retention_enabled} onChange={e => f('retention_enabled', e.target.checked)} />
          Garder plusieurs générations (sinon un seul fichier toujours écrasé)
        </label>
        {form.retention_enabled && (
          <div className="form-group">
            <label>Combien de générations garder</label>
            <input type="number" min="1" value={form.retention_count} onChange={e => f('retention_count', parseInt(e.target.value))} />
          </div>
        )}
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : 'Enregistrer'}</button>
        </div>
      </div>
    </div>
  )
}


// ── Users ─────────────────────────────────────────────────────────────────────

function UsersPanel() {
  const [users, setUsers] = useState([])
  const [loading, setLoading] = useState(true)
  const [showNew, setShowNew] = useState(false)
  const [editing, setEditing] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => { load() }, [])

  async function load() {
    try {
      const r = await api.get('/v1/admin/users')
      setUsers(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Accès refusé')
    } finally { setLoading(false) }
  }

  async function toggle(user) {
    const r = await api.put(`/v1/admin/users/${user.id}`, { is_active: !user.is_active })
    setUsers(p => p.map(u => u.id === user.id ? r.data : u))
  }

  async function unlock(user) {
    const r = await api.put(`/v1/admin/users/${user.id}/unlock`)
    setUsers(p => p.map(u => u.id === user.id ? r.data : u))
  }

  async function deleteUser(user) {
    if (!await askConfirm(`Supprimer ${user.full_name} ?`)) return
    await api.delete(`/v1/admin/users/${user.id}`)
    setUsers(p => p.filter(u => u.id !== user.id))
  }

  if (loading) return <div className="loading">Chargement...</div>
  if (error) return <div className="adm-error">{error}</div>

  return (
    <div>
      <div className="adm-panel-header">
        <span className="adm-count">{users.length} utilisateur{users.length !== 1 ? 's' : ''}</span>
        <button className="btn-primary" onClick={() => setShowNew(true)}>+ Nouvel utilisateur</button>
      </div>
      <table className="adm-table">
        <thead>
          <tr>{['Nom', 'Courriel', 'Rôle', 'Statut', 'Dernier accès', ''].map(h => <th key={h}>{h}</th>)}</tr>
        </thead>
        <tbody>
          {users.map(u => (
            <tr key={u.id} className={u.is_active ? '' : 'adm-row-inactive'}>
              <td className="adm-name">{u.full_name}</td>
              <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{u.email}</td>
              <td>
                <span className="adm-role" style={{ background: ROLE_COLORS[u.role] + '20', color: ROLE_COLORS[u.role] }}>
                  {ROLE_LABELS[u.role] || u.role}
                </span>
              </td>
              <td>
                <button className={`adm-toggle ${u.is_active ? 'active' : 'inactive'}`} onClick={() => toggle(u)}>
                  {u.is_active ? 'Actif' : 'Inactif'}
                </button>
                {(u.lock?.banned || u.lock?.locked_until) && (
                  <div style={{ marginTop: 4, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 12, fontWeight: 700, color: '#DC2626' }}
                      title="Trop de mauvais mots de passe (Administration → Configuration → Sécurité)">
                      {u.lock.banned ? 'Bloqué (mots de passe)' : `Bloqué jusqu'à ${new Date(u.lock.locked_until).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })}`}
                    </span>
                    <button className="adm-edit-btn" onClick={() => unlock(u)}>Débloquer</button>
                  </div>
                )}
              </td>
              <td style={{ color: 'var(--c-faint)', fontSize: 13 }}>{fmtDate(u.last_login)}</td>
              <td>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button className="adm-edit-btn" onClick={() => setEditing(u)}>Modifier</button>
                  <button className="adm-del-btn" onClick={() => deleteUser(u)}>✕</button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {showNew && (
        <UserModal onClose={() => setShowNew(false)}
          onSaved={u => { setUsers(p => [...p, u]); setShowNew(false) }} />
      )}
      {editing && (
        <UserModal user={editing} onClose={() => setEditing(null)}
          onSaved={u => { setUsers(p => p.map(x => x.id === u.id ? u : x)); setEditing(null) }} />
      )}
    </div>
  )
}

function UserModal({ user, onClose, onSaved }) {
  const [form, setForm] = useState({
    full_name: user?.full_name || '',
    email: user?.email || '',
    role: user?.role || 'readonly',
    password: '',
    voip_extension: user?.voip_extension || '',
    voip_server_id: user?.voip_server_id || '',
  })
  const [voipServers, setVoipServers] = useState([])
  useEffect(() => { api.get('/v1/settings/voip-servers').then(r => setVoipServers(r.data.servers.filter(x => x.provider === 'ucm'))).catch(() => {}) }, [])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  async function save() {
    if (!form.full_name.trim() || !form.email.trim()) return
    if (!user && !form.password) { setError('Mot de passe requis'); return }
    setSaving(true)
    setError('')
    try {
      const payload = { full_name: form.full_name, email: form.email, role: form.role }
      if (form.password) payload.password = form.password
      let r
      if (user) {
        r = await api.put(`/v1/admin/users/${user.id}`, payload)
      } else {
        r = await api.post('/v1/admin/users', payload)
      }
      if (form.voip_extension !== (user?.voip_extension || '') || form.voip_server_id !== (user?.voip_server_id || ''))
        r = await api.put(`/v1/admin/users/${r.data.id}`, { voip_extension: form.voip_extension, voip_server_id: form.voip_server_id || null })
      onSaved(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur')
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">{user ? 'Modifier utilisateur' : 'Nouvel utilisateur'}</h3>
        {error && <div className="adm-form-error">{error}</div>}
        <div className="form-group"><label>Nom complet *</label><input value={form.full_name} onChange={e => f('full_name', e.target.value)} autoFocus /></div>
        <div className="form-group"><label>Courriel *</label><input type="email" value={form.email} onChange={e => f('email', e.target.value)} /></div>
        <div className="form-group">
          <label>Rôle</label>
          <select value={form.role} onChange={e => f('role', e.target.value)}>
            {ROLES.map(r => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
          </select>
        </div>
        <div className="form-group">
          <label>{user ? 'Nouveau mot de passe (laisser vide = inchangé)' : 'Mot de passe *'}</label>
          <input type="password" value={form.password} onChange={e => f('password', e.target.value)} />
        </div>
        <div className="form-group">
          <label>Poste téléphonique (ex. 221)</label>
          <input value={form.voip_extension} onChange={e => f('voip_extension', e.target.value.replace(/\D/g, ''))} placeholder="vide = aucun" />
        </div>
        {voipServers.length > 1 && <div className="form-group">
          <label>Serveur de ce poste</label>
          <select value={form.voip_server_id} onChange={e => f('voip_server_id', e.target.value)}>
            <option value="">{voipServers[0].name} (par défaut)</option>
            {voipServers.slice(1).map(x => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        </div>}
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : 'Enregistrer'}</button>
        </div>
      </div>
    </div>
  )
}


// ── Portal Users ──────────────────────────────────────────────────────────────

function PortalUsersPanel() {
  const [users, setUsers] = useState([])
  const [loading, setLoading] = useState(true)
  const [showNew, setShowNew] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => { load() }, [])

  async function load() {
    try {
      const r = await api.get('/v1/portal/users')
      setUsers(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur de chargement')
    } finally { setLoading(false) }
  }

  async function toggleActive(u) {
    const r = await api.put(`/v1/portal/users/${u.id}`, { is_active: !u.is_active })
    setUsers(p => p.map(x => x.id === u.id ? r.data : x))
  }

  async function deleteUser(u) {
    if (!await askConfirm(`Supprimer l'accès portail de ${u.full_name} ?`)) return
    await api.delete(`/v1/portal/users/${u.id}`)
    setUsers(p => p.filter(x => x.id !== u.id))
  }

  if (loading) return <div className="loading">Chargement...</div>
  if (error) return <div className="adm-error">{error}</div>

  const permLabel = u => [
    u.can_view_invoices && 'Factures',
    u.can_view_tickets && 'Tickets',
    u.can_create_tickets && 'Créer tickets',
    u.can_view_equipment && 'Équipements',
    u.can_view_own_extension && 'Mon poste',
    u.can_manage_telephony && 'Gestionnaire téléphonie',
  ].filter(Boolean).join(', ') || 'Aucune'

  return (
    <div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Gérez les accès au portail client. URL du portail : <strong>/portal</strong>
      </p>
      <div className="adm-panel-header">
        <span className="adm-count">{users.length} accès portail</span>
        <button className="btn-primary" onClick={() => setShowNew(true)}>+ Nouvel accès</button>
      </div>
      <table className="adm-table">
        <thead><tr><th>Nom</th><th>Courriel</th><th>Permissions</th><th>Statut</th><th>Dernier accès</th><th></th></tr></thead>
        <tbody>
          {users.map(u => (
            <tr key={u.id} className={u.is_active ? '' : 'adm-row-inactive'}>
              <td className="adm-name">{u.full_name}</td>
              <td style={{ color: 'var(--c-muted)', fontSize: 13 }}>{u.email}</td>
              <td style={{ color: 'var(--c-muted)', fontSize: 12 }}>{permLabel(u)}</td>
              <td>
                <button className={`adm-toggle ${u.is_active ? 'active' : 'inactive'}`} onClick={() => toggleActive(u)}>
                  {u.is_active ? 'Actif' : 'Inactif'}
                </button>
              </td>
              <td style={{ color: 'var(--c-faint)', fontSize: 13 }}>{fmtDate(u.last_login)}</td>
              <td><button className="adm-del-btn" onClick={() => deleteUser(u)}>✕</button></td>
            </tr>
          ))}
          {users.length === 0 && <tr><td colSpan={6} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: '24px 0' }}>Aucun accès portail.</td></tr>}
        </tbody>
      </table>
      {showNew && (
        <PortalUserModal onClose={() => setShowNew(false)}
          onSaved={u => { setUsers(p => [...p, u]); setShowNew(false) }} />
      )}
    </div>
  )
}

function PortalUserModal({ onClose, onSaved }) {
  const [companies, setCompanies] = useState([])
  const [form, setForm] = useState({
    company_id: '', contact_id: '', password: '',
    can_view_invoices: true, can_view_tickets: true, can_create_tickets: false, can_view_equipment: false,
    // Défauts TASK-S055 (demande explicite 2026-08-07) : les options utiles au
    // quotidien activées d'emblée, le reste (nom du poste, DND, écoute des
    // messages, alertes) désactivé — l'admin les active au cas par cas.
    can_view_own_extension: true, can_edit_extension_name: false, can_edit_call_forward: true,
    can_edit_dnd: false, can_edit_voicemail: true, can_edit_call_plan: false, can_view_own_cdr: true,
    can_view_voicemail_messages: false, can_receive_alerts: false,
    can_manage_telephony: false, can_manage_ivr: false, can_manage_groups: false,
    can_manage_audio_prompts: false, can_view_company_cdr: false, can_unlock_access: false,
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  const [contacts, setContacts] = useState([])
  useEffect(() => {
    api.get('/v1/companies').then(r => setCompanies(r.data))
    api.get('/v1/contacts').then(r => setContacts(r.data))
  }, [])
  // Nom et courriel : ceux de la fiche contact (lies, jamais copies -- TASK-014.2)
  const companyContacts = contacts.filter(c => (c.companies || []).some(co => co.company_id === form.company_id))
  const picked = contacts.find(c => c.id === form.contact_id)

  async function save() {
    if (!form.company_id || !form.contact_id || !form.password) { setError('Tous les champs obligatoires'); return }
    if (!picked?.email) { setError('Ce contact n’a pas de courriel : ajoutez-le à sa fiche, il sert à se connecter au portail'); return }
    setSaving(true)
    setError('')
    try {
      const r = await api.post('/v1/portal/users', form)
      onSaved(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur')
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 460 }} onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Nouvel accès portail</h3>
        {error && <div className="adm-form-error">{error}</div>}
        <div className="form-group">
          <label>Compagnie *</label>
          <select value={form.company_id} onChange={e => { f('company_id', e.target.value); f('contact_id', '') }} autoFocus>
            <option value="">— Sélectionner —</option>
            {companies.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </div>
        <div className="form-group">
          <label>Contact *</label>
          <select value={form.contact_id} onChange={e => f('contact_id', e.target.value)} disabled={!form.company_id}>
            <option value="">— Sélectionner —</option>
            {companyContacts.map(c => <option key={c.id} value={c.id}>{`${c.first_name || ''} ${c.last_name || ''}`.trim()}{c.email ? ` · ${c.email}` : ' · (aucun courriel)'}</option>)}
          </select>
          {picked && <div style={{ fontSize: 12, color: picked.email ? 'var(--c-muted)' : '#DC2626', marginTop: 4 }}>
            {picked.email ? `Se connectera avec ${picked.email} — le courriel de sa fiche : s’il change dans la fiche, sa connexion suit.` : 'Aucun courriel dans sa fiche : ajoutez-le d’abord.'}</div>}
        </div>
        <div className="form-group"><label>Mot de passe *</label><input type="password" value={form.password} onChange={e => f('password', e.target.value)} /></div>
        <div style={{ background: 'var(--c-surface-2)', border: '1px solid var(--c-border)', borderRadius: 8, padding: '12px 16px', marginBottom: 12 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--c-muted)', marginBottom: 8 }}>PERMISSIONS</div>
          {[
            ['can_view_invoices', 'Voir les factures'],
            ['can_view_tickets', 'Voir les tickets'],
            ['can_create_tickets', 'Créer des tickets'],
            ['can_view_equipment', 'Voir l\'inventaire'],
            ['can_unlock_access', 'Débloquer les accès de sa compagnie (collègues bloqués après des mauvais mots de passe)'],
          ].map(([key, label]) => (
            <label key={key} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 14, marginBottom: 6, cursor: 'pointer' }}>
              <input type="checkbox" checked={form[key]} onChange={e => f(key, e.target.checked)} />
              {label}
            </label>
          ))}
        </div>
        <PermissionBranch
          masterKey="can_view_own_extension" masterLabel="TÉLÉPHONIE — MON POSTE"
          form={form} onChange={f} headerColor="var(--c-text-2)"
          items={[
            ['can_edit_extension_name', 'Modifier le nom affiché de son poste'],
            ['can_edit_call_forward', 'Gérer ses renvois d\'appel'],
            ['can_edit_dnd', 'Activer/désactiver Ne pas déranger'],
            ['can_edit_voicemail', 'Gérer ses options de messagerie vocale'],
            ['can_edit_call_plan', 'Gérer son plan d\'appel (Canada/US/international/payants)'],
            ['can_view_own_cdr', 'Voir son historique d\'appels personnel'],
            ['can_view_voicemail_messages', 'Écouter ses messages vocaux'],
            ['can_receive_alerts', 'Recevoir les alertes (poste hors ligne, etc.)'],
          ]}
        />
        <PermissionBranch
          masterKey="can_manage_telephony" masterLabel="TÉLÉPHONIE — GESTIONNAIRE (toute la compagnie)"
          form={form} onChange={f} headerBg="var(--c-tint-amber)" headerColor="var(--c-on-amber)"
          items={[
            ['can_manage_ivr', 'Gérer les menus IVR'],
            ['can_manage_groups', 'Gérer les groupes d\'appel / ring groups'],
            ['can_manage_audio_prompts', 'Gérer les messages audio / musique d\'attente'],
            ['can_view_company_cdr', 'Voir l\'historique d\'appels de toute la compagnie'],
          ]}
        />
        <div style={{ marginTop: -6, marginBottom: 12 }}>
          <div style={{ fontSize: 12, color: 'var(--c-on-amber)' }}>
            Jamais exposé au client, peu importe ces permissions : trunks, routes sortantes, DIDs principaux, 911, sécurité.
          </div>
        </div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving}>{saving ? '...' : 'Créer'}</button>
        </div>
      </div>
    </div>
  )
}


// ── Payment Methods ───────────────────────────────────────────────────────────

function PaymentMethodsPanel() {
  const [methods, setMethods] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(null)
  const [editForm, setEditForm] = useState({})
  const [saving, setSaving] = useState(false)

  useEffect(() => { load() }, [])

  async function load() {
    try {
      const r = await api.get('/v1/admin/payment-methods')
      setMethods(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Accès refusé')
    } finally { setLoading(false) }
  }

  function startEdit(m) {
    setEditing(m.id)
    setEditForm({ name: m.name, is_active: m.is_active })
  }

  async function saveEdit(id) {
    setSaving(true)
    try {
      const r = await api.put(`/v1/admin/payment-methods/${id}`, editForm)
      setMethods(p => p.map(m => m.id === id ? r.data : m))
      setEditing(null)
    } finally { setSaving(false) }
  }

  if (loading) return <div className="loading">Chargement...</div>
  if (error) return <div className="adm-error">{error}</div>

  return (
    <div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 16 }}>
        Configurez les modes de paiement disponibles.
      </p>
      <table className="adm-table">
        <thead>
          <tr>{['Code', 'Nom', 'Actif', ''].map(h => <th key={h}>{h}</th>)}</tr>
        </thead>
        <tbody>
          {methods.map(m => (
            <tr key={m.id}>
              <td style={{ fontFamily: 'monospace', color: 'var(--c-muted)', fontSize: 12 }}>{m.code}</td>
              <td>
                {editing === m.id ? (
                  <input value={editForm.name} onChange={e => setEditForm(p => ({ ...p, name: e.target.value }))}
                    style={{ border: '1px solid var(--c-border-strong)', borderRadius: 4, padding: '4px 8px', fontSize: 14 }} />
                ) : m.name}
              </td>
              <td style={{ textAlign: 'center' }}>
                {editing === m.id ? (
                  <input type="checkbox" checked={editForm.is_active} onChange={e => setEditForm(p => ({ ...p, is_active: e.target.checked }))} />
                ) : (
                  <span style={{ color: m.is_active ? '#059669' : 'var(--c-faint)', fontWeight: 600, fontSize: 13 }}>
                    {m.is_active ? 'Oui' : 'Non'}
                  </span>
                )}
              </td>
              <td>
                {editing === m.id ? (
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button className="btn-primary" style={{ fontSize: 12, padding: '4px 10px' }} onClick={() => saveEdit(m.id)} disabled={saving}>{saving ? '...' : 'Sauvegarder'}</button>
                    <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} onClick={() => setEditing(null)}>Annuler</button>
                  </div>
                ) : (
                  <button className="adm-edit-btn" onClick={() => startEdit(m)}>Modifier</button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
