import { useState, useEffect } from 'react'
import EntityLink from '../components/EntityLink'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import { CallButton } from '../components/Phone'
import { contrastText } from '../utils/color'
import './Companies.css'
import useTableSort from '../hooks/useTableSort'
import { SortTh } from '../components/SortableTable'

// TASK-057.1 : colonnes triables / filtrables
const COLUMNS = {
  name: { value: c => `${c.first_name} ${c.last_name}` },
  email: { value: c => c.email },
  phone: { value: c => c.phone || c.mobile },
  companies: { value: c => c.companies.map(co => co.company_name).join(' ') },
  pastilles: { value: c => c.statuses.map(s => s.name).join(' ') },
}

export default function Contacts() {
  const [contacts, setContacts] = useState([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const navigate = useNavigate()

  useEffect(() => {
    api.get('/v1/contacts').then(r => setContacts(r.data)).finally(() => setLoading(false))
  }, [])

  const filtered = contacts.filter(c => {
    const full = `${c.first_name} ${c.last_name}`.toLowerCase()
    return full.includes(search.toLowerCase()) || (c.primary_email || '').includes(search.toLowerCase())
  })
  const table = useTableSort(filtered, COLUMNS, 'contacts')

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Contacts</h1>
          <p className="page-sub">{contacts.length} contact{contacts.length !== 1 ? 's' : ''}</p>
        </div>
        <button className="btn-primary" onClick={() => navigate('/contacts/new')}>+ Nouveau contact</button>
      </div>

      <div className="page-toolbar">
        <input className="search-input" placeholder="Rechercher par nom ou courriel..." value={search} onChange={e => setSearch(e.target.value)} />
      </div>

      {loading ? <div className="loading">Chargement...</div> : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <SortTh t={table} k="name">Nom</SortTh>
                <SortTh t={table} k="email">Courriel</SortTh>
                <SortTh t={table} k="phone">Téléphone</SortTh>
                <SortTh t={table} k="companies">Compagnies</SortTh>
                <SortTh t={table} k="pastilles">Pastilles</SortTh>
              </tr>
            </thead>
            <tbody>
              {table.rows.length === 0 ? (
                <tr><td colSpan={5} className="empty-row">Aucun contact trouvé</td></tr>
              ) : table.rows.map(c => (
                <tr key={c.id} className="clickable-row" onClick={() => navigate(`/contacts/${c.id}`)}>
                  <td><span className="company-name">{c.first_name} {c.last_name}</span></td>
                  <td>{c.email || '—'}</td>
                  <td>{c.phone || c.mobile || '—'}{(c.phone || c.mobile) && <CallButton number={c.phone || c.mobile} />}</td>
                  <td>
                    {c.companies.map(co => (
                      <div key={co.company_id} className="company-legal"><EntityLink kind="company" id={co.company_id}>{co.company_name}</EntityLink></div>
                    ))}
                    {c.companies.length === 0 && <span style={{color:'var(--c-faint)'}}>—</span>}
                  </td>
                  <td>
                    <div className="status-chips">
                      {c.statuses.map(s => (
                        <span key={s.id} className="status-chip" style={{ background: s.color, color: contrastText(s.color), borderColor: s.color }}>{s.name}</span>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
