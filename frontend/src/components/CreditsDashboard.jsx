// Tableau de bord des factures d'avoir (TASK-059) : ce mois-ci, mois passe, cette annee, pas encore appliques, brouillons,
// clients qui en ont recu le plus cette annee. Chiffres de GET /v1/invoices/credits-dashboard ; chaque carte filtre la liste.
import { useEffect, useState } from 'react'
import api from '../services/api'
import { useLiveRefresh } from '../services/live'
import { todayIso } from '../utils/date'
import DashStrip, { DashList, money } from './DashStrip'

const m0 = () => todayIso().slice(0, 8) + '01'
const p0 = () => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth() - 1, 1).toLocaleDateString('en-CA') }
const y0 = () => todayIso().slice(0, 5) + '01-01'

export default function CreditsDashboard({ active, onPick }) {
  const [d, setD] = useState(null)
  const load = () => api.get('/v1/invoices/credits-dashboard').then(r => setD(r.data)).catch(() => {})
  useEffect(() => { load() }, [])
  useLiveRefresh(['invoices', 'credit_allocations', 'client_refunds'], load)
  if (!d) return null
  const is = key => active?.key === key
  const pick = (key, label, extra) => onPick(is(key) ? null : { key, label, ...extra })
  return <DashStrip storageKey="creditsDashTab" tabs={[{ key: 'resume', label: 'Résumé', cards: [
    { key: 'mois', label: 'Avoirs ce mois-ci', value: money(d.month.amount), active: is('mois'), onClick: () => pick('mois', 'Avoirs ce mois-ci', { from: m0() }),
      sub: `${d.month.n} avoirs` },
    { key: 'prev', label: 'Mois passé', value: money(d.prev.amount), active: is('prev'), onClick: () => pick('prev', 'Avoirs du mois passé', { from: p0(), to: m0() }),
      sub: `${d.prev.n} avoirs` },
    { key: 'annee', label: 'Cette année', value: money(d.year.amount), active: is('annee'), onClick: () => pick('annee', 'Avoirs de cette année', { from: y0() }),
      sub: `${d.year.n} avoirs` },
    { key: 'open', label: 'Pas encore appliqués', value: money(d.open.amount), tone: d.open.n ? 'red' : undefined, active: is('open'),
      onClick: () => pick('open', 'Avoirs pas encore appliqués', { open: true }), sub: `${d.open.n} avoirs · ${d.drafts.n} brouillons` },
    { key: 'top', label: 'Clients (cette année)', children: <DashList rows={d.top.map(c => ({
      key: c.company_id, name: `${c.name} (${c.n})`, value: money(c.amount), active: is(`co:${c.company_id}`),
      onClick: () => pick(`co:${c.company_id}`, c.name, { from: y0(), companyId: c.company_id }) }))} /> },
  ] }]} />
}
