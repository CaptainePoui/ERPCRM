// Petits morceaux partagés par les écrans de l'app mobile (TASK-064).
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import mapi, { errMsg } from './mapi'

export const money = v => (v == null ? '—' : Number(v).toLocaleString('fr-CA', { style: 'currency', currency: 'CAD' }))
export const km = v => (v == null ? '—' : `${Number(v).toLocaleString('fr-CA', { maximumFractionDigits: 1, minimumFractionDigits: 1 })} km`)
export const dateTime = t => { const d = new Date(t); return `${d.toLocaleDateString('fr-CA', { day: 'numeric', month: 'short', year: 'numeric' })} ${d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })}` }
export const hhmm = t => new Date(t).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })
export const dateFr = d => (d ? new Date(d.length === 10 ? d + 'T12:00:00' : d).toLocaleDateString('fr-CA', { day: 'numeric', month: 'short', year: 'numeric' }) : '')
export const tel = s => (s || '').replace(/[^\d+]/g, '')

// Textos de l'app (TASK-064.2) : envoyés avec le numéro de Simple IP si l'employé a le privilège Courriels (retenu
// depuis /me) ; sinon « Texto » ouvre l'app de messages du cellulaire, comme avant
export function canSms() { try { return localStorage.getItem('m_sms') === '1' } catch { return false } }
export function setCanSms(v) { try { localStorage.setItem('m_sms', v ? '1' : '0') } catch { /* stockage bloqué */ } }
export function smsDigits(n) { const d = String(n || '').replace(/\D/g, ''); return d.length === 10 ? '1' + d : d }
export function textLink(n) { return canSms() ? { to: `/m/textos/${smsDigits(n)}` } : { href: `sms:${tel(n)}` } }

export function elapsed(fromIso) {
  const s = Math.max(0, Math.floor((Date.now() - new Date(fromIso).getTime()) / 1000))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60)
  return h ? `${h} h ${String(m).padStart(2, '0')}` : `${m} min`
}

// Redessine aux `ms`. false / 0 = arrêté (sinon setInterval tournerait à 0 ms) ; true = 1000 ms (TASK-064.1, page Tickets)
export function useTick(ms = 1000) {
  const [, set] = useState(0)
  const every = ms === true ? 1000 : ms
  useEffect(() => {
    if (!every || every < 100) return
    const i = setInterval(() => set(x => x + 1), every); return () => clearInterval(i)
  }, [every])
}

// Lecture d'une ressource de l'API mobile avec chargement / erreur / rechargement
export function useLoad(path, deps = []) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [n, setN] = useState(0)
  useEffect(() => {
    if (!path) return
    let live = true
    setError(null)
    mapi.get(path).then(r => { if (live) setData(r.data) }).catch(e => { if (live) setError(errMsg(e)) })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, n, ...deps])
  return { data, setData, error, reload: () => setN(x => x + 1) }
}

export function Loading({ error }) {
  if (error) return <div className="m-err">{error}</div>
  return <div className="m-muted m-center" style={{ padding: 30 }}>Chargement…</div>
}

export function BackTitle({ children }) {
  const nav = useNavigate()
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
      <button className="m-iconbtn" style={{ color: 'var(--m-blue)' }} onClick={() => nav(-1)} aria-label="Retour">‹</button>
      <h2 style={{ margin: 0, fontSize: 20, flex: 1, minWidth: 0 }}>{children}</h2>
    </div>
  )
}

export function statusChip(s, label) {
  const cls = { ouvert: 'blue', en_cours: 'orange', en_attente: '', en_attente_client: '', ferme: 'green', facture: 'green' }[s] || ''
  return <span className={`m-chip ${cls}`}>{label || s}</span>
}

export const PRIORITY = { critique: ['Critique', 'red'], urgent: ['Urgent', 'orange'], normal: ['Normal', ''], faible: ['Faible', ''] }

export function expenseStatus(e) {
  if (e.status === 'retiree') return <span className="m-chip red">Retirée</span>
  if (e.status === 'remboursee') return <span className="m-chip green">Remboursée</span>
  if (e.kind === 'recu' && !e.confirmed) return <span className="m-chip orange">À vérifier</span>
  return <span className="m-chip blue">Active</span>
}
