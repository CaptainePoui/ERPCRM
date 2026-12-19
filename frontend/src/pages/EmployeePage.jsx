// Page d'un employé (TASK-007.6, Philippe 2026-12-10 : « pourquoi tu ne mets pas juste un bouton Modifier et là tu
// donnes accès à toute une page ») : son petit tableau de bord, puis tout ce qui le concerne, l'un sous l'autre, sans
// fenêtre : accès au gestionnaire ERPCRM (connexion, rôle, téléphone), courriels et signature, agenda, voix, salaire.
import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import api from '../services/api'
import { can } from '../utils/privileges'
import EmployeeAccess from '../components/EmployeeAccess'
import VoiceSection from '../components/VoiceSection'
import EmployeeVehicle from '../components/EmployeeVehicle'
import EmployeeReimbursements from '../components/EmployeeReimbursements'
import EmployeeAppExpenses from '../components/EmployeeAppExpenses'   // TASK-064.1 : dépenses de l'app gérées ici
import { AgendaModal, EmployeeDash, InlineBox, SignatureModal } from './Employees'

const MONTHS = ['Jan', 'Fév', 'Mar', 'Avr', 'Mai', 'Jun', 'Jul', 'Aoû', 'Sep', 'Oct', 'Nov', 'Déc']
const fmt = n => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(n)

// Route /employees/:id (lien direct) : titre, tableau de bord, puis la fiche
export default function EmployeePage() {
  const { id } = useParams()
  return <EmployeeDetails id={id} page />
}

// La fiche de l'employé : en page (route) ou ouverte sous sa bannière dans la liste des employés (Philippe 2026-12-10 :
// « quand je fais Modifier ça met juste les détails plus bas, ça tasse les autres employés, et quand je le ferme on voit
// les autres employés »)
export function EmployeeDetails({ id, page = false, onChanged }) {
  const admin = can('administration', 'modifier')
  const [e, setE] = useState(null)
  const [missing, setMissing] = useState(false)
  const [users, setUsers] = useState([])
  const [allEmp, setAllEmp] = useState([])
  const [voip, setVoip] = useState([])
  const [dash, setDash] = useState(null)
  const [pays, setPays] = useState([])
  const [payForm, setPayForm] = useState({ amount: '', period_year: new Date().getFullYear(), period_month: new Date().getMonth() + 1, notes: '' })
  const [interac, setInterac] = useState({})
  const [msg, setMsg] = useState(null)
  const [rv, setRv] = useState(0)               // relit « Dépenses à lui rembourser » après un remboursement / retrait

  async function load() {
    const r = await api.get('/v1/employees')
    setAllEmp(r.data)
    const me = r.data.find(x => x.contact_id === id)
    if (!me) { setMissing(true); return }
    setE(me)
    api.get('/v1/employees/dashboard').then(d => setDash(d.data.find(x => x.contact_id === id) || null)).catch(() => {})
    if (can('salaires')) api.get('/v1/employees/payments').then(p => setPays(p.data.filter(x => x.employee_id === id))).catch(() => {})
    if (admin) api.get('/v1/admin/users').then(u => setUsers(u.data)).catch(() => {})
  }
  useEffect(() => {
    load()
    if (admin) api.get('/v1/settings/voip-servers').then(r => setVoip(r.data.servers.filter(x => x.provider === 'ucm'))).catch(() => {})
  }, [id])

  const back = admin ? '/admin?tab=employes' : '/employees'
  if (missing) return <div style={{ padding: 24 }}>Employé introuvable.{page && <> <Link to={back}>← Retour aux employés</Link></>}</div>
  if (!e) return <div className="loading">Chargement…</div>
  const linked = new Set(allEmp.map(x => x.user_id).filter(Boolean))
  const freeUsers = users.filter(u => !linked.has(u.id))
  const full = `${e.first_name} ${e.last_name}`.trim()

  async function addPay() {
    setMsg(null)
    try {
      await api.post('/v1/employees/payments', { employee_id: id, period_year: payForm.period_year, period_month: payForm.period_month,
        amount: parseFloat(payForm.amount), notes: payForm.notes || null })
      setPayForm({ ...payForm, amount: '', notes: '' }); load()
    } catch (err) { setMsg(err.response?.data?.detail || 'Erreur') }
  }
  async function markPaid(p) {
    await api.post(`/v1/employees/payments/${p.id}/pay`, { interac_confirmation: interac[p.id] || null }); load()
  }

  return (
    <div style={page ? { maxWidth: 1200 } : {}}>
      {page && <>
        <Link to={back} style={{ fontSize: 13 }}>← Employés</Link>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap', margin: '6px 0 12px' }}>
          <h2 style={{ fontSize: 24, fontWeight: 700, margin: 0 }}>{full}</h2>
          {e.email && <span style={{ color: 'var(--c-muted)' }}>{e.email}</span>}
        </div>
        {dash && <InlineBox><EmployeeDash d={dash} /></InlineBox>}
      </>}

      {admin && <EmployeeAccess employee={e} users={users} freeUsers={freeUsers} voipServers={voip} onChanged={() => { load(); onChanged?.() }} />}

      <SignatureModal employee={e} inline onSaved={() => { setMsg('✓ Courriels et signature enregistrés'); load() }} onClose={() => {}} />
      {msg && <div style={{ color: msg.startsWith('✓') ? '#059669' : '#DC2626', fontSize: 13, margin: '-8px 0 12px' }}>{msg}</div>}

      <AgendaModal employee={e} inline onClose={() => {}} />

      {admin && <EmployeeVehicle employee={e} />}
      <EmployeeReimbursements key={rv} employee={e} />
      {admin && <EmployeeAppExpenses employee={e} onChanged={() => setRv(v => v + 1)} />}

      <InlineBox>
        <h3 className="modal-title">🎙️ Voix</h3>
        <VoiceSection contactId={e.contact_id} name={full} framed={false} />
      </InlineBox>

      {can('salaires') && <InlineBox>
        <h3 className="modal-title">💵 Salaire</h3>
        <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', fontSize: 14, marginBottom: 12 }}>
          <span>Taux horaire : <b>{e.hourly_rate ? `${fmt(e.hourly_rate)}/h` : '—'}</b></span>
          <span>Salaire mensuel : <b>{e.monthly_salary ? `${fmt(e.monthly_salary)}/mois` : '—'}</b></span>
        </div>
        {pays.filter(p => p.status === 'a_payer').map(p => (
          <div key={p.id} style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', padding: '8px 0', borderBottom: '1px solid var(--c-surface-3)' }}>
            <span style={{ flex: 1 }}><b>À payer</b> · {MONTHS[p.period_month - 1]} {p.period_year}{p.notes ? ` · ${p.notes}` : ''}</span>
            <b>{fmt(p.amount)}</b>
            {can('salaires', 'modifier') && <>
              <input placeholder="No confirmation Interac" value={interac[p.id] || ''} onChange={ev => setInterac({ ...interac, [p.id]: ev.target.value })} style={{ width: 200 }} />
              <button className="btn-primary" style={{ fontSize: 12 }} onClick={() => markPaid(p)}>Marquer payé</button>
            </>}
          </div>
        ))}
        {pays.filter(p => p.status === 'paye').slice(0, 12).map(p => (
          <div key={p.id} style={{ display: 'flex', gap: 12, padding: '6px 0', fontSize: 13, color: 'var(--c-text-2)', borderBottom: '1px solid var(--c-surface-3)' }}>
            <span style={{ flex: 1 }}>{MONTHS[p.period_month - 1]} {p.period_year}</span><span>{fmt(p.amount)}</span>
            {p.interac_confirmation && <span style={{ color: 'var(--c-muted)' }}>#{p.interac_confirmation}</span>}
            <span style={{ color: '#059669', fontWeight: 600 }}>✓ Payé</span>
          </div>
        ))}
        {!pays.length && <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Aucune paie enregistrée.</div>}
        {can('salaires', 'modifier') && <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap', marginTop: 14 }}>
          <div className="form-group" style={{ margin: 0, width: 100 }}><label>Année</label>
            <input type="number" value={payForm.period_year} onChange={ev => setPayForm({ ...payForm, period_year: +ev.target.value })} /></div>
          <div className="form-group" style={{ margin: 0, width: 110 }}><label>Mois</label>
            <select value={payForm.period_month} onChange={ev => setPayForm({ ...payForm, period_month: +ev.target.value })}>{MONTHS.map((m, i) => <option key={i} value={i + 1}>{m}</option>)}</select></div>
          <div className="form-group" style={{ margin: 0, width: 140 }}><label>Montant ($)</label>
            <input type="number" step="0.01" value={payForm.amount} onChange={ev => setPayForm({ ...payForm, amount: ev.target.value })} /></div>
          <div className="form-group" style={{ margin: 0, flex: '1 1 200px' }}><label>Notes</label>
            <input value={payForm.notes} onChange={ev => setPayForm({ ...payForm, notes: ev.target.value })} /></div>
          <button className="btn-primary" disabled={!payForm.amount} onClick={addPay}>+ Salaire à payer</button>
        </div>}
      </InlineBox>}
    </div>
  )
}
