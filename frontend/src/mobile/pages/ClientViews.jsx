// Fiches entreprise et contact (consultation seulement : créer/modifier reste dans l'ERP web).
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { BackTitle, Loading, statusChip, tel, textLink, useLoad } from '../common'
import { currentTrip, setDestination, startTrip } from '../tracker'

// Démarre (ou réoriente) le déplacement vers une adresse, puis ouvre la navigation intégrée
export function useGoTo() {
  const nav = useNavigate()
  return async ({ kind = 'client', company_id = null, company_name = null, ticket_id = null, ticket_label = null, address, unit = null }) => {
    // unit = suite / bureau / local : jamais envoyée à la carte, montrée sur l'écran de navigation (TASK-064.6)
    const d = { dest_label: address, dest_unit: unit || null, dest_lat: null, dest_lon: null }
    if (currentTrip()) await setDestination({ ...d, company_name: company_name || currentTrip().company_name })
    else await startTrip({ kind, company_id, company_name, ticket_id, ticket_label, ...d })
    nav('/m/nav')
  }
}

export function Actions({ phones = [], emails = [], address, onGo }) {
  const p = phones[0]?.value, e = emails[0]?.value
  const sp = (phones.find(x => /cell/i.test(x.label || '')) || phones[0])?.value      // texto : le cellulaire d'abord (TASK-064.2)
  return (
    <div className="m-actions">
      <a className={`m-action ${p ? '' : 'disabled'}`} href={p ? `tel:${tel(p)}` : undefined}><span>📞</span>Appeler</a>
      <TextLink className={`m-action ${sp ? '' : 'disabled'}`} number={sp}><span>💬</span>Texto</TextLink>
      <a className={`m-action ${e ? '' : 'disabled'}`} href={e ? `mailto:${e}` : undefined}><span>✉️</span>Courriel</a>
      <button className={`m-action ${address ? '' : 'disabled'}`} onClick={onGo}><span>🧭</span>Y aller</button>
    </div>
  )
}

// « Texto » : fil dans l'app (numéro de Simple IP) ou app de messages du cellulaire (TASK-064.2, voir common.textLink)
function TextLink({ number, children, ...rest }) {
  if (!number) return <a {...rest}>{children}</a>
  const l = textLink(number)
  return l.to ? <Link to={l.to} {...rest}>{children}</Link> : <a href={l.href} {...rest}>{children}</a>
}

export function PhoneList({ phones }) {
  return phones.map((p, i) => (
    <div key={i} className="m-row" style={{ cursor: 'default' }}>
      <div className="m-grow"><div className="t">{p.value}</div><div className="s">{p.label}</div></div>
      <TextLink className="m-chip blue" number={p.value}>Texto</TextLink>
      <a className="m-chip blue" href={`tel:${tel(p.value)}`}>Appeler</a>
    </div>
  ))
}

export function CompanyView() {
  const { id } = useParams()
  const { data: c, error } = useLoad(`/companies/${id}`)
  const goTo = useGoTo()
  const [addrIdx, setAddrIdx] = useState(0)
  if (!c) return <Loading error={error} />
  const addr = c.addresses[addrIdx]?.address, unit = c.addresses[addrIdx]?.unit
  return (
    <div>
      <BackTitle>{c.name}</BackTitle>
      <Actions phones={c.phones} emails={c.emails} address={addr}
        onGo={() => goTo({ kind: 'client', company_id: c.id, company_name: c.name, address: addr, unit })} />
      <div className="m-card">
        <h3>Adresse{c.addresses.length > 1 ? 's' : ''}</h3>
        {!c.addresses.length && <div className="m-muted">Aucune adresse</div>}
        {c.addresses.map((a, i) => (
          <div key={i} className="m-row" onClick={() => setAddrIdx(i)}>
            <span>{i === addrIdx ? '📍' : '◦'}</span>
            <div className="m-grow"><div className="t" style={{ whiteSpace: 'normal' }}>{a.unit && <b>{a.unit} · </b>}{a.address}</div><div className="s">{a.label}</div></div>
          </div>
        ))}
        {c.phones.length > 0 && <><h3>Téléphones</h3><PhoneList phones={c.phones} /></>}
        {c.emails.length > 0 && <><h3>Courriels</h3>{c.emails.map((e, i) => (
          <a key={i} className="m-row" href={`mailto:${e.value}`}><div className="m-grow"><div className="t">{e.value}</div><div className="s">{e.label}</div></div></a>
        ))}</>}
      </div>
      <div className="m-card">
        <h2>Contacts ({c.contacts.length})</h2>
        {!c.contacts.length && <div className="m-muted">Aucun contact</div>}
        {c.contacts.map(p => (
          <Link key={p.id} to={`/m/p/${p.id}`} className="m-row"><span>👤</span>
            <div className="m-grow"><div className="t">{p.name}</div><div className="s">{[p.title, p.phone].filter(Boolean).join(' · ')}</div></div>
            {p.phone && <a className="m-chip blue" href={`tel:${tel(p.phone)}`} onClick={e => e.stopPropagation()}>Appeler</a>}
          </Link>
        ))}
      </div>
      <div className="m-card">
        <h2>Tickets</h2>
        {!c.tickets.length && <div className="m-muted">Aucun ticket visible</div>}
        {c.tickets.map(t => (
          <Link key={t.id} to={`/m/t/${t.id}`} className="m-row">
            <div className="m-grow"><div className="t">{t.title}</div><div className="s">{t.number}{t.assignees.length ? ` · ${t.assignees.join(', ')}` : ' · non assigné'}</div></div>
            {statusChip(t.status, t.status_label)}
          </Link>
        ))}
      </div>
    </div>
  )
}

export function ContactView() {
  const { id } = useParams()
  const { data: c, error } = useLoad(`/contacts/${id}`)
  const goTo = useGoTo()
  if (!c) return <Loading error={error} />
  const addr = c.addresses[0]?.address, unit = c.addresses[0]?.unit
  return (
    <div>
      <BackTitle>{c.name}</BackTitle>
      <div className="m-muted" style={{ margin: '-4px 0 6px 50px' }}>
        {[c.title, c.company?.name].filter(Boolean).join(' · ')}
      </div>
      <Actions phones={c.phones} emails={c.emails} address={addr}
        onGo={() => goTo({ kind: 'client', company_id: c.company?.id, company_name: c.company?.name || c.name, address: addr, unit })} />
      <div className="m-card">
        {c.company && <Link to={`/m/c/${c.company.id}`} className="m-row"><span>🏢</span><div className="m-grow"><div className="t">{c.company.name}</div><div className="s">Entreprise</div></div><span className="m-muted">›</span></Link>}
        {c.other_companies.map(o => <Link key={o.id} to={`/m/c/${o.id}`} className="m-row"><span>🏢</span><div className="m-grow"><div className="t">{o.name}</div></div></Link>)}
        {c.phones.length > 0 && <><h3>Téléphones</h3><PhoneList phones={c.phones} /></>}
        {c.emails.length > 0 && <><h3>Courriel</h3>{c.emails.map((e, i) => (
          <a key={i} className="m-row" href={`mailto:${e.value}`}><div className="m-grow"><div className="t">{e.value}</div><div className="s">{e.label}</div></div></a>
        ))}</>}
        <h3>Adresse</h3>
        {addr ? <div className="m-row" style={{ cursor: 'default' }}><span>📍</span><div className="m-grow"><div className="t" style={{ whiteSpace: 'normal' }}>{unit && <b>{unit} · </b>}{addr}</div></div></div>
          : <div className="m-muted">Aucune adresse</div>}
      </div>
    </div>
  )
}
