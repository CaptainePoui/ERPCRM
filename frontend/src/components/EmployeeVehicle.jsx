// Véhicule de compagnie de l'employé (TASK-064 D34 ; Philippe 2026-12-11 : « c'était pour le configurer dans mon employé
// et non pas dans l'application »). Se règle ici, dans la fiche de l'employé (Admin › Employés) ; l'app ne montre
// « Mon véhicule » qu'à l'employé qui en a un. Mêmes routes que l'ancienne page de l'app (/v1/mobile/admin/vehicles).
import { lazy, Suspense, useEffect, useState } from 'react'
import api from '../services/api'
import { InlineBox } from '../pages/Employees'

const TripMap = lazy(() => import('../mobile/pages/TripMap'))
const MOIS = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']
const km = n => `${new Intl.NumberFormat('fr-CA', { maximumFractionDigits: 1 }).format(n || 0)} km`
const money = n => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(n || 0)
const err = e => e.response?.data?.detail || 'Erreur'

// Tracé du déplacement en cours (relu toutes les 20 s, les points arrivent du téléphone toutes les ~15 s)
function LiveTrip({ id }) {
  const [t, setT] = useState(null)
  useEffect(() => {
    let on = true
    const read = () => api.get(`/v1/mobile/trips/${id}`).then(r => on && setT(r.data)).catch(() => {})
    read()
    const i = setInterval(read, 20000)
    return () => { on = false; clearInterval(i) }
  }, [id])
  if (!t) return <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Chargement du tracé…</div>
  return t.points.length > 1 ? <div style={{ height: 360, marginBottom: 10 }}><Suspense fallback={<div>Carte…</div>}><TripMap points={t.points} gaps={t.gaps} /></Suspense></div>
    : <div style={{ fontSize: 13, color: 'var(--c-faint)', marginBottom: 10 }}>Pas encore de points reçus.</div>
}

function Month({ m, title }) {
  const cell = (label, value, warn) => (
    <div style={{ flex: '1 1 140px' }}><div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase' }}>{label}</div>
      <div style={{ fontSize: 16, fontWeight: 700, color: warn ? '#D97706' : 'var(--c-text)' }}>{value}</div></div>
  )
  return (
    <div style={{ marginBottom: 10 }}>
      <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>{title}</div>
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
        {cell(`Km d'affaires (${m.trips} dépl.)`, km(m.business_km))}
        {cell('Essence', money(m.gas))}
        {cell('Km totaux (odomètre)', m.total_km != null ? km(m.total_km) : '—')}
        {cell('Km personnels', m.personal_km != null ? km(m.personal_km) : '—', m.personal_km > 0)}
      </div>
    </div>
  )
}

export default function EmployeeVehicle({ employee }) {
  const uid = employee.user_id
  const [list, setList] = useState(null)
  const [form, setForm] = useState(null)          // { id?, name, plate, pick } ; pick = id d'un véhicule libre à confier
  const [report, setReport] = useState(null)
  const [msg, setMsg] = useState(null)
  const [live, setLive] = useState(false)
  const load = () => api.get('/v1/mobile/admin/vehicles').then(r => setList(r.data)).catch(e => setMsg(err(e)))
  useEffect(() => { if (uid) load() }, [uid])

  if (!uid) return null                          // sans accès, pas d'app : rien à confier
  const mine = (list || []).find(v => v.assigned_user_id === uid)
  const free = (list || []).filter(v => !v.assigned_user_id && v.is_active)

  async function put(v, patch) {
    await api.put(`/v1/mobile/admin/vehicles/${v.id}`, { name: v.name, plate: v.plate, assigned_user_id: v.assigned_user_id, is_active: v.is_active, ...patch })
  }
  async function save() {
    setMsg(null)
    try {
      if (form.pick) await put(free.find(v => v.id === form.pick), { assigned_user_id: uid })
      else if (form.id) await put(mine, { name: form.name, plate: form.plate })
      else await api.post('/v1/mobile/admin/vehicles', { name: form.name, plate: form.plate, assigned_user_id: uid, is_active: true })
      setForm(null); load()
    } catch (e) { setMsg(err(e)) }
  }
  async function unassign() {
    setMsg(null)
    try { await put(mine, { assigned_user_id: null }); setReport(null); load() } catch (e) { setMsg(err(e)) }
  }
  async function openReport() {
    try { setReport((await api.get(`/v1/mobile/admin/vehicles/${mine.id}/report`, { params: { year: new Date().getFullYear() } })).data) } catch (e) { setMsg(err(e)) }
  }

  return (
    <InlineBox>
      <h3 className="modal-title">🚚 Véhicule de compagnie</h3>
      {msg && <div style={{ color: '#DC2626', fontSize: 13, marginBottom: 8 }}>{msg}</div>}
      {!list && !msg && <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Chargement…</div>}

      {list && !mine && !form && <>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 10 }}>Aucun véhicule de compagnie : ses déplacements lui sont remboursés au km.</div>
        <button className="btn-primary" style={{ fontSize: 13 }} onClick={() => setForm({ name: '', plate: '', pick: '' })}>+ Lui confier un véhicule</button>
      </>}

      {mine && !form && <>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 6 }}>
          <b style={{ fontSize: 15 }}>{mine.name}{mine.plate ? ` · ${mine.plate}` : ''}</b>
          <span style={{ flex: 1 }} />
          <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setForm({ id: mine.id, name: mine.name, plate: mine.plate || '' })}>Modifier</button>
          <button className="btn-secondary" style={{ fontSize: 12 }} onClick={unassign}>Lui retirer le véhicule</button>
        </div>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 10 }}>Ses déplacements vont au registre du véhicule (pas de remboursement au km) et il peut entrer l'essence en reçu. Km personnels = odomètre − km d'affaires.</div>
        {mine.odometer_due && <div style={{ color: '#D97706', fontSize: 13, marginBottom: 8 }}>Odomètre de ce mois pas encore entré dans l'app.</div>}
        {mine.open_trip && <div style={{ marginBottom: 8 }}>
          <span style={{ color: '#059669', fontSize: 13 }}>En déplacement depuis {new Date(mine.open_trip.since).toLocaleString('fr-CA', { dateStyle: 'short', timeStyle: 'short' })}</span>
          {!live && <button className="btn-secondary" style={{ fontSize: 12, marginLeft: 10 }} onClick={() => setLive(true)}>Voir le tracé en cours</button>}
          {live && <div style={{ marginTop: 8 }}><LiveTrip id={mine.open_trip.id} /></div>}
        </div>}
        <Month m={mine.this_month} title="Ce mois-ci" />
        <Month m={mine.last_month} title="Mois passé" />
        {!report && <button className="btn-secondary" style={{ fontSize: 12 }} onClick={openReport}>Rapport de l'année</button>}
        {report && <div style={{ marginTop: 10 }}>
          <div style={{ fontWeight: 600, marginBottom: 6 }}>{report.year} : affaires {km(report.totals.business_km)} · personnels {km(report.totals.personal_km)} · essence {money(report.totals.gas)}</div>
          {report.months.map(m => (
            <div key={m.month} style={{ display: 'flex', gap: 12, fontSize: 13, padding: '4px 0', borderBottom: '1px solid var(--c-surface-3)' }}>
              <span style={{ width: 90 }}>{MOIS[m.month - 1]}</span>
              <span>affaires {km(m.business_km)} · perso {m.personal_km != null ? km(m.personal_km) : '—'} · essence {money(m.gas)}</span>
            </div>
          ))}
          <button className="btn-secondary" style={{ fontSize: 12, marginTop: 8 }} onClick={() => setReport(null)}>Fermer le rapport</button>
        </div>}
      </>}

      {form && <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap' }}>
        {!form.id && free.length > 0 && <div className="form-group" style={{ margin: 0, flex: '1 1 220px' }}><label>Véhicule</label>
          <select value={form.pick} onChange={e => setForm({ ...form, pick: e.target.value })}>
            <option value="">Nouveau véhicule…</option>
            {free.map(v => <option key={v.id} value={v.id}>{v.name}{v.plate ? ` · ${v.plate}` : ''}</option>)}
          </select></div>}
        {!form.pick && <>
          <div className="form-group" style={{ margin: 0, flex: '1 1 220px' }}><label>Nom</label>
            <input value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="Ex. : Camion Ford blanc" /></div>
          <div className="form-group" style={{ margin: 0, width: 140 }}><label>Plaque</label>
            <input value={form.plate} onChange={e => setForm({ ...form, plate: e.target.value })} /></div>
        </>}
        <button className="btn-primary" disabled={!form.pick && !form.name.trim()} onClick={save}>Enregistrer</button>
        <button className="btn-secondary" onClick={() => { setForm(null); setMsg(null) }}>Annuler</button>
      </div>}
    </InlineBox>
  )
}
