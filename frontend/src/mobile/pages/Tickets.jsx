// Tickets de l'app (TASK-064.1, Philippe 2026-12-16 : « pas d'onglets, pas de choix de statut… j'ai accès à tous mes
// tickets ») : une seule liste — les siens de tout statut et les non assignés ouverts, les ouverts d'abord — avec la
// pastille d'état, et une recherche (compagnie, numéro, titre, mots dans les messages). En haut (2026-12-17 : « si un
// ticket est en mode play, j'aimerais voir son chronomètre ») : chaque chrono qui tourne, en direct, avec Pause.
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import mapi, { errMsg } from '../mapi'
import { Loading, PRIORITY, statusChip, useTick } from '../common'

const hms = s => `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`

function RunningTimers() {
  const nav = useNavigate()
  const [timers, setTimers] = useState([])
  const [at, setAt] = useState(Date.now())
  const [err, setErr] = useState(null)
  const load = () => mapi.get('/tickets/timers/active', { baseURL: '/api/v1' }).then(r => { setTimers(r.data); setAt(Date.now()) }).catch(() => {})
  useEffect(() => {
    load()
    const i = setInterval(() => { if (document.visibilityState === 'visible') load() }, 60000)
    return () => clearInterval(i)
  }, [])
  useTick(timers.length ? 1000 : 0)
  if (!timers.length) return null
  async function pause(id) {
    setErr(null)
    try { await mapi.post(`/tickets/${id}/timer/pause`); load() } catch (e) { setErr(errMsg(e)) }
  }
  const extra = Math.floor((Date.now() - at) / 1000)
  return timers.map(t => (
    <div key={t.ticket_id} className="m-card" style={{ border: '2px solid var(--m-green)', display: 'flex', alignItems: 'center', gap: 10 }}>
      <div className="m-grow" style={{ flex: 1, minWidth: 0 }} onClick={() => nav(`/m/t/${t.ticket_id}`)} role="button">
        <div className="m-muted" style={{ fontSize: 13 }}>▶ Chrono en marche · {t.number}</div>
        <b style={{ fontSize: 28, fontVariantNumeric: 'tabular-nums' }}>⏱ {hms(t.worked_seconds + extra)}</b>
        <div style={{ fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.title} · {t.company_name}</div>
        {err && <div className="m-err">{err}</div>}
      </div>
      <button className="m-btn small sec" style={{ width: 'auto', flexShrink: 0 }} onClick={() => pause(t.ticket_id)}>⏸ Pause</button>
    </div>
  ))
}

export default function Tickets() {
  const [q, setQ] = useState(() => { try { return sessionStorage.getItem('m_tk_q') || '' } catch { return '' } })
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    try { sessionStorage.setItem('m_tk_q', q) } catch { /* privé */ }
    let live = true
    const t = setTimeout(() => mapi.get('/tickets', { params: { tab: 'list', limit: 300, ...(q.trim() ? { q: q.trim() } : {}) } })
      .then(r => { if (live) { setData(r.data); setError(null) } }).catch(e => { if (live) setError(errMsg(e)) }), q ? 300 : 0)
    return () => { live = false; clearTimeout(t) }
  }, [q])
  return (
    <div>
      <RunningTimers />
      <input className="m-search" style={{ marginBottom: 10 }} value={q} onChange={e => setQ(e.target.value)} placeholder="🔍 Compagnie, numéro, titre, mots dans les messages" />
      {!data ? <Loading error={error} /> : (
        <div className="m-card">
          {!data.length && <div className="m-muted">{q ? 'Aucun ticket trouvé.' : 'Aucun ticket.'}</div>}
          {data.map(t => (
            <Link key={t.id} to={`/m/t/${t.id}`} className="m-row" style={['ferme', 'facture'].includes(t.status) ? { opacity: .7 } : undefined}>
              <div className="m-grow">
                <div className="t">{t.title}</div>
                <div className="s">{t.number} · {t.company}{t.assignees.length ? ` · ${t.assignees.join(', ')}` : ' · non assigné'}</div>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'flex-end' }}>
                {statusChip(t.status, t.status_label)}
                {t.priority !== 'normal' && <span className={`m-chip ${PRIORITY[t.priority]?.[1] || ''}`}>{PRIORITY[t.priority]?.[0] || t.priority}</span>}
              </div>
            </Link>
          ))}
          {data.length >= 300 && <div className="m-muted" style={{ fontSize: 13, paddingTop: 8 }}>Les 300 plus récents : cherche pour trouver un plus vieux ticket.</div>}
        </div>
      )}
    </div>
  )
}
