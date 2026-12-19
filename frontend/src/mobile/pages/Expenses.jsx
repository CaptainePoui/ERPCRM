// Mes dépenses (employé) et détail d'une dépense (tracé du déplacement, photo du reçu). Retrait, remboursement : dans l'ERP.
import { Suspense, lazy, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import mapi, { errMsg, fileUrl } from '../mapi'
import { BackTitle, Loading, dateFr, dateTime, expenseStatus, km, money, useLoad } from '../common'

const TripMap = lazy(() => import('./TripMap'))

export function ExpenseRow({ e, showUser, pendingList }) {
  return (
    <Link to={e.kind === 'recu' && !e.confirmed && e.status === 'active' ? `/m/recu/${e.id}` : `/m/depense/${e.id}`} className="m-row" style={e.status === 'retiree' ? { opacity: .6 } : {}}>
      <span>{e.kind === 'km' ? '🚗' : '🧾'}</span>
      <div className="m-grow">
        <div className="t">{e.kind === 'km' ? `${km(e.km)}${e.km_corrected != null ? ' (corrigé)' : ''}` : (e.vendor || 'Reçu')}</div>
        <div className="s">{dateFr(e.date)}{showUser ? ` · ${e.user}` : ''}{e.company ? ` · ${e.company}` : ''}{e.kind === 'recu' && !e.reimbursable ? ' · carte de l\'entreprise' : ''}</div>
        {e.status === 'retiree' && <div className="s" style={{ color: 'var(--m-red)' }}>Retirée : {e.removed_reason}</div>}
      </div>
      <div style={{ textAlign: 'right' }}><b style={e.status === 'retiree' ? { textDecoration: 'line-through' } : {}}>{money(e.amount)}</b>{!(pendingList && e.status === 'active') && <div>{expenseStatus(e)}</div>}
        {e.rate_to_confirm && e.status === 'active' && <span className="m-chip orange">taux à confirmer</span>}</div>
    </Link>
  )
}

// Mes dépenses (TASK-064.2, Philippe 2026-12-17 : « ça fait combien de temps que je me suis pas fait rembourser, en haut
// au complet… mes dépenses de kilomètres, mes dépenses de factures… je veux le total, pas les 2 ») : en haut, tout ce que
// Simple IP lui doit (app + avant l'app, UN seul total) et depuis quand il n'a pas été remboursé ; deux cases (kilométrage,
// factures) et la liste des dépenses de l'app pas encore remboursées, la plus récente d'abord. Tout repart à zéro après
// un remboursement. Rapports et remboursements : dans l'ERP.
function sinceText(iso) {
  const d = Math.max(0, Math.round((Date.now() - new Date(iso + 'T12:00:00').getTime()) / 86400000))
  return d === 0 ? "aujourd'hui" : d === 1 ? 'hier' : `il y a ${d} jours`
}

export default function Expenses() {
  const { data, error } = useLoad('/expenses?pending=true')
  if (!data) return <Loading error={error} />
  const t = data.totals
  const items = data.items
  const oldest = items.length ? items[items.length - 1].date : null
  return (
    <div>
      <div className="m-kpi" style={{ marginBottom: 10, padding: '18px 16px', background: 'var(--m-blue)', color: '#fff' }}>
        <small style={{ color: '#fff', opacity: .85 }}>Simple IP te doit</small>
        <b style={{ fontSize: 34 }}>{money(data.owed?.total)}</b>
        <div style={{ fontSize: 15, marginTop: 4 }}>
          {data.last_reimbursed ? <>Dernier remboursement : <b>{sinceText(data.last_reimbursed)}</b> ({dateFr(data.last_reimbursed)})</>
            : oldest ? <>Jamais remboursé · dépense la plus vieille : <b>{sinceText(oldest)}</b></> : 'Jamais remboursé'}
        </div>
      </div>
      <div className="m-kpis" style={{ marginBottom: 12 }}>
        <div className="m-kpi"><small>🚗 Kilométrage</small><b>{money(t.km_amount)}</b><small>{km(t.km)}</small></div>
        <div className="m-kpi"><small>🧾 Factures</small><b>{money(t.receipts_owed)}</b><small>{items.filter(e => e.kind === 'recu').length} reçu(s)</small></div>
      </div>
      <div className="m-card">
        <h2>Pas encore remboursées</h2>
        {!items.length && <div className="m-muted">Aucune dépense en attente.</div>}
        {items.map(e => <ExpenseRow key={e.id} e={e} pendingList />)}
      </div>
    </div>
  )
}

export function ExpenseView({ user }) {
  const { id } = useParams()
  const { data: e, setData, error, reload } = useLoad(`/expenses/${id}`)
  const trip = useLoad(e?.trip_id ? `/trips/${e.trip_id}` : null, [e?.trip_id])
  const [corr, setCorr] = useState('')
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
      {/* Retirer / rétablir / supprimer : dans l'ERP, fiche de l'employé › Dépenses de l'app (TASK-064.1) */}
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
