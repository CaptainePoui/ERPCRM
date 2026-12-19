// Textos dans l'app (TASK-064.2) : mêmes textos que la page Textos de l'ERP (TASK-047.21/22), numéro de Simple IP.
// Conversations (recherche, non lus) -> fil en bulles avec les photos -> écrire et envoyer. Les textos reçus arrivent
// sur le serveur chaque minute ; l'app relit pendant qu'elle est ouverte (pas d'alerte quand elle est fermée).
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import mapi, { errMsg } from '../mapi'
import { BackTitle, Loading, smsDigits } from '../common'
import { usePhone } from '../PhoneUI'

const API = { baseURL: '/api/v1' }          // routes /sms de l'ERP (même jeton, même privilège Courriels)

export function fmtPhone(n) {
  const d = String(n || '').replace(/\D/g, '')
  const t = d.length === 11 && d[0] === '1' ? d.slice(1) : d
  return t.length === 10 ? `${t.slice(0, 3)} ${t.slice(3, 6)}-${t.slice(6)}` : n
}

function when(iso, full) {
  const d = new Date(iso)
  const t = d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === new Date().toDateString()) return t
  const day = d.toLocaleDateString('fr-CA', { day: 'numeric', month: 'short', ...(d.getFullYear() !== new Date().getFullYear() ? { year: 'numeric' } : {}) })
  return full ? `${day} ${t}` : day
}

// Relit toutes les `ms` tant que la page est visible
function usePoll(fn, ms) {
  const ref = useRef(fn)
  ref.current = fn
  useEffect(() => {
    const tick = () => { if (document.visibilityState === 'visible') ref.current() }
    const i = setInterval(tick, ms)
    document.addEventListener('visibilitychange', tick)
    return () => { clearInterval(i); document.removeEventListener('visibilitychange', tick) }
  }, [ms])
}

function NewText({ onClose }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [res, setRes] = useState(null)
  const [err, setErr] = useState(null)
  const digits = q.replace(/\D/g, '')
  const isNumber = digits.length >= 10 && !/[a-zà-ÿ]/i.test(q)
  useEffect(() => {
    if (q.trim().length < 2 || isNumber) { setRes(null); return }
    const t = setTimeout(() => mapi.get('/contact-search', { params: { q } }).then(r => setRes(r.data)).catch(e => setErr(errMsg(e))), 250)
    return () => clearTimeout(t)
  }, [q, isNumber])
  const open = n => { onClose(); nav(`/m/textos/${smsDigits(n)}`) }
  const LABEL = { mobile: 'Cellulaire', phone: 'Téléphone', phone_other: 'Autre' }
  return (
    <div className="m-overlay">
      <div className="m-sheet">
        <h2>Nouveau texto</h2>
        {err && <div className="m-err">{err}</div>}
        <input className="m-search" autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder="Nom du contact ou numéro" />
        {isNumber && <button className="m-btn" style={{ marginTop: 10 }} onClick={() => open(digits)}>Écrire au {fmtPhone(digits)}</button>}
        {res && !res.length && <div className="m-muted" style={{ padding: '10px 4px' }}>Aucun contact trouvé.</div>}
        {(res || []).map(c => {
          const nums = ['mobile', 'phone', 'phone_other'].filter(k => c.numbers[k])
          return (
            <div key={c.id} className="m-card" style={{ padding: '8px 12px', margin: '8px 0' }}>
              <b>{c.name}</b>{c.companies.length > 0 && <div className="m-muted" style={{ fontSize: 14 }}>{c.companies.join(', ')}</div>}
              {!nums.length && <div className="m-muted" style={{ fontSize: 14 }}>Aucun numéro dans sa fiche</div>}
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                {nums.map(k => <button key={k} className="m-chip blue" style={{ border: 0, font: 'inherit', fontSize: 14, fontWeight: 700 }}
                  onClick={() => open(c.numbers[k])}>💬 {LABEL[k]} {c.numbers[k]}</button>)}
              </div>
            </div>)
        })}
        <button className="m-btn sec" style={{ marginTop: 10 }} onClick={onClose}>Annuler</button>
      </div>
    </div>
  )
}

// Une conversation (page Textos et accueil)
export function ConvRow({ x }) {
  const nav = useNavigate()
  return (
          <div className="m-row" onClick={() => nav(`/m/textos/${smsDigits(x.number)}`)}>
            <span style={{ fontSize: 22 }}>{x.contact_name ? '👤' : x.company_name ? '🏢' : '💬'}</span>
            <div className="m-grow">
              <div style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
                <div className="t" style={{ flex: 1, fontWeight: x.unread ? 800 : 600 }}>{x.contact_name || x.company_name || fmtPhone(x.number)}</div>
                <span className="m-muted" style={{ fontSize: 12, flexShrink: 0 }}>{when(x.last.sent_at)}</span>
              </div>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <div className="s" style={{ flex: 1, color: x.unread ? 'var(--m-text)' : undefined, fontWeight: x.unread ? 600 : 400 }}>
                  {x.last.direction === 'out' ? 'Toi : ' : ''}{x.last.body || (x.last.media_count ? '📷 photo' : '')}</div>
                {x.unread > 0 && <span style={{ background: 'var(--m-red)', color: '#fff', borderRadius: 10, fontSize: 12, padding: '1px 8px', fontWeight: 700, flexShrink: 0 }}>{x.unread}</span>}
              </div>
            </div>
          </div>
  )
}

// Accueil (TASK-064.2, Philippe 2026-12-17 : « après ça je veux les textos ») : les 5 dernières conversations
export function RecentTexts() {
  const [list, setList] = useState(null)
  const load = () => mapi.get('/sms/conversations', API).then(r => setList(r.data.slice(0, 5))).catch(() => setList(l => l || []))
  useEffect(() => { load() }, [])
  usePoll(load, 30000)
  const unread = (list || []).reduce((n, x) => n + (x.unread || 0), 0)
  return (
    <div className="m-card" style={{ padding: '10px 12px 4px' }}>
      <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>💬 Textos{unread > 0 && <span style={{ background: 'var(--m-red)', color: '#fff', borderRadius: 10, fontSize: 13, padding: '1px 8px' }}>{unread}</span>}</h2>
      {!list && <div className="m-muted">…</div>}
      {list && !list.length && <div className="m-muted">Aucun texto.</div>}
      {(list || []).map(x => <ConvRow key={x.number} x={x} />)}
      <Link to="/m/textos" className="m-btn sec small" style={{ margin: '8px 0' }}>Tous les textos</Link>
    </div>
  )
}

export default function Texts() {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [list, setList] = useState(null)
  const [status, setStatus] = useState(null)
  const [err, setErr] = useState(null)
  const [adding, setAdding] = useState(false)
  const load = () => mapi.get('/sms/conversations', { ...API, params: q.trim() ? { q: q.trim() } : {} })
    .then(r => { setList(r.data); setErr(null) }).catch(e => setErr(errMsg(e)))
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t) }, [q])   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { mapi.get('/sms/status', API).then(r => setStatus(r.data)).catch(() => {}) }, [])
  usePoll(load, 20000)
  return (
    <div>
      {status && !status.connected && <div className="m-err">Textos pas connectés : ERPCRM › Admin › Intégrations › Textos (ScopChat).</div>}
      {status?.connected && <div className="m-muted" style={{ fontSize: 13, margin: '0 4px 8px' }}>Avec le numéro de Simple IP {fmtPhone((String(status.channel || '').match(/\+?\d{10,11}\s*$/) || [''])[0].trim()) || status.channel}</div>}
      <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
        <input className="m-search" style={{ flex: 1, minWidth: 0 }} value={q} onChange={e => setQ(e.target.value)} placeholder="🔍 Nom, compagnie, numéro, texte" />
        <button className="m-btn" style={{ width: 'auto', flexShrink: 0, padding: '0 16px' }} onClick={() => setAdding(true)} aria-label="Nouveau texto">✏️ Nouveau</button>
      </div>
      {err && <div className="m-err">{err}</div>}
      {!list && !err && <Loading />}
      {list && !list.length && <div className="m-card m-muted">{q ? 'Aucune conversation trouvée.' : 'Aucun texto.'}</div>}
      {list?.length > 0 && <div className="m-card" style={{ padding: '0 12px' }}>
        {list.map(x => <ConvRow key={x.number} x={x} />)}
      </div>}
      {adding && <NewText onClose={() => setAdding(false)} />}
    </div>
  )
}

// Photo / fichier d'un texto (TASK-047.22) : lu avec le jeton, montré par une adresse locale
function Media({ id, index, onZoom, onReady }) {
  const [f, setF] = useState(null)
  useEffect(() => {
    let u
    mapi.get(`/sms/media/${id}/${index}`, { ...API, responseType: 'blob', timeout: 90000 })
      .then(r => { u = URL.createObjectURL(r.data); setF({ url: u, type: r.data.type || '' }) })
      .then(() => setTimeout(() => onReady?.(), 50))
      .catch(() => setF({ err: true }))
    return () => { if (u) URL.revokeObjectURL(u) }
  }, [id, index])
  const box = { width: 150, height: 100, borderRadius: 10, background: 'rgba(0,0,0,.08)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 13 }
  if (!f) return <div style={box}>Chargement…</div>
  if (f.err) return <div style={box}>📎 non disponible</div>
  if (f.type.startsWith('image/') && !f.type.includes('heic'))
    return <img src={f.url} alt="" onClick={() => onZoom(f.url)} style={{ maxWidth: '100%', maxHeight: 240, borderRadius: 10, display: 'block' }} />
  if (f.type.startsWith('video/')) return <video src={f.url} controls playsInline style={{ maxWidth: '100%', maxHeight: 240, borderRadius: 10, display: 'block' }} />
  if (f.type.startsWith('audio/')) return <audio src={f.url} controls style={{ maxWidth: '100%' }} />
  return <a href={f.url} target="_blank" rel="noreferrer" style={{ color: 'inherit', textDecoration: 'underline', fontSize: 14 }}>📎 Ouvrir la pièce jointe</a>
}

export function TextThread() {
  const { num } = useParams()
  const [data, setData] = useState(null)
  const [err, setErr] = useState(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [sendErr, setSendErr] = useState(null)
  const [zoom, setZoom] = useState(null)
  const end = useRef(null)
  const stickUntil = useRef(0)        // descend au dernier texto pendant que les photos arrivent (ouverture, envoi)
  const ph = usePhone()
  const toEnd = () => { if (Date.now() < stickUntil.current) end.current?.scrollIntoView({ block: 'end' }) }
  const load = () => mapi.get('/sms/thread', { ...API, params: { number: num } }).then(r => { setData(r.data); setErr(null) }).catch(e => setErr(errMsg(e)))
  useEffect(() => { setData(null); setText(''); stickUntil.current = Date.now() + 6000; load() }, [num])   // eslint-disable-line react-hooks/exhaustive-deps
  usePoll(load, 15000)
  const n = data?.messages?.length
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [n])
  const barBottom = ph.call ? 72 : 0          // barre d'appel réduite en bas pendant un appel

  async function send() {
    if (!text.trim() || busy) return
    setBusy(true); setSendErr(null)
    try {
      const r = await mapi.post('/sms/send', { number: num, message: text }, API)
      stickUntil.current = Date.now() + 3000
      setData(r.data); setText('')
    } catch (e) { setSendErr(errMsg(e, 'Envoi impossible')) } finally { setBusy(false) }
  }

  if (!data) return <Loading error={err} />
  const name = data.contact_name || data.company_name
  const msgs = data.messages
  return (
    <div style={{ display: 'flex', flexDirection: 'column', minHeight: '100%' }}>
      <BackTitle>{name || fmtPhone(data.number)}</BackTitle>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', margin: '-4px 0 10px 50px', alignItems: 'center' }}>
        {name && <span className="m-muted" style={{ fontSize: 14 }}>{fmtPhone(data.number)}</span>}
        {data.contact_id && <Link className="m-chip blue" to={`/m/p/${data.contact_id}`}>Contact</Link>}
        {data.company_id && <Link className="m-chip blue" to={`/m/c/${data.company_id}`}>{data.company_name}</Link>}
        {!name && <span className="m-muted" style={{ fontSize: 13 }}>Numéro inconnu dans ERPCRM</span>}
      </div>
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 8, paddingBottom: 8 }}>
        {!msgs.length && <div className="m-muted m-center" style={{ padding: 30 }}>Aucun texto avec ce numéro. Écris le premier ci-dessous.</div>}
        {msgs.map(m => {
          const out = m.direction === 'out'
          return (
            <div key={m.id} style={{ alignSelf: out ? 'flex-end' : 'flex-start', maxWidth: '82%' }}>
              <div style={{ background: out ? 'var(--m-blue)' : 'var(--m-card)', color: out ? '#fff' : 'var(--m-text)', padding: '9px 13px', fontSize: 16,
                borderRadius: 18, borderBottomRightRadius: out ? 5 : 18, borderBottomLeftRadius: out ? 18 : 5, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
                boxShadow: out ? 'none' : '0 1px 2px rgba(0,0,0,.08)' }}>
                {m.body || (m.media_count ? '' : '(vide)')}
                {m.media > 0 && <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: m.body ? 6 : 0 }}>
                  {Array.from({ length: m.media }, (_, i) => <Media key={i} id={m.id} index={i} onZoom={setZoom} onReady={toEnd} />)}</div>}
                {m.media_count > 0 && m.media == null && <div style={{ fontSize: 13, opacity: .85, marginTop: m.body ? 4 : 0 }}>📎 photo (arrive dans une minute)</div>}
                {m.media === 0 && <div style={{ fontSize: 13, opacity: .85, marginTop: m.body ? 4 : 0 }}>📎 photo plus disponible</div>}
              </div>
              <div className="m-muted" style={{ fontSize: 12, marginTop: 2, textAlign: out ? 'right' : 'left' }}>{when(m.sent_at, true)}{out && m.sent_by ? ` · ${m.sent_by}` : ''}</div>
            </div>)
        })}
        <div ref={end} style={{ height: 96 }} />
      </div>
      <div style={{ position: 'fixed', left: 0, right: 0, bottom: barBottom, zIndex: 60, background: 'var(--m-bg)', padding: `8px 12px ${barBottom ? '8px' : 'calc(env(safe-area-inset-bottom) + 10px)'}`,
        borderTop: '1px solid var(--m-line)' }}>
        {sendErr && <div className="m-err" style={{ margin: '0 0 6px' }}>{sendErr}</div>}
        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end' }}>
          <textarea value={text} onChange={e => { setText(e.target.value); setSendErr(null) }} rows={Math.min(5, Math.max(1, text.split('\n').length + Math.floor(text.length / 32)))}
            placeholder="Écrire un texto…" style={{ flex: 1, minWidth: 0, resize: 'none', font: 'inherit', fontSize: 17, padding: '10px 14px', borderRadius: 20,
              border: '2px solid var(--m-line)', background: 'var(--m-card)', color: 'var(--m-text)' }} />
          <button className="m-btn" style={{ width: 'auto', flexShrink: 0, padding: '0 18px', minHeight: 46 }} disabled={busy || !text.trim()} onClick={send}>
            {busy ? '…' : 'Envoyer'}</button>
        </div>
        {text.length > 160 && <div className="m-muted" style={{ fontSize: 12, marginTop: 4 }}>{text.length} caractères · {Math.ceil(text.length / 153)} textos</div>}
      </div>
      {zoom && (
        <div className="m-overlay" style={{ alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 12, zIndex: 95, padding: 12 }}>
          <div style={{ position: 'relative' }}>
            <img src={zoom} alt="" style={{ maxWidth: '94vw', maxHeight: '78vh', borderRadius: 10, display: 'block' }} />
            <button onClick={() => setZoom(null)} aria-label="Fermer" style={{ position: 'absolute', top: -14, right: -10, width: 36, height: 36, borderRadius: 18,
              border: '2px solid #fff', background: '#DC2626', color: '#fff', fontSize: 18, fontWeight: 700, padding: 0, boxShadow: '0 2px 6px rgba(0,0,0,.4)' }}>✕</button>
          </div>
          <a className="m-btn sec" style={{ width: 'auto', padding: '0 20px', textDecoration: 'none' }} href={zoom} download="photo-texto">Enregistrer</a>
        </div>
      )}
    </div>
  )
}
