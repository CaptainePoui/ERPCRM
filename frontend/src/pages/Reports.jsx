// Rapports (TASK-006.44, Philippe 2026-12-01 : « un rapport sur leur consommation de minutes gratuites à partir de la
// portion Rapport à ajouter entre Agenda et Serveur »). Premier rapport : minutes de support incluses avec les services
// de la facture récurrente (core/support_minutes.py), une ligne par compagnie, détail des mois et des tickets au clic.
import { Fragment, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'

const REPORTS = [{ key: 'minutes', label: 'Minutes incluses' }]

function Bar({ used, total }) {
  const pct = total ? Math.min(100, Math.round(used / total * 100)) : 0
  const color = pct >= 100 ? '#DC2626' : pct >= 75 ? '#D97706' : '#059669'
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div style={{ width: 120, height: 8, borderRadius: 4, background: 'var(--c-surface-3)', overflow: 'hidden' }}>
        <div style={{ width: `${pct}%`, height: '100%', background: color }} />
      </div>
      <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>{pct} %</span>
    </div>
  )
}

function CompanyCycles({ companyId }) {
  const [data, setData] = useState(null)
  const navigate = useNavigate()
  useEffect(() => { api.get(`/v1/reports/support-minutes/${companyId}`).then(r => setData(r.data)).catch(() => setData({ cycles: [] })) }, [companyId])
  if (!data) return <div className="loading">Chargement...</div>
  if (!data.cycles.length) return <div style={{ color: 'var(--c-faint)', fontSize: 13 }}>Aucune minute prise.</div>
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {data.cycles.map(c => (
        <div key={c.cycle_start} style={{ fontSize: 13 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>
            Du {c.cycle_start} au {c.last_day} — {c.used_minutes} min prises sur {c.allowance_minutes} (reste {c.remaining_minutes} min)
          </div>
          {c.tickets.length === 0
            ? <div style={{ color: 'var(--c-faint)', paddingLeft: 12 }}>Aucun ticket.</div>
            : c.tickets.map((t, i) => (
              <div key={i} style={{ display: 'flex', gap: 12, padding: '3px 0 3px 12px', borderBottom: '1px solid var(--c-surface-3)' }}>
                <span style={{ color: 'var(--c-muted)', minWidth: 90 }}>{new Date(t.at).toLocaleDateString('fr-CA')}</span>
                <a style={{ cursor: 'pointer', color: 'var(--brand)', minWidth: 80 }} onClick={() => navigate(`/tickets/${t.ticket_id}`)}>{t.number}</a>
                <span style={{ flex: 1 }}>{t.title}{t.company_id !== companyId && <span style={{ color: 'var(--c-muted)' }}> — {t.company_name}</span>}</span>
                <strong>{t.minutes} min</strong>
                <span style={{ minWidth: 110, textAlign: 'right' }}>
                  {t.invoice_id ? <a style={{ cursor: 'pointer', color: 'var(--brand)' }} onClick={() => navigate(`/invoices/${t.invoice_id}`)}>Facture {t.invoice_number}</a>
                    : <span style={{ color: 'var(--c-faint)' }}>sans facture</span>}
                </span>
              </div>
            ))}
        </div>
      ))}
    </div>
  )
}

function SupportMinutesReport() {
  const [data, setData] = useState(null)
  const [open, setOpen] = useState(null)
  const navigate = useNavigate()
  useEffect(() => { api.get('/v1/reports/support-minutes').then(r => setData(r.data)).catch(() => setData({ rows: [] })) }, [])
  if (!data) return <div className="loading">Chargement...</div>
  const tot = data.rows.reduce((s, r) => ({ a: s.a + r.allowance_minutes, u: s.u + r.used_minutes }), { a: 0, u: 0 })
  return (
    <div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, margin: '0 0 14px' }}>
        Chaque service coché « donne des minutes de support » au catalogue donne {data.per_service} min par mois quand il est
        sur la facture récurrente du client. Le mois de chaque client commence au jour de sa facturation. Les tickets facturables
        prennent ces minutes au moment de leur facturation, avant l'arrondi. Total ce mois-ci : {tot.u} min prises sur {tot.a}.
      </p>
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr>
            <th>Compagnie</th><th>Services</th><th>Mois en cours</th><th style={{ textAlign: 'right' }}>Incluses</th>
            <th style={{ textAlign: 'right' }}>Prises</th><th style={{ textAlign: 'right' }}>Restantes</th><th>Utilisation</th><th style={{ textAlign: 'right' }}>Tickets</th>
          </tr></thead>
          <tbody>
            {data.rows.length === 0 && <tr><td colSpan={8} className="empty-row">Aucune compagnie avec des minutes incluses</td></tr>}
            {data.rows.map(r => (
              <Fragment key={r.company_id}>
                <tr className="clickable-row" onClick={() => setOpen(o => o === r.company_id ? null : r.company_id)}>
                  <td><a style={{ color: 'var(--brand)', cursor: 'pointer' }} onClick={e => { e.stopPropagation(); navigate(`/companies/${r.company_id}`) }}>{r.company_name}</a>
                    {r.shared_with.length > 1 && <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>Partagé : {r.shared_with.map(x => x.name).join(', ')}</div>}</td>
                  <td>{r.services}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>{r.cycle_start} → {r.last_day}</td>
                  <td style={{ textAlign: 'right' }}>{r.allowance_minutes} min</td>
                  <td style={{ textAlign: 'right' }}>{r.used_minutes} min</td>
                  <td style={{ textAlign: 'right', fontWeight: 600 }}>{r.remaining_minutes} min</td>
                  <td><Bar used={r.used_minutes} total={r.allowance_minutes} /></td>
                  <td style={{ textAlign: 'right' }}>{r.tickets} {open === r.company_id ? '▾' : '▸'}</td>
                </tr>
                {open === r.company_id && (
                  <tr><td colSpan={8} style={{ background: 'var(--c-surface-2)' }}><CompanyCycles companyId={r.company_id} /></td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export default function Reports() {
  const [tab, setTab] = useState('minutes')
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Rapports</h1>
          <p className="page-sub">Consommation et suivi</p>
        </div>
      </div>
      <div className="filter-tabs" style={{ display: 'flex', gap: 4, marginBottom: 16 }}>
        {REPORTS.map(r => <button key={r.key} type="button" className={`filter-tab${tab === r.key ? ' active' : ''}`} onClick={() => setTab(r.key)}>{r.label}</button>)}
      </div>
      {tab === 'minutes' && <SupportMinutesReport />}
    </div>
  )
}
