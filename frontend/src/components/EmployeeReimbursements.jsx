// Ce qu'on doit à l'employé (Philippe 2026-12-12 : « je vois rien que les remboursements de ma nouvelle application…
// je vais bientôt me rembourser, ça serait intéressant d'avoir la bonne valeur ») : app + avant l'app (compte de
// remboursement des livres), par année. Lu par /v1/employees/{id}/reimbursements (privilège Salaires, sinon rien).
// Rapports : registre de kilométrage de l'app (PDF / CSV) par année, celui que l'app produit déjà.
import { useEffect, useState } from 'react'
import api from '../services/api'
import { InlineBox } from '../pages/Employees'

const money = n => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(n || 0)

function Years({ years, empty }) {
  if (!years?.length) return <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>{empty}</div>
  return (
    <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
      <thead><tr style={{ color: 'var(--c-muted)', textAlign: 'right' }}>
        <th style={{ textAlign: 'left', padding: '4px 0' }}>Année</th><th>Dépenses</th><th>Total</th><th>Reste à rembourser</th></tr></thead>
      <tbody>{years.map(y => (
        <tr key={y.year} style={{ borderTop: '1px solid var(--c-surface-3)', textAlign: 'right' }}>
          <td style={{ textAlign: 'left', padding: '4px 0' }}>{y.year}</td><td>{y.n}</td><td>{money(y.total)}</td>
          <td style={{ fontWeight: y.remaining > 0 ? 700 : 400, color: y.remaining > 0 ? '#D97706' : 'var(--c-faint)' }}>{money(y.remaining)}</td>
        </tr>))}</tbody>
    </table>
  )
}

export default function EmployeeReimbursements({ employee }) {
  const [d, setD] = useState(undefined)
  const [year, setYear] = useState(new Date().getFullYear())
  const [err, setErr] = useState(null)
  useEffect(() => {
    if (!employee.user_id) return
    api.get(`/v1/employees/${employee.contact_id}/reimbursements`).then(r => setD(r.data)).catch(() => setD(null))
  }, [employee.contact_id, employee.user_id])
  if (!employee.user_id || !d) return null          // sans accès, ou sans le privilège Salaires
  async function report(fmt) {
    setErr(null)
    try {
      const r = await api.get(`/v1/mobile/export/kilometrage.${fmt}`, { params: { user_id: employee.user_id, start: `${year}-01-01`, end: `${year}-12-31` }, responseType: 'blob' })
      const url = URL.createObjectURL(r.data)
      const a = Object.assign(document.createElement('a'), { href: url, download: `kilometrage_${year}.${fmt}` })
      document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 5000)
    } catch { setErr('Rapport impossible à produire') }
  }
  const b = d.before
  return (
    <InlineBox>
      <h3 className="modal-title">🚗 Dépenses à lui rembourser</h3>
      <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', marginBottom: 12 }}>
        <div><div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase' }}>Reste à rembourser</div>
          <div style={{ fontSize: 22, fontWeight: 800, color: d.total > 0 ? '#D97706' : 'var(--c-text)' }}>{money(d.total)}</div>
          <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>{d.n} dépense{d.n > 1 ? 's' : ''}</div></div>
        {b.charges_total > 0 && <div><div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase' }}>Avant l'app</div>
          <div style={{ fontSize: 15, fontWeight: 700 }}>{money(b.charges_total)} dépensés · {money(b.repaid_total)} remboursés</div>
          <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>reste {money(b.total)} ({b.n} dépense{b.n > 1 ? 's' : ''})</div></div>}
        <div><div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase' }}>App</div>
          <div style={{ fontSize: 15, fontWeight: 700 }}>reste {money(d.app.total)}</div>
          <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>{d.app.n} dépense{d.app.n > 1 ? 's' : ''}</div></div>
      </div>
      <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 12 }}>Un virement de remboursement relié dans Banque couvre les plus vieilles dépenses d'abord ; le reste se met à jour tout seul.</div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 20 }}>
        <div><div style={{ fontWeight: 600, marginBottom: 4 }}>App</div><Years years={d.app.years} empty="Aucune dépense dans l'app." /></div>
        {b.years.length > 0 && <div><div style={{ fontWeight: 600, marginBottom: 4 }}>Avant l'app</div><Years years={b.years} /></div>}
      </div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 14 }}>
        <span style={{ fontSize: 13 }}>Registre de kilométrage de l'app :</span>
        <select value={year} onChange={e => setYear(Number(e.target.value))} style={{ width: 'auto' }}>
          {Array.from({ length: 3 }, (_, i) => new Date().getFullYear() - i).map(y => <option key={y} value={y}>{y}</option>)}
        </select>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => report('pdf')}>PDF</button>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => report('csv')}>CSV</button>
        {err && <span style={{ color: '#DC2626', fontSize: 13 }}>{err}</span>}
      </div>
    </InlineBox>
  )
}
