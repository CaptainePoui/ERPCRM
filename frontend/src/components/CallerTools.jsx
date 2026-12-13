// TASK-012.5 : derniers appels de MON poste et « Ajouter ce numéro à un contact » (ordinateur).
// Philippe 2026-12-10 : « ajouter le dernier numéro qui m'a appelé en contact… partir juste par trouver un contact avec le
// champ de recherche comme ça je m'assurerai qu'il ne soit pas en double » ; recherche tolérante (« Joanne » -> Johanne).
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import Autocomplete from './Autocomplete'
import { askConfirm, showAlert } from './Dialog'
import { IconPhone } from './Icons'
import { fmtNumber, useVoip } from './Phone'
import { createChecked } from '../utils/duplicates'
import { subscribeLive } from '../services/live'

const FIELDS = [['mobile', 'Cellulaire'], ['phone', 'Téléphone'], ['phone_other', 'Autre']]
const money = v => Number(v).toLocaleString('fr-CA', { style: 'currency', currency: 'CAD' })

// Ligne « factures en souffrance » (fenêtre d'appel et derniers appels)
export function OverdueLine({ o, style }) {
  if (!o) return null
  return <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--c-on-red, #B42318)', ...style }}>
    ⚠ {o.n} facture{o.n > 1 ? 's' : ''} en souffrance : {money(o.total)} (la plus vieille : {o.oldest_days} jour{o.oldest_days > 1 ? 's' : ''})</div>
}

// Fenêtre : chercher le contact (tolérant aux fautes), choisir le champ, ou créer le contact. Fermée seulement par ses boutons.
export function AddNumberModal({ number, onClose, onDone }) {
  const [q, setQ] = useState('')
  const [res, setRes] = useState(null)
  const [pick, setPick] = useState(null)          // contact choisi
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ first_name: '', last_name: '', kind: null, other: '', company: null })   // kind : mobile | company
  const [companies, setCompanies] = useState([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (q.trim().length < 2) { setRes(null); return }
    const t = setTimeout(() => api.get('/v1/voip/contact-search', { params: { q } }).then(r => setRes(r.data)).catch(() => setRes([])), 250)
    return () => clearTimeout(t)
  }, [q])
  useEffect(() => {
    if (creating && !companies.length) api.get('/v1/companies').then(r => setCompanies(r.data.filter(c => c.is_active).map(c => ({ id: c.id, label: c.name, sub: c.city || undefined }))))
  }, [creating])

  async function save(field) {
    const cur = pick.numbers[field]
    if (cur && !(await askConfirm(`${FIELDS.find(f => f[0] === field)[1]} de ${pick.name} contient déjà ${cur}.\nLe remplacer par ${fmtNumber(number)} ? L'ancien numéro reste dans le journal du contact.`))) return
    setBusy(true); setErr('')
    try {
      const r = await api.post('/v1/voip/add-number', { contact_id: pick.id, number, field, replace: !!cur })
      onDone(r.data.already ? `${fmtNumber(number)} était déjà dans la fiche de ${pick.name}` : `${fmtNumber(number)} ajouté à ${pick.name} (${r.data.label})`)
    } catch (e) { setErr(e.response?.data?.detail || 'Ajout impossible') } finally { setBusy(false) }
  }

  async function create() {
    setBusy(true); setErr('')
    try {
      const res = await createChecked('/v1/voip/create-contact', { first_name: form.first_name.trim(), last_name: form.last_name.trim(), number, kind: form.kind,
        other: form.other.trim() || null, company_id: form.company?.id || null }, { use: true })
      if (!res) return
      if (res.existing) {                         // il existait déjà : on lui ajoute le numéro à la place
        setCreating(false)
        const found = (await api.get('/v1/voip/contact-search', { params: { q: `${res.existing.first_name} ${res.existing.last_name}` } })).data
        setPick(found.find(c => c.id === res.existing.id) || { id: res.existing.id, name: `${res.existing.first_name} ${res.existing.last_name}`, companies: [], numbers: {} })
        return
      }
      onDone(`Contact ${form.first_name} ${form.last_name} créé avec ${fmtNumber(number)}${res.created.company_phone_set ? ` (aussi le téléphone de ${form.company.label})` : ''}`)
    } catch (e) { setErr(e.response?.data?.detail || 'Création impossible') } finally { setBusy(false) }
  }

  return (
    <div className="modal-overlay" style={{ zIndex: 2600 }}>
      <div className="modal-box" style={{ width: 'min(560px, calc(100vw - 32px))' }}>
        <h3 className="modal-title">Ajouter {fmtNumber(number)} à un contact</h3>
        {err && <div className="form-error">{err}</div>}
        {!pick && !creating && <>
          <div className="form-group">
            <label>Chercher le contact (nom, compagnie ou numéro ; les fautes sont tolérées)</label>
            <input autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder="Ex. : Joanne Lebeau" />
          </div>
          <div style={{ maxHeight: 320, overflowY: 'auto' }}>
            {res && !res.length && <div style={{ color: 'var(--c-muted)', fontSize: 13, padding: '6px 2px' }}>Aucun contact trouvé.</div>}
            {(res || []).map(c => (
              <button key={c.id} onClick={() => setPick(c)} style={{ display: 'block', width: '100%', textAlign: 'left', padding: '8px 10px', marginBottom: 4,
                border: '1px solid var(--c-border)', borderRadius: 8, background: 'var(--c-surface)', cursor: 'pointer', color: 'var(--c-text)' }}>
                <div style={{ fontWeight: 700 }}>{c.name}</div>
                <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>{[c.companies.join(', '), ...Object.values(c.numbers)].filter(Boolean).join(' · ') || 'Aucune compagnie ni numéro'}</div>
              </button>
            ))}
          </div>
        </>}
        {pick && <>
          <div style={{ marginBottom: 10 }}><b>{pick.name}</b>{pick.companies.length ? <span style={{ color: 'var(--c-muted)' }}> — {pick.companies.join(', ')}</span> : null}</div>
          <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 8 }}>Dans quel champ mettre {fmtNumber(number)} ?</div>
          <div style={{ display: 'grid', gap: 6 }}>
            {FIELDS.map(([k, label]) => (
              <button key={k} className={pick.numbers[k] ? 'btn-secondary' : 'btn-primary'} disabled={busy} onClick={() => save(k)} style={{ textAlign: 'left' }}>
                {label}{pick.numbers[k] ? ` — remplacer ${pick.numbers[k]}` : ' (vide)'}</button>
            ))}
          </div>
        </>}
        {creating && <>
          <div style={{ display: 'flex', gap: 10 }}>
            <div className="form-group" style={{ flex: 1 }}><label>Prénom *</label><input autoFocus value={form.first_name} onChange={e => setForm({ ...form, first_name: e.target.value })} /></div>
            <div className="form-group" style={{ flex: 1 }}><label>Nom</label><input value={form.last_name} onChange={e => setForm({ ...form, last_name: e.target.value })} /></div>
          </div>
          <div className="form-group"><label>{fmtNumber(number)}, c'est… (demande-le au client)</label>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              {[['mobile', 'Son cellulaire'], ['company', "Le numéro de l'entreprise"]].filter(([k]) => !form.kind || form.kind === k).map(([k, l]) => (
                <button key={k} type="button" className={form.kind === k ? 'btn-primary' : 'btn-secondary'} onClick={() => setForm({ ...form, kind: k })}>{l}</button>))}
              {form.kind && <button type="button" className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setForm({ ...form, kind: null, other: '' })}>Changer</button>}
            </div></div>
          {form.kind && <div className="form-group"><label>{form.kind === 'mobile' ? "Numéro de l'entreprise (facultatif, si le client le donne)" : 'Son cellulaire (facultatif, s\'il le donne)'}</label>
            <input value={form.other} onChange={e => setForm({ ...form, other: e.target.value })} placeholder="Ex. : 450 555-1234" /></div>}
          <div className="form-group"><Autocomplete label="Compagnie (facultatif)" items={companies} value={form.company} onSelect={c => setForm({ ...form, company: c })} placeholder="Chercher la compagnie" /></div>
        </>}
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          {(pick || creating) && <button className="btn-secondary" onClick={() => { setPick(null); setCreating(false); setErr('') }}>← Chercher</button>}
          {!pick && !creating && <button className="btn-secondary" onClick={() => { const w = q.trim().split(/\s+/); setForm({ ...form, first_name: w[0] || '', last_name: w.slice(1).join(' ') }); setCreating(true) }}>
            Pas dans la liste : créer un contact</button>}
          {creating && <button className="btn-primary" disabled={busy || !form.first_name.trim() || !form.kind} onClick={create}>{busy ? '…' : 'Créer'}</button>}
        </div>
      </div>
    </div>
  )
}

// Bouton « derniers appels » de l'en-tête (seulement si l'utilisateur a un poste)
export function RecentCallsButton() {
  const me = useVoip()
  const [open, setOpen] = useState(false)
  const [calls, setCalls] = useState(null)
  const [adding, setAdding] = useState(null)
  const ref = useRef(null)
  const nav = useNavigate()
  useEffect(() => {
    if (!open) return
    api.get('/v1/voip/recent').then(r => setCalls(r.data)).catch(() => setCalls([]))
    const close = e => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }   // petit menu sans saisie
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  if (!me?.extension) return null
  const go = p => { setOpen(false); nav(p) }
  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button onClick={() => setOpen(o => !o)} title={`Derniers appels reçus au poste ${me.extension}`} aria-label="Derniers appels"
        style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', width: 34, height: 34, borderRadius: 17, border: '1px solid var(--c-border)',
                 background: open ? 'var(--brand-bg)' : 'transparent', color: 'var(--c-text)', cursor: 'pointer' }}>
        <IconPhone width={18} height={18} />
      </button>
      {open && (
        <div style={{ position: 'absolute', right: 0, top: 40, zIndex: 2400, width: 'min(420px, calc(100vw - 24px))', maxHeight: '70vh', overflowY: 'auto',
          background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 10, boxShadow: '0 8px 24px rgba(0,0,0,.18)', padding: 8 }}>
          <div style={{ fontWeight: 700, padding: '4px 6px 8px', color: 'var(--c-text)' }}>Derniers appels · poste {me.extension}</div>
          {calls === null && <div style={{ padding: 8, color: 'var(--c-muted)' }}>Chargement…</div>}
          {calls && !calls.length && <div style={{ padding: 8, color: 'var(--c-muted)' }}>Aucun appel reçu depuis la mise en service.</div>}
          {(calls || []).map(c => (
            <div key={c.id} style={{ padding: '8px 6px', borderTop: '1px solid var(--c-border)' }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
                <div style={{ flex: 1, minWidth: 0, fontWeight: 700, color: 'var(--c-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {c.contact?.name || c.company?.name || c.caller_name || c.number_fmt || 'Numéro masqué'}</div>
                <div style={{ fontSize: 12, color: 'var(--c-muted)', whiteSpace: 'nowrap' }}>{new Date(c.at).toLocaleString('fr-CA', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</div>
              </div>
              <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>{[c.contact && c.company?.name, (c.contact || c.company || c.caller_name) && c.number_fmt].filter(Boolean).join(' · ')}</div>
              <OverdueLine o={c.overdue} style={{ fontSize: 12 }} />
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                {c.ticket && <button className="btn-secondary" style={{ fontSize: 12, padding: '3px 8px' }} onClick={() => go(`/tickets/${c.ticket.id}`)}>Ticket</button>}
                {c.contact && <button className="btn-secondary" style={{ fontSize: 12, padding: '3px 8px' }} onClick={() => go(`/contacts/${c.contact.id}`)}>Contact</button>}
                {c.company && <button className="btn-secondary" style={{ fontSize: 12, padding: '3px 8px' }} onClick={() => go(`/companies/${c.company.id}`)}>Entreprise</button>}
                {c.number && !c.contact && <button className="btn-primary" style={{ fontSize: 12, padding: '3px 8px' }} onClick={() => { setOpen(false); setAdding(c.number) }}>Ajouter ce numéro à un contact</button>}
              </div>
            </div>
          ))}
        </div>
      )}
      {adding && <AddNumberModal number={adding} onClose={() => setAdding(null)} onDone={msg => { setAdding(null); showAlert(msg) }} />}
    </div>
  )
}

// Petit bouton « + 514 555-0199 en contact » : visible 10 min après l'appel d'un numéro inconnu (Philippe 2026-12-10 :
// « je veux qu'il disparaisse quand ça fait plus de 10 min qu'il y a eu un appel donc j'aurais 10 min pour créer un contact »)
export function LastCallButton() {
  const me = useVoip()
  const [call, setCall] = useState(null)
  const [adding, setAdding] = useState(null)
  const [, tick] = useState(0)
  const active = !!me?.extension
  useEffect(() => {
    if (!active) return
    let on = true
    const read = () => api.get('/v1/voip/last-unknown').then(r => on && setCall(r.data.call)).catch(() => {})
    read()
    const off = subscribeLive(['voip_ringing'], () => setTimeout(read, 1500))
    const t = setInterval(read, 30000)
    const k = setInterval(() => tick(x => x + 1), 15000)       // fait disparaître le bouton à l'heure dite
    return () => { on = false; off(); clearInterval(t); clearInterval(k) }
  }, [active])
  const live = call && new Date(call.expires_at) > new Date()
  const left = live ? Math.max(1, Math.ceil((new Date(call.expires_at) - new Date()) / 60000)) : 0
  return <>
    {live && <button className="btn-primary" onClick={() => setAdding(call.number)} style={{ fontSize: 12, padding: '4px 10px', whiteSpace: 'nowrap' }}
      title={`Dernier appel : ${call.number_fmt}${call.company ? ` (${call.company})` : ''} — le bouton disparaît dans ${left} min`}>
      + <span className="hide-phone">{call.number_fmt} en </span>contact</button>}
    {adding && <AddNumberModal number={adding} onClose={() => setAdding(null)} onDone={msg => { setAdding(null); setCall(null); showAlert(msg) }} />}
  </>
}
