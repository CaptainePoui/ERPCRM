// Véhicules de compagnie (TASK-064, D34) : « Mon véhicule » pour l'employé (odomètre, registre du mois) et la gestion
// (odomètre, km du mois). La gestion est dans ERPCRM, fiche de l'employé (components/EmployeeVehicle.jsx).
import { useState } from 'react'
import mapi, { errMsg } from '../mapi'
import { Loading, dateFr, dateTime, km, money, useLoad } from '../common'

const MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']

function MonthLine({ m, title }) {
  return (
    <div className="m-card">
      <h3 style={{ marginTop: 0 }}>{title || `${MOIS[m.month - 1]} ${m.year}`}</h3>
      <div className="m-kpis">
        <div className="m-kpi"><small>Km d'affaires ({m.trips} dépl.)</small><b>{km(m.business_km)}</b></div>
        <div className="m-kpi"><small>Essence</small><b>{money(m.gas)}</b></div>
        <div className="m-kpi"><small>Km totaux (odomètre)</small><b>{m.total_km != null ? km(m.total_km) : '—'}</b></div>
        <div className="m-kpi"><small>Km personnels</small><b style={m.personal_km > 0 ? { color: 'var(--m-orange)' } : {}}>{m.personal_km != null ? km(m.personal_km) : '—'}</b></div>
      </div>
      {m.total_km == null && <div className="m-muted" style={{ fontSize: 13, marginTop: 6 }}>Km totaux et personnels : il faut le relevé de ce mois et celui du mois suivant.</div>}
    </div>
  )
}

export function MyVehicle() {
  const { data, error, reload } = useLoad('/vehicle')
  const [odo, setOdo] = useState('')
  const [msg, setMsg] = useState(null)
  if (!data) return <Loading error={error} />
  if (!data.vehicle) return <div className="m-card m-muted">Aucun véhicule de compagnie ne t'est confié.</div>
  const v = data.vehicle
  async function save() {
    setMsg(null)
    try { await mapi.post('/vehicle/odometer', { km: Number(String(odo).replace(/\s/g, '')) }); setOdo(''); setMsg({ ok: true, t: 'Odomètre enregistré' }); reload() }
    catch (e) { setMsg({ ok: false, t: errMsg(e) }) }
  }
  return (
    <div>
      <div className="m-card"><h2>🚚 {v.name}</h2>{v.plate && <div className="m-muted">Plaque {v.plate}</div>}
        <div className="m-muted" style={{ fontSize: 14, marginTop: 6 }}>Tes déplacements vont au registre de ce véhicule (pas de remboursement au km). L'essence se met en reçu, catégorie « Essence ».</div></div>
      {msg && <div className={msg.ok ? 'm-ok' : 'm-err'}>{msg.t}</div>}
      <div className="m-card">
        <h2>Odomètre</h2>
        {data.odometer_due && <div className="m-warn">Entre l'odomètre pour ce mois-ci (le chiffre au tableau de bord).</div>}
        <label className="m-field"><span>Km au tableau de bord aujourd'hui</span>
          <input type="number" inputMode="numeric" value={odo} onChange={e => setOdo(e.target.value)} placeholder={data.readings[0] ? `Dernier : ${data.readings[0].km}` : 'Ex. : 84250'} /></label>
        <button className="m-btn small" disabled={!odo} onClick={save}>Enregistrer</button>
        {data.readings.map(r => <div key={r.date} className="m-row" style={{ cursor: 'default', minHeight: 44 }}><div className="m-grow">{dateFr(r.date)}</div><b>{r.km.toLocaleString('fr-CA')} km</b></div>)}
      </div>
      <MonthLine m={data.month} title="Ce mois-ci" />
      <div className="m-card">
        <h2>Registre du mois</h2>
        {!data.trips.length && <div className="m-muted">Aucun déplacement ce mois-ci.</div>}
        {data.trips.map(t => (
          <div key={t.id} className="m-row" style={{ cursor: 'default' }}>
            <div className="m-grow"><div className="t">{t.company || t.motive || 'Déplacement'}{t.ticket ? ` · ${t.ticket}` : ''}</div><div className="s">{dateTime(t.at)}</div></div>
            <b>{km(t.km)}</b>
          </div>
        ))}
      </div>
    </div>
  )
}
