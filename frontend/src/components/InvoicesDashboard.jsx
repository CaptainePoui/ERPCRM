// Tableau de bord des factures (TASK-059, Philippe 2026-11-14 : « une fenêtre qui me permet de regarder ce que les clients
// me doivent, pouvoir cliquer dessus pour avoir accès aux factures dues, en retard, pas encore à terme… petite affaire cute
// et compacte, pas plus que la moitié de l'écran, et des petits onglets si tu as besoin de plus d'informations »).
// Chaque carte filtre la liste en dessous (onPick) ; les chiffres viennent de GET /v1/invoices/dashboard, en direct (TASK-058).
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import { useLiveRefresh } from '../services/live'

const money = v => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(v || 0)
const TABS = [['resume', 'Résumé'], ['age', 'Âge des retards'], ['mois', 'Ce mois-ci']]

function Card({ label, value, sub, tone, active, onClick, children }) {
  const Tag = onClick ? 'button' : 'div'      // une boite sans clic a elle (ex. « Qui doit le plus ») laisse passer les clics de ses lignes
  const color = tone === 'red' ? 'var(--c-on-red, #DC2626)' : tone === 'green' ? 'var(--c-on-green, #059669)' : 'var(--c-text)'
  return (
    <Tag type={onClick ? 'button' : undefined} onClick={onClick}
      style={{ flex: '1 1 0', minWidth: 0, textAlign: 'left', padding: '8px 12px', borderRadius: 10, cursor: onClick ? 'pointer' : 'default',
               background: active ? 'var(--c-tint-blue, rgba(37,99,235,.12))' : 'var(--c-surface)', color: 'var(--c-text)',
               border: `1px solid ${active ? 'var(--brand, #2563EB)' : 'var(--c-border)'}` }}>
      <div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase', letterSpacing: '.04em', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</div>
      {value != null && <div style={{ fontSize: 19, fontWeight: 700, color, whiteSpace: 'nowrap' }}>{value}</div>}
      {sub && <div style={{ fontSize: 12, color: 'var(--c-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{sub}</div>}
      {children}
    </Tag>
  )
}

export default function InvoicesDashboard({ active, onPick }) {
  const navigate = useNavigate()
  const [d, setD] = useState(null)
  const [tab, setTab] = useState(() => { try { return localStorage.getItem('invoicesDashTab') || 'resume' } catch { return 'resume' } })
  const load = () => api.get('/v1/invoices/dashboard').then(r => setD(r.data)).catch(() => {})
  useEffect(() => { load() }, [])
  useLiveRefresh(['invoices', 'client_payments', 'payment_allocations', 'credit_allocations'], load)
  function pickTab(t) { setTab(t); try { localStorage.setItem('invoicesDashTab', t) } catch { /* navigation privée */ } }
  if (!d) return null
  const is = key => active?.key === key
  const pick = (key, label, extra) => onPick(is(key) ? null : { key, label, ...extra })
  return (
    <div style={{ marginBottom: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', gap: 4 }}>
        {TABS.map(([k, l]) => (
          <button key={k} type="button" onClick={() => pickTab(k)}
            style={{ fontSize: 12, padding: '2px 10px', borderRadius: 12, cursor: 'pointer', border: '1px solid var(--c-border)',
                     background: tab === k ? 'var(--brand, #2563EB)' : 'transparent', color: tab === k ? '#fff' : 'var(--c-muted)' }}>{l}</button>
        ))}
      </div>
      {tab === 'resume' && <div style={{ display: 'flex', gap: 8 }}>
        <Card label="On vous doit" value={money(d.owed)} active={is('du')} onClick={() => pick('du', 'Factures dues')}
          sub={`${d.owed_n} factures · ${d.clients_owing} clients${d.troc ? ` · dont troc ${money(d.troc)}` : ''}`} />
        <Card label="En retard" value={money(d.overdue)} tone="red" active={is('retard')} onClick={() => pick('retard', 'En retard')}
          sub={`${d.overdue_n} factures échues`} />
        <Card label="À venir" value={money(d.upcoming)} active={is('avenir')} onClick={() => pick('avenir', 'Pas encore à terme')}
          sub={`${d.upcoming_n} factures${d.due_7_n ? ` · ${money(d.due_7)} dans 7 jours` : ''}`} />
        <Card label="Payé ce mois-ci" value={money(d.paid_month)} tone="green" onClick={() => navigate('/sales/payments')}
          sub={`mois passé ${money(d.paid_prev)}`} />
        {/* TASK-005.41 (Philippe 2026-12-16 : « je m'en fous qui doit le plus ») : 5e case = le troc, par compagnie */}
        <Card label="Troc" value={money(d.troc)} active={is('troc')} onClick={() => pick('troc', 'Troc')}>
          <div style={{ display: 'flex', flexDirection: 'column', marginTop: 2 }}>
            {d.troc_top.length === 0 && <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>aucune dette en troc</span>}
            {d.troc_top.slice(0, 3).map(c => (
              <span key={c.company_id} role="button" tabIndex={0} onClick={e => { e.stopPropagation(); pick(`troc:${c.company_id}`, `Troc · ${c.name}`, { companyId: c.company_id }) }}
                style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 12, cursor: 'pointer', padding: '0 2px', borderRadius: 4,
                         background: is(`troc:${c.company_id}`) ? 'var(--c-tint-blue, rgba(37,99,235,.12))' : 'transparent' }}>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.name}</span>
                <strong style={{ whiteSpace: 'nowrap' }}>{money(c.troc)}</strong>
              </span>))}
          </div>
        </Card>
      </div>}
      {tab === 'age' && <div style={{ display: 'flex', gap: 8 }}>
        {[['1_30', '1 à 30 jours'], ['31_60', '31 à 60 jours'], ['61_90', '61 à 90 jours'], ['90p', 'plus de 90 jours']].map(([k, l]) => (
          <Card key={k} label={`En retard de ${l}`} value={money(d.aging[k].amount)} tone={d.aging[k].amount ? 'red' : undefined} active={is(`age:${k}`)}
            onClick={() => pick(`age:${k}`, `En retard de ${l}`, { age: k })} sub={`${d.aging[k].n} factures`} />))}
      </div>}
      {tab === 'mois' && <div style={{ display: 'flex', gap: 8 }}>
        <Card label="Facturé ce mois-ci" value={money(d.issued_month)} sub="factures émises depuis le 1er" />
        <Card label="Payé ce mois-ci" value={money(d.paid_month)} tone="green" onClick={() => navigate('/sales/payments')} sub={`mois passé ${money(d.paid_prev)}`} />
        <Card label="Brouillons" value={d.drafts} active={is('brouillon')} onClick={() => pick('brouillon', 'Brouillons', { status: 'brouillon' })} sub="pas encore émis" />
        <Card label="Non transmises" value={d.not_sent} active={is('non_transmise')} onClick={() => pick('non_transmise', 'Non transmises', { status: 'non_transmise' })} sub="émises, pas encore envoyées" />
      </div>}
    </div>
  )
}
