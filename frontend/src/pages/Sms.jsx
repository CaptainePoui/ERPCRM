// Textos (TASK-047.21) : comme Courriels -- conversations à gauche, fil et réponse à droite, « Nouveau texto »
import { useState, useEffect } from 'react'
import { useSearchParams, Link } from 'react-router-dom'
import api from '../services/api'
import { useLiveRefresh } from '../services/live'
import SmsThread, { fmtPhone } from '../components/SmsThread'
import Autocomplete from '../components/Autocomplete'

export default function Sms() {
  const [params, setParams] = useSearchParams()
  const [list, setList] = useState(null)
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(null)
  const [newOpen, setNewOpen] = useState(false)
  const [newNum, setNewNum] = useState('')
  const [contacts, setContacts] = useState([])
  const cur = params.get('number') ? '+' + params.get('number').replace(/\D/g, '') : null
  const load = () => api.get('/v1/sms/conversations', { params: q ? { q } : {} }).then(r => setList(r.data))
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t) }, [q])
  useEffect(() => { api.get('/v1/sms/status').then(r => setStatus(r.data)) }, [])
  useLiveRefresh(['sms_messages'], load)
  useEffect(() => { if (newOpen && !contacts.length) api.get('/v1/contacts').then(r => setContacts(r.data.filter(c => c.mobile || c.phone))) }, [newOpen])
  const open = n => setParams({ number: String(n).replace(/\D/g, '') })
  const conv = (list || []).find(x => x.number === cur)

  function startNew(n) {
    const d = String(n || '').replace(/\D/g, '')
    if (d.length < 10) return
    setNewOpen(false); setNewNum(''); open(d.length === 10 ? '1' + d : d)
  }

  return (
    <div className="page" style={{ padding: 24 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14, flexWrap: 'wrap' }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Textos</h1>
        {status && (status.connected
          ? <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>Ton numéro : {status.channel}{status.error ? '' : ' · lu chaque minute'}</span>
          : <span style={{ fontSize: 12, color: '#DC2626' }}>Textos non connectés : Admin → Intégrations → Textos (ScopChat)</span>)}
        {status?.error && <span style={{ fontSize: 12, color: '#DC2626' }}>Dernière lecture ratée : {status.error}</span>}
        <div style={{ flex: 1 }} />
        <button className="btn-primary" onClick={() => setNewOpen(v => !v)}>+ Nouveau texto</button>
      </div>
      {newOpen && (
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 14, flexWrap: 'wrap' }}>
          <div style={{ width: 380 }}>
            <Autocomplete items={contacts.map(c => ({ id: c.id, label: `${c.first_name || ''} ${c.last_name || ''}`.trim() + ` — ${c.mobile || c.phone}`, num: c.mobile || c.phone }))}
              value="" onSelect={it => startNew(it.num)} placeholder="Chercher un contact…" openOnFocus />
          </div>
          <span style={{ color: 'var(--c-muted)', fontSize: 13 }}>ou un numéro</span>
          <input value={newNum} onChange={e => setNewNum(e.target.value)} onKeyDown={e => e.key === 'Enter' && startNew(newNum)} placeholder="514 555-1234"
            style={{ border: '1px solid var(--c-border-strong)', borderRadius: 6, padding: '6px 10px', fontSize: 14, width: 160, background: 'var(--c-surface)', color: 'var(--c-text)' }} />
          <button className="btn-secondary" onClick={() => startNew(newNum)} disabled={newNum.replace(/\D/g, '').length < 10}>Ouvrir</button>
        </div>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 30%) 1fr', gap: 16 }}>
        <div style={{ border: '1px solid var(--c-border)', borderRadius: 10, background: 'var(--c-surface)', display: 'flex', flexDirection: 'column', height: 'calc(100vh - 190px)', minHeight: 300 }}>
          <div style={{ padding: 10, borderBottom: '1px solid var(--c-border)' }}>
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="Chercher (nom, compagnie, numéro, texte)"
              style={{ width: '100%', boxSizing: 'border-box', border: '1px solid var(--c-border-strong)', borderRadius: 6, padding: '6px 10px', fontSize: 14, background: 'var(--c-surface)', color: 'var(--c-text)' }} />
          </div>
          <div style={{ overflowY: 'auto', flex: 1 }}>
            {!list && <div className="loading">Chargement...</div>}
            {list && !list.length && <div style={{ padding: 16, color: 'var(--c-muted)', fontSize: 13 }}>Aucun texto.</div>}
            {(list || []).map(x => (
              <div key={x.number} onClick={() => open(x.number)}
                style={{ padding: '10px 12px', borderBottom: '1px solid var(--c-border)', cursor: 'pointer', background: x.number === cur ? 'var(--brand)18' : 'transparent' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <span style={{ fontWeight: x.unread ? 700 : 600, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {x.contact_name || x.company_name || fmtPhone(x.number)}
                  </span>
                  <span style={{ fontSize: 11, color: 'var(--c-faint)', whiteSpace: 'nowrap' }}>{new Date(x.last.sent_at).toLocaleDateString('fr-CA')}</span>
                </div>
                <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>{x.contact_name && x.company_name ? `${x.company_name} · ` : ''}{(x.contact_name || x.company_name) ? fmtPhone(x.number) : ''}</div>
                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <span style={{ fontSize: 13, color: x.unread ? 'var(--c-text)' : 'var(--c-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}>
                    {x.last.direction === 'out' ? 'Toi : ' : ''}{x.last.body || (x.last.media_count ? '📷 photo' : '')}
                  </span>
                  {x.unread > 0 && <span style={{ background: '#DC2626', color: '#fff', borderRadius: 10, fontSize: 11, padding: '1px 7px', fontWeight: 700 }}>{x.unread}</span>}
                </div>
              </div>
            ))}
          </div>
        </div>
        <div>
          {cur ? (
            <>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 8, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 17, fontWeight: 700 }}>{conv?.contact_name || conv?.company_name || fmtPhone(cur)}</span>
                {(conv?.contact_name || conv?.company_name) && <span style={{ color: 'var(--c-muted)', fontSize: 13 }}>{fmtPhone(cur)}</span>}
                {conv?.contact_id && <Link to={`/contacts/${conv.contact_id}`} style={{ fontSize: 13, color: 'var(--brand)' }}>Fiche du contact</Link>}
                {conv?.company_id && <Link to={`/companies/${conv.company_id}`} style={{ fontSize: 13, color: 'var(--brand)' }}>{conv.company_name}</Link>}
                {!conv?.contact_id && !conv?.company_id && <span style={{ fontSize: 12, color: 'var(--c-faint)' }}>Numéro inconnu dans ERPCRM</span>}
              </div>
              <SmsThread number={cur} height="calc(100vh - 230px)" onSent={load} />
            </>
          ) : <div style={{ color: 'var(--c-muted)', fontSize: 14, padding: 40, textAlign: 'center' }}>Choisis une conversation à gauche, ou « + Nouveau texto ».</div>}
        </div>
      </div>
    </div>
  )
}
