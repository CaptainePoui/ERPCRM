// Fil de textos d'un numéro + zone pour écrire (TASK-047.21) : page Textos et fiche contact
import { useState, useEffect, useRef } from 'react'
import api from '../services/api'
import { useLiveRefresh } from '../services/live'

export function fmtPhone(n) {
  const d = String(n || '').replace(/\D/g, '')
  const t = d.length === 11 && d[0] === '1' ? d.slice(1) : d
  return t.length === 10 ? `${t.slice(0, 3)} ${t.slice(3, 6)}-${t.slice(6)}` : n
}

function fmtWhen(iso) {
  const d = new Date(iso)
  const today = new Date()
  const same = d.toDateString() === today.toDateString()
  const t = d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })
  return same ? t : `${d.toLocaleDateString('fr-CA')} ${t}`
}

// Photo / fichier d'un texto (TASK-047.22) : lu avec le jeton, montré par une adresse locale
function SmsMedia({ id, index, onZoom }) {
  const [f, setF] = useState(null)
  useEffect(() => {
    let u
    api.get(`/v1/sms/media/${id}/${index}`, { responseType: 'blob' })
      .then(r => { u = URL.createObjectURL(r.data); setF({ url: u, type: r.data.type || '' }) })
      .catch(e => setF({ err: true }))
    return () => { if (u) URL.revokeObjectURL(u) }
  }, [id, index])
  const box = { width: 160, height: 110, borderRadius: 8, background: 'rgba(0,0,0,.08)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 12 }
  if (!f) return <div style={box}>Chargement…</div>
  if (f.err) return <div style={box}>📎 pièce jointe non disponible</div>
  if (f.type.startsWith('image/') && !f.type.includes('heic'))
    return <img src={f.url} alt="" onClick={() => onZoom(f.url)} style={{ maxWidth: 260, maxHeight: 220, borderRadius: 8, cursor: 'zoom-in', display: 'block' }} />
  if (f.type.startsWith('video/')) return <video src={f.url} controls style={{ maxWidth: 260, maxHeight: 220, borderRadius: 8, display: 'block' }} />
  if (f.type.startsWith('audio/')) return <audio src={f.url} controls style={{ maxWidth: 260 }} />
  return <a href={f.url} target="_blank" rel="noreferrer" style={{ color: 'inherit', textDecoration: 'underline', fontSize: 13 }}>📎 Ouvrir la pièce jointe</a>
}

export default function SmsThread({ number, height = 'calc(100vh - 300px)', onSent }) {
  const [data, setData] = useState(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const end = useRef(null)
  const [zoom, setZoom] = useState(null)
  const load = () => number && api.get('/v1/sms/thread', { params: { number } }).then(r => setData(r.data)).catch(() => setData({ messages: [] }))
  useEffect(() => { setData(null); setText(''); setErr(''); load() }, [number])
  useLiveRefresh(['sms_messages'], load)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [data?.messages?.length])

  async function send() {
    if (!text.trim()) return
    setBusy(true); setErr('')
    try {
      const r = await api.post('/v1/sms/send', { number, message: text })
      setData(r.data); setText(''); onSent?.()
    } catch (e) { setErr(e.response?.data?.detail || 'Envoi impossible') } finally { setBusy(false) }
  }

  const msgs = data?.messages || []
  return (
    <div style={{ display: 'flex', flexDirection: 'column', height, minHeight: 300, border: '1px solid var(--c-border)', borderRadius: 10, background: 'var(--c-surface)' }}>
      <div style={{ flex: 1, overflowY: 'auto', padding: 16, display: 'flex', flexDirection: 'column', gap: 8 }}>
        {!data && <div className="loading">Chargement...</div>}
        {data && !msgs.length && <div style={{ color: 'var(--c-muted)', fontSize: 13, textAlign: 'center', marginTop: 40 }}>Aucun texto avec ce numéro. Écris le premier ci-dessous.</div>}
        {msgs.map(m => {
          const out = m.direction === 'out'
          return (
            <div key={m.id} style={{ alignSelf: out ? 'flex-end' : 'flex-start', maxWidth: '70%' }}>
              <div style={{ background: out ? 'var(--brand)' : 'var(--c-surface-2)', color: out ? '#fff' : 'var(--c-text)', padding: '8px 12px',
                            borderRadius: 14, borderBottomRightRadius: out ? 4 : 14, borderBottomLeftRadius: out ? 14 : 4,
                            whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 14, border: out ? 'none' : '1px solid var(--c-border)' }}>
                {m.body || (m.media_count ? '' : '(vide)')}
                {m.media > 0 && <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: m.body ? 6 : 0 }}>
                  {Array.from({ length: m.media }, (_, i) => <SmsMedia key={i} id={m.id} index={i} onZoom={setZoom} />)}
                </div>}
                {m.media_count > 0 && m.media == null && <div style={{ fontSize: 12, opacity: .8, marginTop: m.body ? 4 : 0 }}>📎 pièce jointe (lecture en cours, revient dans une minute)</div>}
                {m.media === 0 && <div style={{ fontSize: 12, opacity: .8, marginTop: m.body ? 4 : 0 }}>📎 pièce jointe plus disponible</div>}
              </div>
              <div style={{ fontSize: 11, color: 'var(--c-faint)', marginTop: 2, textAlign: out ? 'right' : 'left' }}>
                {fmtWhen(m.sent_at)}{out && m.sent_by ? ` · ${m.sent_by}` : ''}
              </div>
            </div>
          )
        })}
        <div ref={end} />
      </div>
      <div style={{ borderTop: '1px solid var(--c-border)', padding: 10, display: 'flex', gap: 8, alignItems: 'flex-end' }}>
        <textarea value={text} onChange={e => { setText(e.target.value); setErr('') }} rows={2} placeholder="Écrire un texto…"
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
          style={{ flex: 1, resize: 'vertical', border: '1px solid var(--c-border-strong)', borderRadius: 8, padding: '8px 10px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)', fontFamily: 'inherit' }} />
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 4 }}>
          <span style={{ fontSize: 11, color: text.length > 160 ? '#D97706' : 'var(--c-faint)' }}>{text.length}{text.length > 160 ? ` · ${Math.ceil(text.length / 153)} textos` : ''}</span>
          <button className="btn-primary" onClick={send} disabled={busy || !text.trim()}>{busy ? 'Envoi…' : 'Envoyer'}</button>
        </div>
      </div>
      {err && <div style={{ color: '#DC2626', fontSize: 13, padding: '0 12px 10px' }}>{err}</div>}
      {zoom && (
        <div className="modal-overlay" style={{ zIndex: 3000 }}>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, maxWidth: '92vw' }}>
            <div style={{ position: 'relative' }}>
              <img src={zoom} alt="" style={{ maxWidth: '92vw', maxHeight: '82vh', borderRadius: 8, display: 'block' }} />
              <button onClick={() => setZoom(null)} title="Fermer" aria-label="Fermer"
                style={{ position: 'absolute', top: -14, right: -14, width: 32, height: 32, borderRadius: 16, border: '2px solid #fff', background: '#DC2626', color: '#fff', fontSize: 16, fontWeight: 700, lineHeight: '28px', padding: 0, cursor: 'pointer', boxShadow: '0 2px 6px rgba(0,0,0,.4)' }}>✕</button>
            </div>
            <a className="btn-secondary" href={zoom} download="photo-texto" style={{ textDecoration: 'none' }}>Télécharger</a>
          </div>
        </div>
      )}
    </div>
  )
}

// Fiche contact : ses numéros qu'on peut texter, le fil du numéro choisi (cellulaire d'abord)
export function ContactSms({ contactId }) {
  const [nums, setNums] = useState(null)
  const [cur, setCur] = useState(null)
  useEffect(() => {
    api.get(`/v1/sms/contact/${contactId}`).then(r => {
      setNums(r.data.numbers)
      const n = r.data.numbers
      setCur((n.find(x => x.has_texts && x.label === 'Cellulaire') || n.find(x => x.label === 'Cellulaire') || n.find(x => x.has_texts) || n[0])?.number || null)
    })
  }, [contactId])
  if (!nums) return <div className="loading">Chargement...</div>
  if (!nums.length) return <div className="empty-tab">Ce contact n'a aucun numéro à texter. Ajoute son cellulaire dans l'onglet Général.</div>
  return (
    <div style={{ marginTop: 12 }}>
      {nums.length > 1 && (
        <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
          {nums.map(x => (
            <button key={x.number} className={`filter-tab${cur === x.number ? ' active' : ''}`} onClick={() => setCur(x.number)}>
              {x.label} {fmtPhone(x.number)}{x.has_texts ? ' 💬' : ''}
            </button>
          ))}
        </div>
      )}
      {nums.length === 1 && <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 8 }}>{nums[0].label} : {fmtPhone(nums[0].number)}</div>}
      {cur && <SmsThread number={cur} height="calc(100vh - 340px)" />}
    </div>
  )
}
