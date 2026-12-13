// Dépenses des employés (administrateur) : par employé et par période, remboursement par lot, exports CSV/PDF.
import { useMemo, useState } from 'react'
import mapi, { errMsg, fileUrl, freshAccess } from '../mapi'
import { Loading, money, useLoad } from '../common'
import { ExpenseRow, PeriodBar, Totals, periodRange } from './Expenses'

export default function AdminExpenses() {
  const { data: emps } = useLoad('/admin/employees')
  const [uid, setUid] = useState('')
  const [kind, setKind] = useState('mois')
  const [offset, setOffset] = useState(0)
  const [start, end, label] = useMemo(() => periodRange(kind, offset), [kind, offset])
  const q = uid ? `user_id=${uid}` : 'all_users=true'
  const { data, error, reload } = useLoad(`/expenses?${q}&start=${start}&end=${end}`)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  async function reimburse() {
    const emp = emps.find(e => e.id === uid)
    if (!window.confirm(`Marquer remboursées les dépenses actives de ${emp?.full_name} du ${start} au ${end} (${money(data.totals.to_reimburse)}) ?`)) return
    setBusy(true); setMsg(null)
    try {
      const r = await mapi.post('/admin/reimburse', { user_id: uid, start, end })
      setMsg({ ok: true, text: `${r.data.rembourses} dépense(s) remboursée(s), ${money(r.data.montant)} ; ${r.data.ecritures} écriture(s) dans les livres (Achats).`
        + (r.data.recus_non_verifies_ignores ? ` ${r.data.recus_non_verifies_ignores} reçu(s) pas encore vérifié(s) laissé(s) de côté.` : '') })
      reload()
    } catch (e) { setMsg({ ok: false, text: errMsg(e) }) } finally { setBusy(false) }
  }
  async function open(path) { await freshAccess(); window.open(fileUrl(path), '_blank') }
  const exp = (k, f) => `/export/${k}.${f}?start=${start}&end=${end}${uid ? `&user_id=${uid}` : ''}`
  return (
    <div>
      <label className="m-field"><span>Employé</span>
        <select value={uid} onChange={e => setUid(e.target.value)}>
          <option value="">Tous les employés</option>
          {(emps || []).map(e => <option key={e.id} value={e.id}>{e.full_name}</option>)}
        </select></label>
      <PeriodBar kind={kind} setKind={setKind} offset={offset} setOffset={setOffset} label={label} />
      {!data ? <Loading error={error} /> : (
        <>
          <Totals t={data.totals} />
          {msg && <div className={msg.ok ? 'm-ok' : 'm-err'}>{msg.text}</div>}
          {uid && data.totals.to_reimburse > 0 && <button className="m-btn green" disabled={busy} onClick={reimburse} style={{ marginBottom: 12 }}>
            Marquer remboursé ({money(data.totals.to_reimburse)})</button>}
          {!uid && <div className="m-muted" style={{ fontSize: 14, marginBottom: 10 }}>Choisis un employé pour rembourser un lot.</div>}
          <div className="m-card">
            <h2>Exports</h2>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <button className="m-btn sec small" onClick={() => open(exp('kilometrage', 'csv'))}>Kilométrage CSV</button>
              <button className="m-btn sec small" onClick={() => open(exp('kilometrage', 'pdf'))}>Kilométrage PDF</button>
              <button className="m-btn sec small" onClick={() => open(exp('recus', 'csv'))}>Reçus CSV</button>
              <button className="m-btn sec small" onClick={() => open(exp('recus', 'pdf'))}>Reçus PDF</button>
            </div>
          </div>
          <div className="m-card">
            {!data.items.length && <div className="m-muted">Aucune dépense sur cette période.</div>}
            {data.items.map(e => <ExpenseRow key={e.id} e={e} showUser={!uid} />)}
          </div>
        </>
      )}
    </div>
  )
}
