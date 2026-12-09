// Page Sécurité (menu de gauche, entre Rapports et Serveur -- Philippe 2026-12-04 : « je ne les veux pas dans Intégrations,
// c'est juste les intégrations ») : tentatives de connexion au portail signalées (« ce n'est pas moi »), IP bannies.
// Le jeton Cloudflare reste dans Administration -> Intégrations. TASK-017.2.
import { useEffect, useState } from 'react'
import api from '../services/api'
import { askConfirm } from '../components/Dialog'

const when = iso => iso ? new Date(iso).toLocaleString('fr-CA', { dateStyle: 'short', timeStyle: 'short' }) : ''

export default function Securite() {
  const [ips, setIps] = useState([])
  const [alerts, setAlerts] = useState(null)
  const [newIp, setNewIp] = useState('')
  const [newReason, setNewReason] = useState('')
  const [msg, setMsg] = useState('')

  const load = () => {
    api.get('/v1/security/blocked-ips').then(r => setIps(r.data))
    api.get('/v1/security/portal-alerts').then(r => setAlerts(r.data))
  }
  useEffect(() => { load() }, [])

  async function ban(ip, reason) {
    setMsg('')
    try {
      const r = await api.post('/v1/security/blocked-ips', { ip, reason })
      setMsg(r.data.cloudflare ? `${ip} bannie (ERPCRM et Cloudflare).`
        : r.data.cloudflare_error ? `${ip} bannie dans ERPCRM ; Cloudflare a refusé : ${r.data.cloudflare_error}`
        : `${ip} bannie dans ERPCRM (Cloudflare n'est pas configuré : Administration → Intégrations).`)
      setNewIp(''); setNewReason(''); load()
    } catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }
  async function unban(b) {
    if (!await askConfirm(`Débannir ${b.ip} ?`)) return
    try { await api.delete(`/v1/security/blocked-ips/${b.id}`); load() } catch (e) { setMsg(e.response?.data?.detail || 'Erreur') }
  }

  const note = { color: 'var(--c-muted)', fontSize: 13, marginBottom: 12 }
  const h = { fontWeight: 700, fontSize: 15, margin: '22px 0 8px' }
  return (
    <div className="page">
      <div className="page-header"><h1 className="page-title">Sécurité</h1></div>
      <p style={note}>Les clients se connectent au portail avec un code de 6 chiffres reçu par courriel ou par texto. Le courriel ou le texto du code contient « Ce n'est pas vous ? Annuler la demande » : un clic annule le code et crée une alerte ici (et dans la cloche), avec l'adresse IP d'où venait la demande.</p>

      <div style={h}>Tentatives signalées</div>
      {alerts === null ? <div style={note}>Chargement…</div> : alerts.length === 0 ? <div style={note}>Aucune.</div> : (
        <table className="data-table" style={{ width: '100%' }}>
          <thead><tr><th>Signalé le</th><th>Client</th><th>IP (d'où)</th><th>Code</th><th></th></tr></thead>
          <tbody>{alerts.map(a => (
            <tr key={a.id}>
              <td>{when(a.cancelled_at)}</td>
              <td>{a.who} · {a.company}</td>
              <td>{a.ip || '?'}{a.geo ? ` (${a.geo})` : ''}</td>
              <td style={{ color: a.code_used ? '#DC2626' : 'inherit' }}>{a.code_used ? 'avait servi !' : 'pas servi'}</td>
              <td style={{ textAlign: 'right' }}>{a.banned ? <span style={{ color: 'var(--c-muted)' }}>bannie</span>
                : a.ip && <button className="btn-danger" style={{ fontSize: 12 }}
                  onClick={() => ban(a.ip, `Code de connexion au portail de ${a.who} (${a.company}) signalé le ${when(a.cancelled_at)}`)}>Bannir cette IP</button>}</td>
            </tr>))}</tbody>
        </table>
      )}

      <div style={h}>IP bannies</div>
      {msg && <div style={{ fontSize: 13, margin: '6px 0' }}>{msg}</div>}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
        <input value={newIp} onChange={e => setNewIp(e.target.value)} placeholder="Adresse IP" style={{ width: 170 }} />
        <input value={newReason} onChange={e => setNewReason(e.target.value)} placeholder="Raison (facultatif)" style={{ flex: 1, minWidth: 200 }} />
        <button className="btn-secondary" disabled={!newIp.trim()} onClick={() => ban(newIp.trim(), newReason)}>Bannir</button>
      </div>
      {ips.length === 0 ? <div style={note}>Aucune IP bannie.</div> : (
        <table className="data-table" style={{ width: '100%' }}>
          <thead><tr><th>IP</th><th>Raison</th><th>Depuis</th><th>Cloudflare</th><th></th></tr></thead>
          <tbody>{ips.map(b => (
            <tr key={b.id}>
              <td style={{ fontFamily: 'monospace' }}>{b.ip}</td><td>{b.reason || ''}</td><td>{when(b.created_at)}</td>
              <td title={b.cloudflare_error || ''}>{b.cloudflare ? '✓ bloquée' : b.cloudflare_error ? '✗ refusé' : '—'}</td>
              <td style={{ textAlign: 'right' }}><button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => unban(b)}>Débannir</button></td>
            </tr>))}</tbody>
        </table>
      )}
    </div>
  )
}
