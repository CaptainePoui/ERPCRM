// Derniers appels reçus sur mon poste et « Ajouter ce numéro à un contact » (TASK-012.5), version cellulaire.
// Même logique que l'ordinateur (components/CallerTools.jsx) : chercher d'abord (fautes tolérées), sinon créer.
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import mapi, { errMsg } from '../mapi'
import { Loading, money, tel, useLoad } from '../common'

const FIELDS = [['mobile', 'Cellulaire'], ['phone', 'Téléphone'], ['phone_other', 'Autre']]

export function Overdue({ o }) {
  if (!o) return null
  return <div className="m-err" style={{ margin: '6px 0 0', padding: '6px 10px', fontSize: 14 }}>
    ⚠ {o.n} facture{o.n > 1 ? 's' : ''} en souffrance : {money(o.total)} (la plus vieille : {o.oldest_days} j)</div>
}

export function AddNumberSheet({ number, numberFmt, onClose, onDone }) {
  const [q, setQ] = useState('')
  const [res, setRes] = useState(null)
  const [pick, setPick] = useState(null)
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ first_name: '', last_name: '', kind: null, other: '', company: null })   // kind : mobile | company
  const [coQ, setCoQ] = useState('')
  const [coRes, setCoRes] = useState([])
  const [dups, setDups] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)

  useEffect(() => {
    if (q.trim().length < 2) { setRes(null); return }
    const t = setTimeout(() => mapi.get('/contact-search', { params: { q } }).then(r => setRes(r.data)).catch(e => setErr(errMsg(e))), 250)
    return () => clearTimeout(t)
  }, [q])
  useEffect(() => {
    if (coQ.trim().length < 2 || form.company) { setCoRes([]); return }
    const t = setTimeout(() => mapi.get('/search', { params: { q: coQ } }).then(r => setCoRes(r.data.companies.slice(0, 6))).catch(() => setCoRes([])), 250)
    return () => clearTimeout(t)
  }, [coQ, form.company])

  async function save(field) {
    const cur = pick.numbers[field]
    if (cur && !window.confirm(`${FIELDS.find(f => f[0] === field)[1]} contient déjà ${cur}. Le remplacer par ${numberFmt} ? (l'ancien reste dans le journal du contact)`)) return
    setBusy(true); setErr(null)
    try {
      const r = await mapi.post('/contacts/add-number', { contact_id: pick.id, number, field, replace: !!cur })
      onDone(r.data.already ? `${numberFmt} était déjà dans la fiche de ${pick.name}` : `${numberFmt} ajouté à ${pick.name} (${r.data.label})`)
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  async function create(allow = false) {
    setBusy(true); setErr(null)
    try {
      const r = await mapi.post('/contacts', { first_name: form.first_name, last_name: form.last_name, number, kind: form.kind,
        other: form.other.trim() || null, company_id: form.company?.id || null, allow_duplicate: allow })
      onDone(`Contact ${form.first_name} ${form.last_name} créé avec ${numberFmt}${r.data.company_phone_set ? ` (aussi le téléphone de ${form.company.name})` : ''}`)
    } catch (e) {
      const d = e.response?.status === 409 ? e.response.data?.detail : null
      if (d?.code === 'doublon') setDups(d.matches)
      else setErr(errMsg(e))
    } finally { setBusy(false) }
  }

  async function pickExisting(m) {               // doublon trouvé : on lui ajoute le numéro au lieu de créer
    const found = (await mapi.get('/contact-search', { params: { q: m.nom } })).data
    setDups(null); setCreating(false)
    setPick(found.find(c => c.id === m.id) || { id: m.id, name: m.nom, companies: [], numbers: {} })
  }

  return (
    <div className="m-overlay">
      <div className="m-sheet">
        <h2>Ajouter {numberFmt} à un contact</h2>
        {err && <div className="m-err">{err}</div>}
        {!pick && !creating && <>
          <input className="m-search" autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder="Nom, compagnie ou numéro (fautes tolérées)" />
          {res && !res.length && <div className="m-muted" style={{ padding: '10px 4px' }}>Aucun contact trouvé.</div>}
          {(res || []).map(c => (
            <div key={c.id} className="m-row" onClick={() => setPick(c)}>
              <span>👤</span>
              <div className="m-grow"><div className="t">{c.name}</div>
                <div className="s">{[c.companies.join(', '), ...Object.values(c.numbers)].filter(Boolean).join(' · ') || 'Aucune compagnie'}</div></div>
            </div>
          ))}
          <button className="m-btn sec" style={{ marginTop: 10 }} onClick={() => { const w = q.trim().split(/\s+/); setForm({ ...form, first_name: w[0] || '', last_name: w.slice(1).join(' ') }); setCreating(true) }}>
            Pas dans la liste : créer un contact</button>
        </>}
        {pick && <>
          <div className="m-card" style={{ marginBottom: 10 }}><b>{pick.name}</b>{pick.companies.length ? <div className="m-muted" style={{ fontSize: 14 }}>{pick.companies.join(', ')}</div> : null}</div>
          <div className="m-muted" style={{ fontSize: 14, marginBottom: 6 }}>Dans quel champ ?</div>
          {FIELDS.map(([k, label]) => (
            <button key={k} className={`m-btn ${pick.numbers[k] ? 'sec' : ''}`} style={{ marginBottom: 8 }} disabled={busy} onClick={() => save(k)}>
              {label}{pick.numbers[k] ? ` — remplacer ${pick.numbers[k]}` : ''}</button>
          ))}
        </>}
        {creating && !dups && <>
          <label className="m-field"><span>Prénom *</span><input autoFocus value={form.first_name} onChange={e => setForm({ ...form, first_name: e.target.value })} /></label>
          <label className="m-field"><span>Nom</span><input value={form.last_name} onChange={e => setForm({ ...form, last_name: e.target.value })} /></label>
          <div className="m-field"><span>{numberFmt}, c'est… (demande-le au client)</span>
            {[['mobile', 'Son cellulaire'], ['company', "Le numéro de l'entreprise"]].filter(([k]) => !form.kind || form.kind === k).map(([k, l]) => (
              <button key={k} className={`m-btn ${form.kind === k ? '' : 'sec'}`} style={{ marginBottom: 6 }} onClick={() => setForm({ ...form, kind: form.kind ? null : k, other: '' })}>
                {l}{form.kind === k ? ' ✓ (toucher pour changer)' : ''}</button>))}</div>
          {form.kind && <label className="m-field"><span>{form.kind === 'mobile' ? "Numéro de l'entreprise (facultatif)" : 'Son cellulaire (facultatif)'}</span>
            <input type="tel" value={form.other} onChange={e => setForm({ ...form, other: e.target.value })} placeholder="Si le client le donne" /></label>}
          <label className="m-field"><span>Compagnie (facultatif)</span>
            {form.company ? <div className="m-row" onClick={() => { setForm({ ...form, company: null }); setCoQ('') }}><div className="m-grow"><div className="t">{form.company.name}</div><div className="s">Toucher pour changer</div></div></div>
              : <input value={coQ} onChange={e => setCoQ(e.target.value)} placeholder="Chercher la compagnie" />}</label>
          {coRes.map(c => <div key={c.id} className="m-row" onClick={() => { setForm({ ...form, company: c }); setCoRes([]) }}><span>🏢</span><div className="m-grow"><div className="t">{c.name}</div></div></div>)}
          <button className="m-btn" disabled={busy || !form.first_name.trim() || !form.kind} onClick={() => create(false)}>Créer le contact</button>
        </>}
        {dups && <>
          <div className="m-warn">Ce contact existe peut-être déjà :</div>
          {dups.map(m => (
            <div key={m.id} className="m-row" onClick={() => pickExisting(m)}>
              <span>👤</span><div className="m-grow"><div className="t">{m.nom}</div><div className="s">{m.compagnies || m.raison}</div></div><span className="m-chip blue">Utiliser</span>
            </div>
          ))}
          <button className="m-btn sec" style={{ marginTop: 10 }} disabled={busy} onClick={() => { setDups(null); create(true) }}>Créer quand même</button>
        </>}
        {(pick || creating) && <button className="m-btn sec" style={{ marginTop: 10 }} onClick={() => { setPick(null); setCreating(false); setDups(null); setErr(null) }}>← Chercher</button>}
        <button className="m-btn sec" style={{ marginTop: 8 }} onClick={onClose}>Annuler</button>
      </div>
    </div>
  )
}

export default function Calls() {
  const { data, error, reload } = useLoad('/calls/recent')
  const [adding, setAdding] = useState(null)
  const [ok, setOk] = useState(null)
  if (!data) return <Loading error={error} />
  return (
    <div>
      {ok && <div className="m-ok">{ok}</div>}
      {!data.length && <div className="m-card m-muted">Aucun appel sur ton poste depuis la mise en service.</div>}
      {data.map(c => (
        <div key={c.id} className="m-card" style={{ padding: 12 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
            <b style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.direction === 'out' ? '↗ ' : '↙ '}{c.contact?.name || c.company?.name || c.caller_name || c.number_fmt || 'Numéro masqué'}</b>
            <span className="m-muted" style={{ fontSize: 13, whiteSpace: 'nowrap' }}>{new Date(c.at).toLocaleString('fr-CA', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</span>
          </div>
          <div className="m-muted" style={{ fontSize: 14 }}>{[c.contact && c.company?.name, (c.contact || c.company || c.caller_name) && c.number_fmt].filter(Boolean).join(' · ')}</div>
          {c.ticket && <Link to={`/m/t/${c.ticket.id}`} className="m-chip blue" style={{ marginTop: 6 }}>Ticket en cours : {c.ticket.number}</Link>}
          {!c.ticket && c.company_open_tickets > 0 && <div className="m-muted" style={{ fontSize: 14, marginTop: 4 }}>{c.company_open_tickets} ticket(s) ouvert(s) pour l'entreprise</div>}
          <Overdue o={c.overdue} />
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}>
            {c.number && <a className="m-chip" href={`tel:${tel(c.number)}`}>📞 Rappeler</a>}
            {c.contact && <Link className="m-chip" to={`/m/p/${c.contact.id}`}>Contact</Link>}
            {c.company && <Link className="m-chip" to={`/m/c/${c.company.id}`}>Entreprise</Link>}
            {c.number && !c.contact && <button className="m-chip blue" style={{ border: 0, font: 'inherit', fontSize: 13, fontWeight: 700 }} onClick={() => { setOk(null); setAdding(c) }}>+ Ajouter à un contact</button>}
          </div>
        </div>
      ))}
      {adding && <AddNumberSheet number={adding.number} numberFmt={adding.number_fmt} onClose={() => setAdding(null)}
        onDone={msg => { setAdding(null); setOk(msg); reload() }} />}
    </div>
  )
}

