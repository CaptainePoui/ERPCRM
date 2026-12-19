// Dépenses de l'app d'un employé, gérées dans l'ERP (TASK-064.1, Philippe 2026-12-16 : « je ne voulais pas administrer
// mon entreprise avec mon cellulaire… je vais faire ça assis à mon ordinateur ») : la liste avec le trajet ou la photo de
// chacune, retirer (raison) / rétablir / supprimer pour de bon une retirée, marquer remboursé (lot), rapports de
// kilométrage et de reçus pour n'importe quelle période. Mêmes routes que l'ancien écran de l'app (/v1/mobile/admin/*).
import { lazy, Suspense, useEffect, useState } from 'react'
import api from '../services/api'
import { askConfirm } from './Dialog'
import { InlineBox } from '../pages/Employees'

const TripMap = lazy(() => import('../mobile/pages/TripMap'))
const money = n => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(n || 0)
const km = n => `${new Intl.NumberFormat('fr-CA', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(n || 0)} km`
const dfr = d => new Date(d.length === 10 ? d + 'T12:00:00' : d).toLocaleDateString('fr-CA', { day: 'numeric', month: 'short', year: 'numeric' })
const iso = d => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
const err = e => e.response?.data?.detail || 'Erreur'
const FILTERS = [['active', 'À rembourser'], ['remboursee', 'Remboursées'], ['retiree', 'Retirées'], ['', 'Toutes']]
const STATUS = { active: ['À rembourser', '#D97706'], remboursee: ['Remboursée', '#059669'], retiree: ['Retirée', '#DC2626'] }

async function download(path, params, name) {
  const r = await api.get(path, { params, responseType: 'blob' })
  const url = URL.createObjectURL(r.data)
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000)
}

// Trajet (carte) ou photo du reçu, chargés seulement à l'ouverture de la ligne
function Proof({ e }) {
  const [trip, setTrip] = useState(null)
  const [file, setFile] = useState(null)
  useEffect(() => {
    let u
    if (e.trip_id) api.get(`/v1/mobile/trips/${e.trip_id}`).then(r => setTrip(r.data)).catch(() => setTrip({ points: [] }))
    if (e.has_file) api.get(`/v1/mobile/expenses/${e.id}/file`, { responseType: 'blob' })
      .then(r => { u = URL.createObjectURL(r.data); setFile({ url: u, pdf: /pdf/.test(r.data.type) }) }).catch(() => setFile({ err: true }))
    return () => { if (u) URL.revokeObjectURL(u) }
  }, [e.id])
  if (e.trip_id) {
    if (!trip) return <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Chargement du trajet…</div>
    return trip.points?.length > 1
      ? <div><Suspense fallback={<div>Carte…</div>}><TripMap points={trip.points} gaps={trip.gaps} /></Suspense></div>
      : <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Aucun point GPS pour ce déplacement.</div>
  }
  if (e.has_file) {
    if (!file) return <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Chargement de la photo…</div>
    if (file.err) return <div style={{ fontSize: 13, color: '#DC2626' }}>Photo introuvable.</div>
    return file.pdf ? <a className="btn-secondary" href={file.url} target="_blank" rel="noreferrer">Ouvrir le PDF du reçu</a>
      : <a href={file.url} target="_blank" rel="noreferrer"><img src={file.url} alt="Reçu" style={{ maxWidth: 420, maxHeight: 420, borderRadius: 8, border: '1px solid var(--c-border)' }} /></a>
  }
  return <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Ni trajet ni photo.</div>
}

function Row({ e, open, onToggle, onChanged }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const [label, color] = STATUS[e.status] || [e.status, 'var(--c-muted)']
  async function act(fn) {
    setBusy(true); setMsg(null)
    try { await fn(); setReason(''); onChanged() } catch (x) { setMsg(err(x)) } finally { setBusy(false) }
  }
  const title = e.kind === 'km' ? `🚗 ${km(e.km)}${e.km_corrected != null ? ' (corrigé)' : ''}` : `🧾 ${e.vendor || 'Reçu'}`
  return (
    <div style={{ borderTop: '1px solid var(--c-surface-3)' }}>
      <div onClick={onToggle} style={{ display: 'grid', gridTemplateColumns: '110px minmax(0, 1fr) 110px 130px', gap: 12, alignItems: 'center', padding: '8px 4px', cursor: 'pointer', opacity: e.status === 'retiree' ? .6 : 1 }}>
        <span style={{ fontSize: 13, color: 'var(--c-muted)' }}>{dfr(e.date)}</span>
        <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          <b>{title}</b>
          <span style={{ color: 'var(--c-muted)', fontSize: 13 }}>{[e.company, e.ticket, e.category, e.kind === 'recu' && !e.reimbursable ? "carte de l'entreprise" : null,
            e.kind === 'recu' && !e.confirmed ? 'pas encore vérifié' : null, e.rate_to_confirm ? 'taux à confirmer' : null].filter(Boolean).map(x => ` · ${x}`).join('')}</span>
        </span>
        <b style={{ textAlign: 'right', textDecoration: e.status === 'retiree' ? 'line-through' : 'none' }}>{money(e.amount)}</b>
        <span style={{ fontSize: 12, fontWeight: 700, color, textAlign: 'right' }}>{label} {open ? '▴' : '▾'}</span>
      </div>
      {open && <div style={{ padding: '4px 4px 14px', display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 320px', gap: 16 }}>
        <Proof e={e} />
        <div style={{ fontSize: 13, display: 'flex', flexDirection: 'column', gap: 8 }}>
          {e.kind === 'km' && <div>GPS : {km(e.km_gps)}{e.km_corrected != null && <> · corrigé à la main : <b>{km(e.km_corrected)}</b></>}
            {e.rate_year && <div style={{ color: 'var(--c-muted)' }}>Taux {e.rate_year} : {money(e.rate_total_tier1)}/km{e.km_tier2 ? `, puis ${money(e.rate_total_tier2)}/km` : ''}</div>}</div>}
          {e.kind === 'recu' && (e.subtotal != null || e.tps != null) && <div>Avant taxes {money(e.subtotal)} · TPS {money(e.tps)} · TVQ {money(e.tvq)}</div>}
          {e.note && <div>Note : {e.note}</div>}
          {e.status === 'retiree' && <div style={{ color: '#DC2626' }}>Retirée : {e.removed_reason}</div>}
          {e.status === 'remboursee' && <div style={{ color: '#059669' }}>Remboursée le {dfr(e.reimbursed_at)}</div>}
          {e.status === 'active' && <>
            <input value={reason} onChange={ev => setReason(ev.target.value)} placeholder="Raison du retrait (l'employé la voit)" />
            <button className="btn-secondary" disabled={busy || !reason.trim()} onClick={() => act(() => api.post(`/v1/mobile/admin/expenses/${e.id}/remove`, { reason }))}>Retirer cette dépense</button>
          </>}
          {e.status === 'retiree' && <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn-secondary" disabled={busy} onClick={() => act(() => api.post(`/v1/mobile/admin/expenses/${e.id}/restore`))}>Rétablir</button>
            <button className="btn-secondary" style={{ color: '#DC2626' }} disabled={busy} onClick={async () => {
              if (await askConfirm('Supprimer pour de bon cette dépense retirée ? Son déplacement (points GPS) ou la photo du reçu sont effacés aussi.', { danger: true }))
                act(() => api.delete(`/v1/mobile/admin/expenses/${e.id}`))
            }}>Supprimer pour de bon</button>
          </div>}
          {msg && <div style={{ color: '#DC2626' }}>{msg}</div>}
        </div>
      </div>}
    </div>
  )
}

export default function EmployeeAppExpenses({ employee, onChanged }) {
  const uid = employee.user_id
  const [filter, setFilter] = useState('active')
  const [data, setData] = useState(null)
  const [open, setOpen] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const today = iso(new Date())
  const [rep, setRep] = useState({ start: `${new Date().getFullYear()}-01-01`, end: today })
  const load = () => uid && api.get('/v1/mobile/expenses', { params: { user_id: uid } }).then(r => setData(r.data)).catch(x => setData({ error: err(x) }))
  useEffect(() => { load() }, [uid])
  if (!uid) return null
  const items = (data?.items || []).filter(e => !filter || e.status === filter)
  const pending = (data?.items || []).filter(e => e.status === 'active')
  const owedNow = pending.filter(e => e.reimbursable && (e.kind === 'km' || e.confirmed)).reduce((s, e) => s + (e.amount || 0), 0)
  const unverified = pending.filter(e => e.kind === 'recu' && !e.confirmed).length

  async function reimburse() {
    const start = pending.map(e => e.date).sort()[0]
    if (!await askConfirm(`Marquer remboursées toutes les dépenses de l'app de ${employee.first_name} en attente (${money(owedNow)}) ? Chacune est écrite dans les livres (Achats › Dépenses, « Remboursement d'employé »).`
      + (unverified ? ` ${unverified} reçu(s) pas encore vérifié(s) restent de côté.` : ''))) return
    setBusy(true); setMsg(null)
    try {
      const r = await api.post('/v1/mobile/admin/reimburse', { user_id: uid, start, end: today })
      setMsg({ ok: true, text: `${r.data.rembourses} dépense(s) remboursée(s), ${money(r.data.montant)} ; ${r.data.ecritures} écriture(s) dans les livres.` })
      load(); onChanged?.()
    } catch (x) { setMsg({ ok: false, text: err(x) }) } finally { setBusy(false) }
  }
  async function report(kind, fmt) {
    setMsg(null)
    try { await download(`/v1/mobile/export/${kind}.${fmt}`, { user_id: uid, start: rep.start, end: rep.end }, `${kind}_${rep.start}_${rep.end}.${fmt}`) }
    catch { setMsg({ ok: false, text: 'Rapport impossible à produire' }) }
  }

  return (
    <InlineBox>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
        <h3 className="modal-title" style={{ margin: 0 }}>📱 Dépenses de l'app</h3>
        <div className="filter-tabs" style={{ marginBottom: 0 }}>
          {FILTERS.map(([k, l]) => <button key={k} className={`filter-tab${filter === k ? ' active' : ''}`} onClick={() => { setFilter(k); setOpen(null) }}>
            {l}{k === 'active' && pending.length ? ` (${pending.length})` : ''}</button>)}
        </div>
        <div style={{ flex: 1 }} />
        {owedNow > 0 && <button className="btn-primary" disabled={busy} onClick={reimburse}>Marquer remboursé ({money(owedNow)})</button>}
      </div>
      {msg && <div style={{ color: msg.ok ? '#059669' : '#DC2626', fontSize: 13, marginBottom: 8 }}>{msg.text}</div>}
      {!data && <div className="loading">Chargement…</div>}
      {data?.error && <div style={{ color: '#DC2626', fontSize: 13 }}>{data.error}</div>}
      {data && !data.error && !items.length && <div style={{ fontSize: 13, color: 'var(--c-faint)', padding: '6px 0' }}>Aucune dépense.</div>}
      {items.map(e => <Row key={e.id} e={e} open={open === e.id} onToggle={() => setOpen(o => (o === e.id ? null : e.id))} onChanged={() => { load(); onChanged?.() }} />)}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 14, paddingTop: 12, borderTop: '1px solid var(--c-surface-3)', fontSize: 13 }}>
        <b>Rapports</b> du
        <input type="date" value={rep.start} onChange={ev => setRep({ ...rep, start: ev.target.value })} style={{ width: 'auto' }} /> au
        <input type="date" value={rep.end} onChange={ev => setRep({ ...rep, end: ev.target.value })} style={{ width: 'auto' }} />
        <span style={{ marginLeft: 8 }}>Kilométrage :</span>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => report('kilometrage', 'pdf')}>PDF</button>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => report('kilometrage', 'csv')}>CSV</button>
        <span style={{ marginLeft: 8 }}>Reçus :</span>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => report('recus', 'pdf')}>PDF</button>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => report('recus', 'csv')}>CSV</button>
      </div>
    </InlineBox>
  )
}
