// Mes dépenses (employé) et détail d'une dépense (tracé du déplacement, photo du reçu, retrait par l'administrateur).
import { Suspense, lazy, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import mapi, { errMsg, fileUrl } from '../mapi'
import { BackTitle, Loading, dateFr, dateTime, expenseStatus, km, money, useLoad } from '../common'

const TripMap = lazy(() => import('./TripMap'))

function iso(d) { return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10) }

export function periodRange(kind, offset = 0) {
  const now = new Date()
  if (kind === 'semaine') {
    const d = new Date(now); const dow = (d.getDay() + 6) % 7
    d.setDate(d.getDate() - dow + offset * 7)
    const e = new Date(d); e.setDate(d.getDate() + 6)
    return [iso(d), iso(e), `Semaine du ${d.toLocaleDateString('fr-CA', { day: 'numeric', month: 'long' })}`]
  }
  if (kind === 'mois') {
    const d = new Date(now.getFullYear(), now.getMonth() + offset, 1)
    const e = new Date(d.getFullYear(), d.getMonth() + 1, 0)
    return [iso(d), iso(e), d.toLocaleDateString('fr-CA', { month: 'long', year: 'numeric' })]
  }
  const y = now.getFullYear() + offset
  return [`${y}-01-01`, `${y}-12-31`, String(y)]
}

export function PeriodBar({ kind, setKind, offset, setOffset, label }) {
  return (
    <>
      <div className="m-tabs">
        {['semaine', 'mois', 'annee'].map(k => <button key={k} className={`m-tab ${kind === k ? 'on' : ''}`} onClick={() => { setKind(k); setOffset(0) }}>
          {{ semaine: 'Semaine', mois: 'Mois', annee: 'Année' }[k]}</button>)}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <button className="m-btn sec small" onClick={() => setOffset(offset - 1)}>‹</button>
        <b style={{ flex: 1, textAlign: 'center' }}>{label}</b>
        <button className="m-btn sec small" disabled={offset >= 0} onClick={() => setOffset(offset + 1)}>›</button>
      </div>
    </>
  )
}

export function Totals({ t }) {
  return (
    <div className="m-kpis" style={{ marginBottom: 12 }}>
      <div className="m-kpi"><small>Kilomètres</small><b>{km(t.km)}</b></div>
      <div className="m-kpi"><small>Kilométrage</small><b>{money(t.km_amount)}</b></div>
      <div className="m-kpi"><small>Reçus</small><b>{money(t.receipts_amount)}</b></div>
      <div className="m-kpi" style={{ background: 'var(--m-blue)', color: '#fff' }}><small style={{ color: '#fff', opacity: .85 }}>À rembourser</small><b>{money(t.to_reimburse)}</b></div>
    </div>
  )
}

export function ExpenseRow({ e, showUser }) {
  return (
    <Link to={e.kind === 'recu' && !e.confirmed && e.status === 'active' ? `/m/recu/${e.id}` : `/m/depense/${e.id}`} className="m-row" style={e.status === 'retiree' ? { opacity: .6 } : {}}>
      <span>{e.kind === 'km' ? '🚗' : '🧾'}</span>
      <div className="m-grow">
        <div className="t">{e.kind === 'km' ? `${km(e.km)}${e.km_corrected != null ? ' (corrigé)' : ''}` : (e.vendor || 'Reçu')}</div>
        <div className="s">{dateFr(e.date)}{showUser ? ` · ${e.user}` : ''}{e.company ? ` · ${e.company}` : ''}{e.kind === 'recu' && !e.reimbursable ? ' · carte de l\'entreprise' : ''}</div>
        {e.status === 'retiree' && <div className="s" style={{ color: 'var(--m-red)' }}>Retirée : {e.removed_reason}</div>}
      </div>
      <div style={{ textAlign: 'right' }}><b style={e.status === 'retiree' ? { textDecoration: 'line-through' } : {}}>{money(e.amount)}</b><div>{expenseStatus(e)}</div>
        {e.rate_to_confirm && e.status === 'active' && <span className="m-chip orange">taux à confirmer</span>}</div>
    </Link>
  )
}

export default function Expenses() {
  const [kind, setKind] = useState('mois')
  const [offset, setOffset] = useState(0)
  const [start, end, label] = useMemo(() => periodRange(kind === 'annee' ? 'annee' : kind, offset), [kind, offset])
  const { data, error } = useLoad(`/expenses?start=${start}&end=${end}`)
  return (
    <div>
      <PeriodBar kind={kind} setKind={setKind} offset={offset} setOffset={setOffset} label={label} />
      {!data ? <Loading error={error} /> : (
        <>
          <Totals t={data.totals} />
          <div className="m-card">
            {!data.items.length && <div className="m-muted">Aucune dépense sur cette période.</div>}
            {data.items.map(e => <ExpenseRow key={e.id} e={e} />)}
          </div>
        </>
      )}
    </div>
  )
}

export function ExpenseView({ user }) {
  const { id } = useParams()
  const nav = useNavigate()
  const { data: e, setData, error, reload } = useLoad(`/expenses/${id}`)
  const trip = useLoad(e?.trip_id ? `/trips/${e.trip_id}` : null, [e?.trip_id])
  const [corr, setCorr] = useState('')
  const [reason, setReason] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [showMap, setShowMap] = useState(false)
  if (!e) return <Loading error={error} />
  const mine = e.user_id === user?.id
  const canEdit = e.status === 'active' && (mine || user?.is_admin)
  async function act(fn) {
    setBusy(true); setErr(null)
    try { const r = await fn(); if (r?.data?.id) setData(r.data); else reload() } catch (x) { setErr(errMsg(x)) } finally { setBusy(false) }
  }
  const t = trip.data
  return (
    <div>
      <BackTitle>{e.kind === 'km' ? 'Déplacement' : (e.vendor || 'Reçu')} {expenseStatus(e)}</BackTitle>
      {e.status === 'retiree' && <div className="m-err">Retirée par l'administrateur : {e.removed_reason}</div>}
      {e.status === 'remboursee' && <div className="m-ok">Remboursée le {dateFr(e.reimbursed_at)}</div>}
      <div className="m-card">
        <div className="m-row" style={{ cursor: 'default' }}><div className="m-grow"><div className="s">Montant</div><div className="t" style={{ fontSize: 24 }}>{money(e.amount)}</div></div>
          <div className="m-muted">{dateFr(e.date)}{user?.is_admin && !mine ? <div>{e.user}</div> : null}</div></div>
        {e.kind === 'km' && <>
          <div className="m-row" style={{ cursor: 'default' }}><div className="m-grow"><div className="s">Km GPS</div><div className="t">{km(e.km_gps)}</div></div>
            {e.km_corrected != null && <div style={{ textAlign: 'right' }}><div className="s">Corrigé à la main</div><div className="t">{km(e.km_corrected)}</div></div>}</div>
          <div className="m-muted" style={{ fontSize: 14 }}>
            Taux ARC {e.rate_year} : {Number(e.rate_bonus) ? `${money(e.rate_cra_tier1)} + bonus ${money(e.rate_bonus)} = ` : ''}{money(e.rate_total_tier1)}/km
            {e.km_tier2 > 0 ? ` ; au-delà de la limite : ${money(e.rate_total_tier2)}/km (${km(e.km_tier2)})` : ''}
            {e.rate_to_confirm && <div className="m-chip orange" style={{ marginTop: 4 }}>Taux de l'année à confirmer (celui de l'année précédente est utilisé)</div>}
          </div>
          {t && <>
            <div className="m-muted" style={{ fontSize: 14, marginTop: 8 }}>
              {t.motive ? `Motif : ${t.motive}${t.motive_other ? ` — ${t.motive_other}` : ''}` : ''}{t.ticket ? ` · Ticket : ${t.ticket}` : ''}
              {t.estimated_km > 0 ? ` · ${km(t.estimated_km)} estimés (suivi interrompu)` : ''}</div>
            {/* Carte seulement sur demande (Philippe 2026-12-11 : en LTE faible, la carte qui se chargeait empêchait de
                retirer la dépense ; « j'ai pas besoin de voir la map quand je veux retirer une dépense ») */}
            {t.points.length > 1 && !showMap && <button className="m-btn sec small" style={{ marginTop: 8 }} onClick={() => setShowMap(true)}>🗺️ Voir le tracé</button>}
            {t.points.length > 1 && showMap && <Suspense fallback={<div className="m-muted">Carte…</div>}><TripMap points={t.points} gaps={t.gaps} /></Suspense>}
          </>}
        </>}
        {e.kind === 'recu' && <>
          {e.has_file && (/pdf/.test(e.receipt_mime || '') ? <a className="m-btn sec" href={fileUrl(`/expenses/${id}/file`)} target="_blank" rel="noreferrer">Voir le PDF</a>
            : <a href={fileUrl(`/expenses/${id}/file`)} target="_blank" rel="noreferrer"><img className="m-photo" src={fileUrl(`/expenses/${id}/file`)} alt="Reçu" /></a>)}
          <div className="m-muted" style={{ marginTop: 8 }}>{e.category || 'Sans catégorie'} · Sous-total {money(e.subtotal)} · TPS {money(e.tps)} · TVQ {money(e.tvq)}
            · {e.reimbursable ? 'payé par l\'employé' : 'carte de l\'entreprise'}</div>
          {canEdit && <Link to={`/m/recu/${id}`} className="m-btn sec small" style={{ marginTop: 8 }}>Modifier</Link>}
        </>}
        {(e.company || e.ticket || e.note) && <div className="m-muted" style={{ marginTop: 8 }}>{[e.company, e.ticket, e.note].filter(Boolean).join(' · ')}</div>}
      </div>
      {err && <div className="m-err">{err}</div>}
      {e.kind === 'km' && canEdit && (
        <div className="m-card">
          <h2>Corriger les km</h2>
          <div className="m-muted" style={{ fontSize: 14, marginBottom: 8 }}>Le km GPS est gardé ; la correction est visible par l'administrateur.</div>
          <div style={{ display: 'flex', gap: 8 }}>
            <input className="m-search" type="number" inputMode="decimal" value={corr} onChange={x => setCorr(x.target.value)} placeholder={String(e.km)} />
            <button className="m-btn small" disabled={busy || corr === ''} onClick={() => act(() => mapi.put(`/expenses/${id}`, { km_corrected: Number(corr.replace(',', '.')) }))}>OK</button>
          </div>
          {e.km_corrected != null && <button className="m-btn sec small" style={{ marginTop: 8 }} disabled={busy}
            onClick={() => act(() => mapi.put(`/expenses/${id}`, { clear_km_correction: true }))}>Revenir au km GPS</button>}
        </div>
      )}
      {user?.is_admin && e.status === 'active' && (
        <div className="m-card">
          <h2>Retirer la dépense</h2>
          <div className="m-muted" style={{ fontSize: 14, marginBottom: 8 }}>Pas une suppression : elle reste visible, marquée « retirée », et l'employé voit la raison.</div>
          <input className="m-search" value={reason} onChange={x => setReason(x.target.value)} placeholder="Raison (obligatoire)" />
          <button className="m-btn red" style={{ marginTop: 8 }} disabled={busy || !reason.trim()} onClick={() => act(() => mapi.post(`/admin/expenses/${id}/remove`, { reason }))}>Retirer</button>
        </div>
      )}
      {user?.is_admin && e.status === 'retiree' && <button className="m-btn sec" disabled={busy} onClick={() => act(() => mapi.post(`/admin/expenses/${id}/restore`))}>Annuler le retrait</button>}
      {/* Nettoyage (Philippe 2026-12-11) : une dépense déjà retirée peut être effacée pour de bon, avec son trajet */}
      {user?.is_admin && e.status === 'retiree' && <button className="m-btn red" style={{ marginTop: 8 }} disabled={busy} onClick={async () => {
        if (!window.confirm(`Supprimer définitivement cette dépense${e.kind === 'km' ? ', son trajet et ses points GPS' : ' et la photo du reçu'} ? Impossible de revenir en arrière.`)) return
        setBusy(true); setErr(null)
        try { await mapi.delete(`/admin/expenses/${id}`); nav(-1) } catch (x) { setErr(errMsg(x)); setBusy(false) }
      }}>Supprimer définitivement</button>}
      {user?.is_admin && e.log && (
        <div className="m-card">
          <h2>Journal</h2>
          {e.log.map((l, i) => <div key={i} style={{ fontSize: 14, borderTop: '1px solid var(--m-line)', padding: '6px 0' }}>
            <b>{l.action.replace(/_/g, ' ')}</b> · {l.user || '—'} · {dateTime(l.at)}
            <div className="m-muted" style={{ wordBreak: 'break-word' }}>{Object.entries(l.details || {}).map(([k, v]) => `${k} : ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ')}</div>
          </div>)}
        </div>
      )}
    </div>
  )
}
