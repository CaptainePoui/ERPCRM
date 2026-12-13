// Choisir un client et/ou un ticket liés (suivi interne seulement).
import { useEffect, useState } from 'react'
import mapi from '../mapi'

export default function LinkPicker({ companyId, companyName, ticketId, onChange }) {
  const [q, setQ] = useState('')
  const [res, setRes] = useState([])
  const [tickets, setTickets] = useState([])
  useEffect(() => {
    if (q.trim().length < 2) { setRes([]); return }
    const t = setTimeout(() => mapi.get('/search', { params: { q } }).then(r => setRes(r.data.companies)).catch(() => {}), 200)
    return () => clearTimeout(t)
  }, [q])
  useEffect(() => {
    if (!companyId) { setTickets([]); return }
    mapi.get(`/companies/${companyId}`).then(r => setTickets(r.data.tickets)).catch(() => setTickets([]))
  }, [companyId])
  return (
    <div>
      <div className="m-field"><span>Client (optionnel)</span>
        {companyId ? (
          <div className="m-row" style={{ cursor: 'default' }}>
            <span>🏢</span><div className="m-grow"><div className="t">{companyName || 'Client choisi'}</div></div>
            <button type="button" className="m-chip red" style={{ border: 0 }} onClick={() => onChange({ company_id: null, company_name: null, ticket_id: null })}>Retirer</button>
          </div>
        ) : (
          <>
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="Rechercher une entreprise" />
            {res.map(c => (
              <div key={c.id} className="m-row" onClick={() => { onChange({ company_id: c.id, company_name: c.name, ticket_id: null }); setQ(''); setRes([]) }}>
                <span>🏢</span><div className="m-grow"><div className="t">{c.name}</div></div>
              </div>
            ))}
          </>
        )}
      </div>
      {companyId && (
        <label className="m-field"><span>Ticket (optionnel)</span>
          <select value={ticketId || ''} onChange={e => onChange({ company_id: companyId, company_name: companyName, ticket_id: e.target.value || null })}>
            <option value="">— Aucun —</option>
            {tickets.map(t => <option key={t.id} value={t.id}>{t.number} {t.title}</option>)}
          </select></label>
      )}
    </div>
  )
}
