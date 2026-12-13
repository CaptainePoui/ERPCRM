// Arrêt d'un déplacement : motif, lien client/ticket (aussi après coup), note, km et montant avant de confirmer.
import { useEffect, useState } from 'react'
import { errMsg } from '../mapi'
import { km, money } from '../common'
import { currentTrip, previewStop, snapshot, stopTrip } from '../tracker'
import LinkPicker from './LinkPicker'

export default function StopTrip({ onClose, onDone }) {
  const t = currentTrip()
  const [motive, setMotive] = useState(t && t.kind !== 'rapide' ? 'ticket_client' : '')
  const [other, setOther] = useState('')
  const [link, setLink] = useState({ company_id: t?.company_id || null, company_name: t?.company_name || null, ticket_id: t?.ticket_id || null })
  const [note, setNote] = useState('')
  const [corr, setCorr] = useState('')
  const [pv, setPv] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [personal, setPersonal] = useState(false)     // D34 : véhicule de compagnie, mais pris l'auto personnelle
  const corrNum = corr === '' ? null : Number(String(corr).replace(',', '.'))
  useEffect(() => {
    let live = true
    const h = setTimeout(() => {
      previewStop(corrNum != null && !isNaN(corrNum) ? corrNum : null).then(r => { if (live) setPv(r) }).catch(e => { if (live) setErr(errMsg(e)) })
    }, corr ? 500 : 0)
    return () => { live = false; clearTimeout(h) }
  }, [corr])
  if (!t) { onClose(); return null }
  async function confirm() {
    if (!motive) { setErr('Choisis un motif'); return }
    if (motive === 'autre' && !other.trim()) { setErr('Précise le motif'); return }
    if (corrNum != null && (isNaN(corrNum) || corrNum < 0)) { setErr('Km invalide'); return }
    setBusy(true); setErr(null)
    try {
      const r = await stopTrip({ motive, motive_other: other, company_id: link.company_id, ticket_id: link.ticket_id, note, km_corrected: corrNum,
        use_personal_car: personal })
      onDone(pv?.vehicle && !personal ? 'vehicule' : (r.expense_id || null))
    } catch (e) { setErr(errMsg(e)); setBusy(false) }
  }
  // « Livraison » (2026-12-11, Philippe : « je choisis toujours Autre et je marque transport… si j'ai à aller porter quelque chose »)
  const M = [['ticket_client', 'Ticket / client'], ['livraison', 'Livraison (aller porter quelque chose)'], ['materiel', 'Achat / ramassage de matériel'], ['autre', 'Autre']]
  return (
    <div className="m-overlay">
      <div className="m-sheet">
        <h2>Arrêter le déplacement</h2>
        {pv?.vehicle && <div className="m-card" style={{ marginBottom: 10 }}>
          <b>🚚 {pv.vehicle.name}{pv.vehicle.plate ? ` (${pv.vehicle.plate})` : ''}</b>
          <div className="m-muted" style={{ fontSize: 14 }}>{personal ? 'Auto personnelle : remboursé au km comme d\'habitude.' : 'Véhicule de compagnie : le déplacement va au registre du véhicule, rien à rembourser.'}</div>
          <label className="m-row" style={{ minHeight: 48, borderBottom: 0 }}>
            <input type="checkbox" checked={personal} onChange={e => setPersonal(e.target.checked)} style={{ width: 22, height: 22 }} />
            <div className="m-grow">J'ai pris mon auto personnelle cette fois</div></label>
        </div>}
        <div className="m-kpis" style={{ marginBottom: 12 }}>
          <div className="m-kpi"><small>Km {pv?.km_corrected != null || corr ? 'retenus' : 'GPS'}</small><b>{pv && !pv.offline ? km(pv.km) : km(snapshot().km)}</b></div>
          <div className="m-kpi"><small>Montant</small><b>{pv?.vehicle && !personal ? 'Registre' : pv && !pv.offline ? (pv.montant != null ? money(pv.montant) : '—') : '…'}</b></div>
        </div>
        {pv?.offline && <div className="m-warn">Hors ligne : le montant sera calculé par le serveur à la synchronisation.</div>}
        {pv && !pv.offline && (!pv.vehicle || personal) && pv.taux_palier1 != null && <div className="m-muted" style={{ fontSize: 14, marginBottom: 10 }}>
          Taux {money(pv.taux_palier1)}/km{pv.km_palier2 > 0 ? ` (puis ${money(pv.taux_palier2)}/km au-delà de la limite annuelle)` : ''}
          {pv.km_estimes > 0 ? ` · dont ${km(pv.km_estimes)} estimés (suivi interrompu)` : ''}
          {pv.taux_a_confirmer ? ` · taux ${new Date().getFullYear()} à confirmer par l'administrateur` : ''}</div>}
        <div className="m-field"><span>Motif</span>
          {M.map(([v, l]) => (
            <label key={v} className="m-row" style={{ minHeight: 48 }}>
              <input type="radio" name="motive" checked={motive === v} onChange={() => setMotive(v)} style={{ width: 22, height: 22 }} />
              <div className="m-grow">{l}</div></label>
          ))}
        </div>
        {motive === 'autre' && <label className="m-field"><span>Précise</span><input value={other} onChange={e => setOther(e.target.value)} /></label>}
        <LinkPicker companyId={link.company_id} companyName={link.company_name} ticketId={link.ticket_id} onChange={setLink} />
        <label className="m-field"><span>Note (optionnelle)</span><textarea value={note} onChange={e => setNote(e.target.value)} /></label>
        <label className="m-field"><span>Corriger les km (si tu as oublié d'arrêter, par exemple)</span>
          <input type="number" inputMode="decimal" value={corr} onChange={e => setCorr(e.target.value)} placeholder={pv && !pv.offline ? String(pv.km_gps) : ''} /></label>
        {(!pv?.vehicle || personal) && <div className="m-muted" style={{ fontSize: 13, marginBottom: 10 }}>Le kilométrage est une dépense de Simple IP remboursée à toi ; il n'est jamais refacturé au client.</div>}
        {err && <div className="m-err">{err}</div>}
        <button className="m-btn green" disabled={busy} onClick={confirm}>{busy ? 'Enregistrement…' : 'Confirmer'}</button>
        <button className="m-btn sec" style={{ marginTop: 8 }} disabled={busy} onClick={onClose}>Continuer le déplacement</button>
      </div>
    </div>
  )
}
