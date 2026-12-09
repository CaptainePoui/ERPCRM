// Administration -> Intégrations -> Cloudflare (TASK-017.2, 2026-12-04) : jeton pour bloquer aussi chez Cloudflare les IP
// bannies dans la page Sécurité (menu de gauche).
import { useEffect, useState } from 'react'
import api from '../services/api'
import { askConfirm } from './Dialog'

export default function PortalSecurityPanel() {
  const [cf, setCf] = useState(null)
  const [zone, setZone] = useState('')
  const [token, setToken] = useState('')
  const [cfMsg, setCfMsg] = useState(null)

  useEffect(() => { api.get('/v1/security/cloudflare').then(r => { setCf(r.data); setZone(r.data.zone || 'simpleip.tel') }) }, [])

  async function saveCf() {
    setCfMsg(null)
    const r = await api.put('/v1/security/cloudflare', { zone, token: token.trim() || null })
    setCf(r.data); setToken('')
    const t = await api.post('/v1/security/cloudflare/test')
    setCfMsg(t.data)
  }
  async function clearToken() {
    if (!await askConfirm('Effacer le jeton Cloudflare ? Les IP bannies le resteront dans ERPCRM, mais plus chez Cloudflare pour les prochaines.')) return
    const r = await api.put('/v1/security/cloudflare', { token: '-' }); setCf(r.data); setCfMsg(null)
  }

  const note = { color: 'var(--c-muted)', fontSize: 13, marginBottom: 12 }
  return (
    <div style={{ marginTop: 32 }}>
      <div className="adm-panel-header"><span className="adm-count">Cloudflare</span></div>
      <p style={note}>Avec un jeton, une IP bannie (menu Sécurité) est aussi bloquée chez Cloudflare : elle n'atteint plus le serveur. Jeton à créer dans Cloudflare : Profil → Jetons d'API → jeton personnalisé, permission <strong>Zone → Firewall Services → Edit</strong> sur la zone ci-dessous. Le jeton est gardé chiffré et n'est jamais réaffiché.</p>
      {cf && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div className="form-group" style={{ marginBottom: 0 }}><label>Zone (domaine)</label><input value={zone} onChange={e => setZone(e.target.value)} style={{ width: 180 }} /></div>
          <div className="form-group" style={{ marginBottom: 0, flex: 1, minWidth: 240 }}><label>Jeton d'API {cf.token_set && <span style={{ color: '#059669' }}>(enregistré)</span>}</label>
            <input type="password" value={token} onChange={e => setToken(e.target.value)} placeholder={cf.token_set ? 'laisser vide pour garder le jeton actuel' : 'coller le jeton'} autoComplete="off" /></div>
          <button className="btn-primary" onClick={saveCf}>Enregistrer et essayer</button>
          {cf.token_set && <button className="btn-secondary" onClick={clearToken}>Effacer le jeton</button>}
        </div>
      )}
      {cfMsg && <div style={{ fontSize: 13, marginTop: 8, color: cfMsg.ok ? '#059669' : '#DC2626' }}>{cfMsg.ok ? '✓ ' : '✗ '}{cfMsg.detail}</div>}
    </div>
  )
}
