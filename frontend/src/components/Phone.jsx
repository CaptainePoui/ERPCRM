// Appels (TASK-012.2) : bouton « appeler » à côté d'un numéro (ton téléphone sonne, puis il compose) et pop-up
// « appel entrant » quand TON poste sonne (Répondre / Entreprise / Contact). Chaque utilisateur ne voit que son poste.
import { IconPhone } from './Icons'
import { useState, useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import { subscribeLive } from '../services/live'
import { showNotification } from './ticketReminder'
import { showAlert } from './Dialog'
import { AddNumberModal, OverdueLine } from './CallerTools'     // TASK-012.5

let mePromise = null
function loadMe(force) {
  if (!mePromise || force) mePromise = api.get('/v1/voip/me').then(r => r.data).catch(() => ({ can_dial: false }))
  return mePromise
}
export function useVoip() {
  const [me, setMe] = useState(null)
  useEffect(() => { let on = true; loadMe().then(m => on && setMe(m)); return () => { on = false } }, [])
  return me
}

export function fmtNumber(n) {
  const d = String(n || '').replace(/\D/g, '')
  const t = d.length === 11 && d[0] === '1' ? d.slice(1) : d
  return t.length === 10 ? `${t.slice(0, 3)} ${t.slice(3, 6)}-${t.slice(6)}` : (n || '')
}

// Bouton vert « Appeler » : seulement si l'utilisateur a un poste relié à un UCM ; son téléphone compose tout de suite
export function CallButton({ number, style, label = 'Appeler' }) {
  const me = useVoip()
  const [state, setState] = useState('')
  if (!me?.can_dial || String(number || '').replace(/\D/g, '').length < 7) return null
  async function call(e) {
    e.stopPropagation(); e.preventDefault()
    setState('…')
    try { await api.post('/v1/voip/dial', { number }); setState('✓'); setTimeout(() => setState(''), 4000) }
    catch (err) { setState(''); showAlert(err.response?.data?.detail || 'Appel impossible') }
  }
  return (
    <button type="button" onClick={call} title={`Appeler ${fmtNumber(number)} : ton téléphone (poste ${me.extension}) compose tout de suite`}
      style={{ border: '1px solid #059669', background: '#059669', color: '#fff', borderRadius: 6, cursor: 'pointer', fontWeight: 600,
               fontSize: 12, padding: '1px 8px', marginLeft: 8, lineHeight: '18px', verticalAlign: 'middle', whiteSpace: 'nowrap', ...style }}>
      {state === '…' ? (label === 'Appeler' ? 'Appel…' : '…') : state === '✓' ? (label === 'Appeler' ? 'Appel parti ✓' : '✓') : label}
    </button>
  )
}

// Position : le pop-up se déplace (glisser par le haut) et revient à la même place (par ordinateur)
const POS_KEY = 'erpcrm.appels.position'          // {x, y} dans la page
const load = (k) => { try { return JSON.parse(localStorage.getItem(k) || 'null') } catch { return null } }
const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* sans stockage */ } }

// Pop-up des appels qui sonnent sur MON poste (monté une fois dans Layout, donc dans chaque fenêtre ERPCRM ouverte)
export function IncomingCalls() {
  const me = useVoip()
  const [calls, setCalls] = useState([])
  const [hidden, setHidden] = useState(() => new Set())
  const [busy, setBusy] = useState('')
  const [adding, setAdding] = useState(null)       // TASK-012.5 : numéro à ajouter à un contact
  const [pos, setPos] = useState(() => load(POS_KEY))
  const seen = useRef(new Set())
  const box = useRef(null)
  const nav = useNavigate()
  const active = !!me?.extension

  useEffect(() => {
    if (!active) return
    let on = true
    const read = () => api.get('/v1/voip/ringing').then(r => {
      if (!on) return
      setCalls(r.data)
      for (const c of r.data) {
        if (seen.current.has(c.id)) continue
        seen.current.add(c.id)
        if (document.hidden) showNotification('📞 Appel entrant', who(c), () => {})
      }
    }).catch(() => {})
    read()
    const off = subscribeLive(['voip_ringing'], read)
    const t = setInterval(read, 15000)              // filet si la mise à jour en direct est coupée
    return () => { on = false; off(); clearInterval(t) }
  }, [active])

  if (!active) return null
  const list = calls.filter(c => !hidden.has(c.id))
  const addModal = adding && <AddNumberModal number={adding} onClose={() => setAdding(null)} onDone={msg => { setAdding(null); showAlert(msg) }} />
  if (!list.length) return addModal || null      // l'appel est fini : la fenêtre d'ajout reste (saisie gardée)

  async function pick(c, where) {
    setBusy(c.id + where)
    try {
      if (me.can_answer) {
        try { await api.post(`/v1/voip/ringing/${c.id}/answer`) }
        catch (e) { if (where === 'answer') showAlert(e.response?.data?.detail || 'Réponse impossible : décroche à la main') }
      }
      const path = where === 'company' ? `/companies/${c.company.id}` : where === 'contact' ? `/contacts/${c.contact.id}`
        : where === 'ticket' ? (c.ticket ? `/tickets/${c.ticket.id}` : `/companies/${c.company.id}?tab=tickets`) : null
      if (path) nav(path)
      setHidden(h => new Set(h).add(c.id))
    } finally { setBusy('') }
  }

  function startDrag(e) {
    if (e.button !== 0 || e.target.closest('button')) return
    const r = box.current.getBoundingClientRect()
    const dx = e.clientX - r.left, dy = e.clientY - r.top
    let p = null
    const move = ev => {
      p = { x: Math.min(Math.max(0, ev.clientX - dx), window.innerWidth - r.width), y: Math.min(Math.max(0, ev.clientY - dy), window.innerHeight - r.height) }
      setPos(p)
    }
    const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); if (p) save(POS_KEY, p) }
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', up)
    e.preventDefault()
  }

  // place gardée, ramenée dans la page si la fenêtre est plus petite qu'avant
  const place = pos ? { position: 'fixed', left: Math.min(pos.x, Math.max(0, window.innerWidth - 340)), top: Math.min(pos.y, Math.max(0, window.innerHeight - 160)) }
      : { position: 'fixed', right: 20, bottom: 20 }
  return (
    <div ref={box} style={{ ...place, zIndex: 2500, display: 'flex', flexDirection: 'column', gap: 10, width: 'max-content', minWidth: 340, maxWidth: 'min(640px, calc(100vw - 40px))' }}>
      {list.map(c => (
        <div key={c.id} className="call-halo" style={{ background: 'var(--c-surface)', border: '2px solid var(--brand)', borderRadius: 12, padding: 14 }}>
          <div onMouseDown={startDrag} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, cursor: 'move', userSelect: 'none' }}
            title="Glisser pour déplacer (il reviendra à cette place)">
            <IconPhone width={20} height={20} />
            <span style={{ fontSize: 12, color: 'var(--c-muted)', flex: 1 }}>Appel entrant · poste {c.extension}</span>
            <button onClick={() => setHidden(h => new Set(h).add(c.id))} title="Cacher (le téléphone sonne encore)"
              style={{ background: 'none', border: 'none', color: 'var(--c-muted)', cursor: 'pointer', fontSize: 16 }}>✕</button>
          </div>
          <div style={{ fontSize: 17, fontWeight: 700, color: 'var(--c-text)' }}>{who(c)}</div>
          {c.contact && c.company && <div style={{ fontSize: 13, color: 'var(--c-muted)' }}>{c.company.name}</div>}
          <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: c.ticket || c.company_open_tickets ? 4 : 12 }}>{fmtNumber(c.caller_num) || 'Numéro masqué'}</div>
          {c.ticket && <div style={{ fontSize: 13, color: 'var(--c-text)', marginBottom: 12, maxWidth: 560, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={c.ticket.title}>Ticket ouvert : {c.ticket.title}</div>}
          {!c.ticket && c.company_open_tickets > 0 && <div style={{ fontSize: 13, color: 'var(--c-text)', marginBottom: 12 }}>{c.company_open_tickets} ticket{c.company_open_tickets > 1 ? 's' : ''} ouvert{c.company_open_tickets > 1 ? 's' : ''} pour l'entreprise</div>}
          <OverdueLine o={c.overdue} style={{ marginTop: -6, marginBottom: 12 }} />
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {[(c.ticket || c.company_open_tickets > 0) && ['ticket', c.ticket ? 'Ticket' : 'Tickets', c.ticket ? `${c.ticket.number || ''} ${c.ticket.title}` : "Tickets ouverts de l'entreprise"],
              c.contact && ['contact', 'Contact', c.contact.name],
              c.company && ['company', 'Entreprise', c.company.name],
              me.can_answer && ['answer', 'Répondre', 'Décrocher sans ouvrir de fiche']]
              .filter(Boolean).map(([k, label, tip], i) => (
                <button key={k} className={i === 0 ? 'btn-primary' : 'btn-secondary'} disabled={!!busy} onClick={() => pick(c, k)} title={tip}>{label}</button>
              ))}
          </div>
          {!c.company && !c.contact && <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 8 }}>Numéro inconnu dans ERPCRM.</div>}
          {!c.contact && c.caller_num && <button className="btn-secondary" style={{ marginTop: 8 }} onClick={() => setAdding(c.caller_num)}>Ajouter ce numéro à un contact</button>}
        </div>
      ))}
      {addModal}
    </div>
  )
}

function who(c) {
  return c.contact?.name || c.company?.name || c.caller_name || fmtNumber(c.caller_num) || 'Appel'
}
