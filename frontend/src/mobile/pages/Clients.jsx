import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import mapi, { errMsg } from '../mapi'

export function ClientSearch({ autoFocus = false, placeholder = 'Rechercher une entreprise, un contact, un numéro, une adresse' }) {
  const [q, setQ] = useState('')
  const [res, setRes] = useState(null)
  const [err, setErr] = useState(null)
  const seq = useRef(0)
  useEffect(() => {
    if (q.trim().length < 2) { setRes(null); return }
    const n = ++seq.current
    const t = setTimeout(() => {
      mapi.get('/search', { params: { q } }).then(r => { if (n === seq.current) { setRes(r.data); setErr(null) } })
        .catch(e => { if (n === seq.current) setErr(errMsg(e)) })
    }, 180)
    return () => clearTimeout(t)
  }, [q])
  return (
    <div>
      <input className="m-search" type="search" value={q} onChange={e => setQ(e.target.value)} placeholder={placeholder} autoFocus={autoFocus}
        enterKeyHint="search" autoComplete="off" />
      {err && <div className="m-err">{err}</div>}
      {res && (
        <div className="m-card" style={{ marginTop: 8 }}>
          {!res.companies.length && !res.contacts.length && <div className="m-muted">Aucun résultat</div>}
          {res.companies.map(c => (
            <Link key={c.id} className="m-row" to={`/m/c/${c.id}`}><span>🏢</span>
              <div className="m-grow"><div className="t">{c.name}</div>{c.phone && <div className="s">{c.phone}</div>}</div><span className="m-muted">›</span></Link>
          ))}
          {res.contacts.map(c => (
            <Link key={c.id} className="m-row" to={`/m/p/${c.id}`}><span>👤</span>
              <div className="m-grow"><div className="t">{c.name}</div><div className="s">{[c.company, c.phone].filter(Boolean).join(' · ')}</div></div><span className="m-muted">›</span></Link>
          ))}
        </div>
      )}
    </div>
  )
}

export default function Clients() {
  return <ClientSearch autoFocus />
}
