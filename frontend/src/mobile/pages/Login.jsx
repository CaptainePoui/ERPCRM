import { useState } from 'react'
import { Link } from 'react-router-dom'
import { login, errMsg } from '../mapi'

export default function Login({ onLogin }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  async function submit(e) {
    e.preventDefault()
    setBusy(true); setErr(null)
    try { await login(email.trim(), password); onLogin() } catch (ex) { setErr(errMsg(ex, 'Connexion impossible')) } finally { setBusy(false) }
  }
  return (
    <form className="m-login" onSubmit={submit}>
      <img src="/m/icon-192.png" alt="Simple IP" style={{ borderRadius: 24 }} />
      <h2 className="m-center" style={{ marginTop: 0 }}>Connexion</h2>
      <p className="m-muted m-center">Ton compte ERPCRM habituel.</p>
      <label className="m-field"><span>Courriel</span>
        <input type="email" autoComplete="username" inputMode="email" value={email} onChange={e => setEmail(e.target.value)} required /></label>
      <label className="m-field"><span>Mot de passe</span>
        <input type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required /></label>
      {err && <div className="m-err">{err}</div>}
      <button className="m-btn" disabled={busy}>{busy ? 'Connexion…' : 'Se connecter'}</button>
      <p className="m-center" style={{ marginTop: 20 }}><Link to="/m/aide-installation">Comment installer l'app sur mon téléphone</Link></p>
    </form>
  )
}
