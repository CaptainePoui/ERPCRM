import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { TicketTimer } from '../PhoneUI'      // TASK-064 point 2 : chrono du ticket
import mapi, { errMsg } from '../mapi'
import { BackTitle, Loading, PRIORITY, dateFr, dateTime, money, statusChip, tel, useLoad } from '../common'
import { useGoTo } from './ClientViews'

export default function TicketView() {
  const { id } = useParams()
  const { data: t, setData, error } = useLoad(`/tickets/${id}`)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const goTo = useGoTo()
  const nav = useNavigate()
  const inCall = useSearchParams()[0].get('appel') === '1'      // ouvert en répondant à un appel : chrono et note en haut
  if (!t) return <Loading error={error} />
  async function act(fn) {
    setBusy(true); setErr(null)
    try { const r = await fn(); setData(r.data) } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }
  const addr = t.address
  return (
    <div>
      <BackTitle>{t.number} {t.title}</BackTitle>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
        {statusChip(t.status, t.status_label)}
        {t.priority !== 'normal' && <span className={`m-chip ${PRIORITY[t.priority]?.[1] || ''}`}>{PRIORITY[t.priority]?.[0]}</span>}
        <span className="m-chip">{t.assignees.length ? t.assignees.join(', ') : 'Non assigné'}</span>
      </div>
      {err && <div className="m-err">{err}</div>}
      {/* Toujours affiché : sans adresse dans l'ERP, la carte s'ouvre sur la recherche pré-remplie par le nom du client */}
      <button className="m-btn green" style={{ minHeight: 64, fontSize: 20, marginBottom: 10 }}
        onClick={() => {
          const link = { kind: 'ticket', company_id: t.company_id, company_name: t.company, ticket_id: t.id, ticket_label: t.number }
          if (addr) goTo({ ...link, address: addr, unit: t.unit })
          else nav('/m/nav', { state: { find: { q: t.company || '', notice: 'Aucune adresse pour ce client dans l\'ERP : cherche-la ou tape-la.', link } } })
        }}>
        🚗 Aller chez le client</button>
      <TicketTimer ticketId={id} highlight={inCall} />
      {inCall && <div className="m-card">
        <textarea className="m-search" style={{ minHeight: 90 }} value={note} onChange={e => setNote(e.target.value)}
          placeholder="Note de l'appel (mets l'appel en Muet pour dicter : le client ne t'entendra pas)" />
        <button className="m-btn" style={{ marginTop: 8 }} disabled={busy || !note.trim()}
          onClick={() => act(async () => { const r = await mapi.post(`/tickets/${id}/notes`, { body: note }); setNote(''); return r })}>Ajouter la note</button>
      </div>}
      {!t.is_mine && <button className="m-btn sec" style={{ marginBottom: 10 }} disabled={busy} onClick={() => act(() => mapi.post(`/tickets/${id}/assign-me`))}>
        ✋ M'assigner</button>}
      <div className="m-card">
        <Link to={`/m/c/${t.company_id}`} className="m-row"><span>🏢</span><div className="m-grow"><div className="t">{t.company}</div>{addr && <div className="s" style={{ whiteSpace: 'normal' }}>{t.unit && <b>{t.unit} · </b>}{addr}</div>}</div><span className="m-muted">›</span></Link>
        {t.contact && <Link to={`/m/p/${t.contact.id}`} className="m-row"><span>👤</span><div className="m-grow"><div className="t">{t.contact.name}</div><div className="s">{t.contact.phone}</div></div>
          {t.contact.phone && <a className="m-chip blue" href={`tel:${tel(t.contact.phone)}`} onClick={e => e.stopPropagation()}>Appeler</a>}</Link>}
        {t.description && <><h3>Description</h3><div style={{ whiteSpace: 'pre-wrap' }}>{t.description}</div></>}
        <h3>Statut</h3>
        <select className="m-search" value={t.status} disabled={busy}
          onChange={e => { const v = e.target.value; if (v === 'ferme' && !window.confirm('Fermer ce ticket ? (un ticket facturable est facturé à la fermeture, comme au bureau)')) return; act(() => mapi.post(`/tickets/${id}/status`, { status: v })) }}>
          {t.statuses.map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
          {!t.statuses.some(s => s.value === t.status) && <option value={t.status}>{t.status_label}</option>}
        </select>
      </div>
      <div className="m-card">
        <h2>Notes</h2>
        <textarea className="m-search" style={{ minHeight: 90 }} value={note} onChange={e => setNote(e.target.value)} placeholder="Ajouter une note…" />
        <button className="m-btn" style={{ marginTop: 8 }} disabled={busy || !note.trim()}
          onClick={() => act(async () => { const r = await mapi.post(`/tickets/${id}/notes`, { body: note }); setNote(''); return r })}>Ajouter la note</button>
        {t.notes.map(n => (
          <div key={n.id} style={{ borderTop: '1px solid var(--m-line)', padding: '10px 0' }}>
            <div className="m-muted" style={{ fontSize: 13 }}>{n.author} · {dateTime(n.at)}</div>
            <div style={{ whiteSpace: 'pre-wrap' }}>{n.body}</div>
          </div>
        ))}
      </div>
      {(t.trips.length > 0 || t.expenses.length > 0) && (
        <div className="m-card">
          <h2>Déplacements et dépenses (suivi interne)</h2>
          <div className="m-muted" style={{ fontSize: 13, marginBottom: 6 }}>Jamais refacturés au client.</div>
          {t.expenses.map(x => (
            <Link key={x.id} to={`/m/depense/${x.id}`} className="m-row">
              <span>{x.kind === 'km' ? '🚗' : '🧾'}</span>
              <div className="m-grow"><div className="t">{x.kind === 'km' ? 'Kilométrage' : (x.vendor || 'Reçu')}</div><div className="s">{dateFr(x.date)} · {x.user}</div></div>
              <b>{money(x.amount)}</b>
            </Link>
          ))}
          {t.trips.filter(x => x.status === 'en_cours').map(x => <div key={x.id} className="m-row"><span>🚗</span><div className="m-grow"><div className="t">Déplacement en cours</div><div className="s">{x.user}</div></div></div>)}
        </div>
      )}
    </div>
  )
}
