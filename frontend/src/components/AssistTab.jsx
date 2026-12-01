// TASK-060 (2026-11-16) : assistance a distance -- code a donner au telephone, suivi en direct des etapes (code entre,
// accepte, programme lance, connecte), « Prendre le controle », historique.
// 2026-11-17 : meme panneau dans la fiche d'un contact et dans un ticket (AssistModal), et enregistrement video
// demande par le technicien ou par le client (l'application Simple IP filme l'ecran, souris comprise).
import { useEffect, useRef, useState } from 'react'
import api from '../services/api'
import { showAlert } from './Dialog'

const OPEN = ['en_attente', 'code_entre', 'autorise', 'lance', 'connecte']
const STATUS = {
  en_attente: 'En attente du code', code_entre: 'Code entré', autorise: 'Accepté par le client', lance: 'Programme lancé',
  connecte: 'Connecté', terminee: 'Terminée', expiree: 'Code expiré', refusee: 'Refusée par le client', remplacee: 'Remplacée',
}
const tz = 'America/Toronto'
const hm = d => d ? new Date(d).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit', timeZone: tz }) : ''
const day = d => d ? new Date(d).toLocaleString('fr-CA', { dateStyle: 'medium', timeStyle: 'short', timeZone: tz }) : ''
const dur = s => s == null ? '' : s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')}`
const BY = { tech: 'le technicien', client: 'le client' }

function Step({ done, active, label, time, detail }) {
  const color = done ? '#059669' : active ? 'var(--brand)' : 'var(--c-faint)'
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '8px 0' }}>
      <span style={{ width: 24, height: 24, borderRadius: '50%', display: 'grid', placeItems: 'center', fontSize: 13, fontWeight: 700,
        background: done ? '#059669' : 'transparent', color: done ? '#fff' : color, border: `2px solid ${color}`, flex: 'none' }}>
        {done ? '✓' : active ? '…' : ''}</span>
      <span style={{ fontWeight: done || active ? 600 : 400, color: done || active ? 'var(--c-text)' : 'var(--c-faint)' }}>{label}</span>
      {detail && <span style={{ color: 'var(--c-muted)', fontSize: 13 }}>{detail}</span>}
      <span style={{ marginLeft: 'auto', color: 'var(--c-muted)', fontSize: 12 }}>{time}</span>
    </div>
  )
}

// Video d'une session : chargee avec le jeton de l'employe, lue dans une fenetre
function VideoModal({ rec, onClose }) {
  const [url, setUrl] = useState(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let u = null
    api.get(`/v1/assist/recordings/${rec.id}/video`, { responseType: 'blob' })
      .then(r => { u = URL.createObjectURL(r.data); setUrl(u) })
      .catch(() => setErr('La vidéo n\'a pas pu être chargée.'))
    return () => { if (u) URL.revokeObjectURL(u) }
  }, [rec.id])
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: '80vw', maxWidth: 1400 }}>
        <div className="modal-title">Enregistrement du {day(rec.started_at)}{rec.duration_seconds != null ? ` · ${dur(rec.duration_seconds)}` : ''}</div>
        {err ? <p style={{ color: 'var(--c-danger, #b91c1c)' }}>{err}</p>
          : url ? <video src={url} controls autoPlay style={{ width: '100%', maxHeight: '70vh', background: '#000', borderRadius: 8 }} />
          : <p style={{ color: 'var(--c-muted)' }}>Chargement de la vidéo…</p>}
        <div className="modal-actions">
          {url && <a className="btn-secondary" href={url} download={`assistance_${(rec.started_at || '').slice(0, 10)}.mp4`} style={{ textDecoration: 'none' }}>Télécharger</a>}
          <button className="btn-primary" onClick={onClose}>Fermer</button>
        </div>
      </div>
    </div>
  )
}

function Recordings({ list, onPlay }) {
  if (!list?.length) return '—'
  return list.map(r => (
    <div key={r.id}>
      {r.status === 'pret' ? <button className="btn-secondary" style={{ fontSize: 12, padding: '2px 8px' }} onClick={() => onPlay(r)}>
        ▶ Voir{r.duration_seconds != null ? ` (${dur(r.duration_seconds)})` : ''}</button>
        : r.status === 'en_cours' ? <span style={{ color: 'var(--c-muted)' }}>Enregistrement ou envoi en cours…</span>
        : <span style={{ color: 'var(--c-on-amber)' }}>Échec de l'enregistrement</span>}
    </div>
  ))
}

/**
 * Panneau d'assistance. Selon l'endroit : companyId (fiche du client), contactId (+ companies : celles du contact),
 * ticketId (la compagnie et le contact du ticket).
 */
export default function AssistTab({ companyId, companyName, contactId, ticketId, companies }) {
  const [current, setCurrent] = useState(null)
  const [history, setHistory] = useState([])
  const [busy, setBusy] = useState(false)
  const [playing, setPlaying] = useState(null)
  const active = (companies || []).filter(c => c.is_active !== false)
  const [pick, setPick] = useState(() => (active.find(c => c.is_primary) || active[0])?.company_id || '')
  const timer = useRef(null)

  const listUrl = ticketId ? `/v1/assist/tickets/${ticketId}/sessions`
    : contactId ? `/v1/assist/contacts/${contactId}/sessions` : `/v1/assist/companies/${companyId}/sessions`
  const who = companyName || active.find(c => c.company_id === pick)?.company_name || 'le client'

  const loadHistory = () => api.get(listUrl).then(r => {
    setHistory(r.data)
    setCurrent(cur => cur || r.data.find(s => OPEN.includes(s.status)) || null)
  }).catch(() => {})
  useEffect(() => { loadHistory() }, [listUrl])

  // Suivi en direct : toutes les 2 secondes tant que la session est ouverte
  useEffect(() => {
    clearInterval(timer.current)
    if (current && OPEN.includes(current.status)) {
      timer.current = setInterval(async () => {
        try {
          const r = await api.get(`/v1/assist/sessions/${current.id}`)
          setCurrent(r.data)
          if (!OPEN.includes(r.data.status)) loadHistory()
        } catch { /* reseau : on reessaie */ }
      }, 2000)
    }
    return () => clearInterval(timer.current)
  }, [current?.id, current?.status])

  async function create() {
    setBusy(true)
    try {
      const body = ticketId ? { ticket_id: ticketId }
        : contactId ? { contact_id: contactId, company_id: pick || undefined } : { company_id: companyId }
      const r = await api.post('/v1/assist/sessions', body)
      setCurrent(r.data)
      loadHistory()
    } catch (e) { showAlert(e.response?.data?.detail || 'Création de la session impossible') }
    finally { setBusy(false) }
  }

  async function end() {
    try {
      const r = await api.post(`/v1/assist/sessions/${current.id}/end`)
      setCurrent(r.data)
      loadHistory()
    } catch (e) { showAlert(e.response?.data?.detail || 'Action impossible') }
  }

  async function record(on) {
    try {
      const r = await api.post(`/v1/assist/sessions/${current.id}/record`, { on })
      setCurrent(r.data)
    } catch (e) { showAlert(e.response?.data?.detail || 'Action impossible') }
  }

  const s = current
  const open = s && OPEN.includes(s.status)
  const order = ['en_attente', 'code_entre', 'autorise', 'lance', 'connecte']
  const at = s ? order.indexOf(s.status) : -1
  const recNow = (s?.recordings || []).some(r => r.status === 'en_cours')
  const needPick = contactId && !ticketId && active.length > 1

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, maxWidth: 900 }}>
      <div className="inv-section" style={{ padding: 20 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 6, flexWrap: 'wrap' }}>
          <div className="inv-section-title" style={{ margin: 0, flex: 1 }}>Assistance à distance</div>
          {!open && needPick && (
            <select className="ifield" value={pick} onChange={e => setPick(e.target.value)} style={{ width: 'auto' }}>
              {active.map(c => <option key={c.company_id} value={c.company_id}>{c.company_name}</option>)}
            </select>)}
          {!open && <button className="btn-primary" onClick={create} disabled={busy || (contactId && !ticketId && !active.length)}>{busy ? 'Création…' : 'Nouvelle session'}</button>}
          {open && <button className="btn-secondary" onClick={end}>Terminer la session</button>}
        </div>
        {!s && <p style={{ color: 'var(--c-muted)', margin: 0 }}>
          {contactId && !ticketId && !active.length ? 'Ce contact n\'est lié à aucune compagnie : liez-le d\'abord à sa compagnie.'
            : <>Créez une session, puis donnez le code à {who} au téléphone. Le client l'entre dans l'application Simple IP
              (bouton « Assistance à distance ») et accepte la connexion.</>}</p>}
        {s && (
          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 260px) minmax(0, 1fr)', gap: 28, alignItems: 'start', marginTop: 10 }}>
            <div style={{ textAlign: 'center', padding: '14px 10px', border: '1px solid var(--c-border)', borderRadius: 10, background: 'var(--c-surface-2)' }}>
              <div style={{ fontSize: 12, color: 'var(--c-muted)', textTransform: 'uppercase', letterSpacing: '.06em' }}>Code à donner</div>
              <div style={{ fontSize: 40, fontWeight: 700, letterSpacing: '.18em', fontVariantNumeric: 'tabular-nums', margin: '6px 0',
                color: s.status === 'en_attente' ? 'var(--c-text)' : 'var(--c-faint)' }}>{s.code.slice(0, 3)} {s.code.slice(3)}</div>
              <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>
                {s.status === 'en_attente' ? `Valide jusqu'à ${hm(s.expires_at)}` : STATUS[s.status] || s.status}</div>
            </div>
            <div>
              <Step done={at >= 0} label="Session créée" time={hm(s.created_at)} />
              <Step done={at >= 1} active={at === 0} label="Le client a entré le code" time={hm(s.code_entered_at)} detail={s.computer_name ? `(${s.computer_name})` : ''} />
              <Step done={at >= 2} active={at === 1} label="Le client a accepté la connexion" time={hm(s.consented_at)} />
              <Step done={at >= 3} active={at === 2} label="Programme d'assistance lancé" time={hm(s.launched_at)} />
              <Step done={at >= 4} active={at === 3} label="Connecté" time={hm(s.connected_at)} />
              {s.status === 'connecte' && (
                <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginTop: 10 }}>
                  {s.control_url && <a className="btn-primary" href={s.control_url} target="_blank" rel="noopener noreferrer"
                    style={{ textDecoration: 'none' }}>Prendre le contrôle</a>}
                  {s.record_wanted
                    ? <button className="btn-secondary" onClick={() => record(false)}>⏹ Arrêter l'enregistrement</button>
                    : <button className="btn-secondary" onClick={() => record(true)}>⏺ Enregistrer en vidéo</button>}
                </div>)}
              {open && (s.record_wanted || recNow) && (
                <p style={{ margin: '10px 0 0', color: '#b91c1c', fontWeight: 600, fontSize: 13 }}>
                  ● {recNow ? 'Enregistrement en cours' : 'Enregistrement demandé, démarrage…'}{s.record_by ? `, demandé par ${BY[s.record_by]}` : ''}</p>)}
              {!open && <p style={{ marginTop: 10, color: s.status === 'terminee' ? 'var(--c-muted)' : 'var(--c-on-amber)' }}>{STATUS[s.status] || s.status}</p>}
              {!!s.recordings?.length && <div style={{ marginTop: 8, fontSize: 13 }}><Recordings list={s.recordings} onPlay={setPlaying} /></div>}
            </div>
          </div>
        )}
      </div>

      {history.length > 0 && (
        <div className="inv-section" style={{ padding: 20 }}>
          <div className="inv-section-title">Sessions précédentes</div>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead><tr>{['Date', 'Technicien', ticketId || contactId ? 'Compagnie' : 'Contact', 'Ordinateur', 'Résultat', 'Vidéo'].map(h => (
              <th key={h} style={{ textAlign: 'left', padding: '6px 8px', color: 'var(--c-muted)', fontWeight: 600, borderBottom: '1px solid var(--c-border)' }}>{h}</th>))}</tr></thead>
            <tbody>{history.map(h => (
              <tr key={h.id} style={{ borderBottom: '1px solid var(--c-surface-3)' }}>
                <td style={{ padding: '6px 8px' }}>{day(h.created_at)}{h.ticket_number && !ticketId ? <div style={{ color: 'var(--c-muted)' }}>{h.ticket_number}</div> : null}</td>
                <td style={{ padding: '6px 8px' }}>{h.tech_name || '—'}</td>
                <td style={{ padding: '6px 8px' }}>{(ticketId || contactId ? h.company_name : h.contact_name) || '—'}</td>
                <td style={{ padding: '6px 8px' }}>{h.computer_name || '—'}</td>
                <td style={{ padding: '6px 8px' }}>{STATUS[h.status] || h.status}{h.connected_at ? ` · connecté à ${hm(h.connected_at)}` : ''}</td>
                <td style={{ padding: '6px 8px' }}><Recordings list={h.recordings} onPlay={setPlaying} /></td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
      {playing && <VideoModal rec={playing} onClose={() => setPlaying(null)} />}
    </div>
  )
}

/** Bouton « Assistance » d'un contact ou d'un ticket : le panneau s'ouvre dans une fenetre (fermee par « Fermer »). */
export function AssistModal({ onClose, ...props }) {
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: '70vw', maxWidth: 1000, maxHeight: '90vh', overflowY: 'auto' }}>
        <AssistTab {...props} />
        <div className="modal-actions"><button className="btn-secondary" onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  )
}
