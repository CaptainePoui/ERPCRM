// Accès au gestionnaire ERPCRM d'un employé (Philippe 2026-12-10 : fusion d'Admin › Utilisateurs dans la fiche de
// l'employé ; « mieux spécifier que c'est pour l'utilisation du gestionnaire ERPCRM… le pop-up n'était pas cool »).
// Panneau ouvert sous la ligne de l'employé (pas une fenêtre). Le compte de connexion (users) reste relié à l'employé
// par employees.user_id ; rien ne change dans la base, seulement l'endroit où on le règle.
import { useEffect, useState } from 'react'
import api from '../services/api'
import { askConfirm } from './Dialog'

export const ROLES = [['admin', 'Administrateur'], ['manager', 'Gérant'], ['tech', 'Technicien'], ['billing', 'Facturation'], ['readonly', 'Lecture seule']]
const fmtDate = s => s ? new Date(s).toLocaleString('fr-CA', { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : 'jamais'
const box = { background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 20, marginBottom: 16 }
const row = { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }

export default function EmployeeAccess({ employee, users, freeUsers, voipServers, onChanged }) {
  const u = users.find(x => x.id === employee.user_id) || null
  const [form, setForm] = useState(null)
  const [sipSet, setSipSet] = useState(false)
  const [sipPwd, setSipPwd] = useState('')
  const [create, setCreate] = useState({ email: employee.email || '', password: '', role: 'tech' })
  const [link, setLink] = useState('')
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!u) return
    setForm({ full_name: u.full_name, role: u.role, password: '', voip_extension: u.voip_extension || '', voip_server_id: u.voip_server_id || '' })
    api.get(`/v1/admin/users/${u.id}/sip-password`).then(r => setSipSet(r.data.set)).catch(() => {})
  }, [u?.id])
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))
  async function run(fn, ok) {
    setBusy(true); setMsg(null)
    try { await fn(); setMsg({ ok: true, t: ok }); onChanged() } catch (e) { setMsg({ ok: false, t: e.response?.data?.detail || 'Erreur : non enregistré' }) } finally { setBusy(false) }
  }

  if (!u) return (
    <div style={box}>
      <h4 style={{ margin: '0 0 4px' }}>🔑 Accès au gestionnaire ERPCRM</h4>
      <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 12 }}>
        {employee.first_name} n'a pas encore d'accès. L'accès sert à ouvrir ERPCRM à l'ordinateur et l'app du cellulaire (les clients, eux, ont le Portail client).</div>
      <div style={row}>
        <div className="form-group" style={{ margin: 0 }}><label>Courriel de connexion</label>
          <input value={create.email} onChange={e => setCreate({ ...create, email: e.target.value })} placeholder="prenom@simpleip.tel" /></div>
        <div className="form-group" style={{ margin: 0 }}><label>Mot de passe</label>
          <input type="password" autoComplete="new-password" value={create.password} onChange={e => setCreate({ ...create, password: e.target.value })} /></div>
        <div className="form-group" style={{ margin: 0 }}><label>Rôle</label>
          <select value={create.role} onChange={e => setCreate({ ...create, role: e.target.value })}>{ROLES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
      </div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12, alignItems: 'center' }}>
        <button className="btn-primary" disabled={busy || !create.email.trim() || !create.password} onClick={() => run(async () => {
          const r = await api.post('/v1/admin/users', { email: create.email, password: create.password, role: create.role, full_name: `${employee.first_name} ${employee.last_name}`.trim() })
          await api.patch(`/v1/employees/${employee.contact_id}`, { user_id: r.data.id })
        }, 'Accès créé')}>Créer son accès</button>
        {freeUsers.length > 0 && <>
          <span style={{ color: 'var(--c-muted)', fontSize: 13 }}>ou relier un accès qui existe déjà :</span>
          <select value={link} onChange={e => setLink(e.target.value)}>
            <option value="">— Choisir —</option>{freeUsers.map(x => <option key={x.id} value={x.id}>{x.full_name} ({x.email})</option>)}</select>
          <button className="btn-secondary" disabled={busy || !link} onClick={() => run(() => api.patch(`/v1/employees/${employee.contact_id}`, { user_id: link }), 'Accès relié')}>Relier</button>
        </>}
      </div>
      {msg && <div style={{ marginTop: 8, fontSize: 13, color: msg.ok ? '#059669' : '#DC2626' }}>{msg.t}</div>}
    </div>
  )

  if (!form) return null
  const locked = u.lock?.banned || u.lock?.locked_until
  async function save() {
    await run(async () => {
      const body = { full_name: form.full_name, role: form.role, voip_extension: form.voip_extension, voip_server_id: form.voip_server_id || null }
      if (form.password) body.password = form.password
      await api.put(`/v1/admin/users/${u.id}`, body)
      if (sipPwd && form.voip_extension) { await api.put(`/v1/admin/users/${u.id}/sip-password`, { password: sipPwd }); setSipPwd(''); setSipSet(true) }
      f('password', '')
    }, 'Accès enregistré')
  }
  return (
    <div style={box}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 4 }}>
        <h4 style={{ margin: 0, flex: 1 }}>🔑 Accès au gestionnaire ERPCRM</h4>
        <button className={`adm-toggle ${u.is_active ? 'active' : 'inactive'}`} disabled={busy}
          onClick={async () => { if (!u.is_active || await askConfirm(`Couper l'accès de ${u.full_name} ? Il ne pourra plus ouvrir ERPCRM ni l'app (rien n'est effacé, on peut le rétablir).`)) run(() => api.put(`/v1/admin/users/${u.id}`, { is_active: !u.is_active }), u.is_active ? 'Accès coupé' : 'Accès rétabli') }}>
          {u.is_active ? 'Accès actif' : 'Accès coupé'}</button>
      </div>
      <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 12 }}>
        Pour ouvrir ERPCRM à l'ordinateur et l'app du cellulaire. Connexion avec <b>{u.email}</b> (se change dans « ✉ Courriels et signature ») · dernier accès : {fmtDate(u.last_login)}</div>
      {locked && <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10, color: '#DC2626', fontWeight: 700, fontSize: 13 }}>
        {u.lock.banned ? 'Bloqué : trop de mauvais mots de passe' : `Bloqué jusqu'à ${new Date(u.lock.locked_until).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })}`}
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => run(() => api.put(`/v1/admin/users/${u.id}/unlock`), 'Débloqué')}>Débloquer</button></div>}
      <div style={row}>
        <div className="form-group" style={{ margin: 0 }}><label>Nom affiché dans ERPCRM</label><input value={form.full_name} onChange={e => f('full_name', e.target.value)} /></div>
        <div className="form-group" style={{ margin: 0 }}><label>Rôle</label>
          <select value={form.role} onChange={e => f('role', e.target.value)}>{ROLES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
        <div className="form-group" style={{ margin: 0 }}><label>Nouveau mot de passe ERPCRM (vide = inchangé)</label>
          <input type="password" autoComplete="new-password" value={form.password} onChange={e => f('password', e.target.value)} /></div>
      </div>
      <h4 style={{ margin: '16px 0 8px' }}>☎️ Téléphone</h4>
      <div style={row}>
        <div className="form-group" style={{ margin: 0 }}><label>Poste téléphonique</label>
          <input value={form.voip_extension} onChange={e => f('voip_extension', e.target.value.replace(/\D/g, ''))} placeholder="Ex. : 221 (vide = aucun)" /></div>
        {voipServers.length > 1 && <div className="form-group" style={{ margin: 0 }}><label>Serveur de ce poste</label>
          <select value={form.voip_server_id} onChange={e => f('voip_server_id', e.target.value)}>
            <option value="">{voipServers[0].name} (par défaut)</option>{voipServers.slice(1).map(x => <option key={x.id} value={x.id}>{x.name}</option>)}</select></div>}
        {form.voip_extension && <div className="form-group" style={{ margin: 0 }}>
          <label>Mot de passe SIP du poste (app cellulaire){sipSet ? ' — déjà entré' : ''}</label>
          <div style={{ display: 'flex', gap: 6 }}>
            <input type="password" autoComplete="new-password" style={{ flex: 1, minWidth: 0 }} value={sipPwd} onChange={e => setSipPwd(e.target.value)}
              placeholder={sipSet ? '•••••••• (vide = le garder)' : 'Celui du poste dans le serveur téléphonique'} />
            {sipSet && <button type="button" className="btn-secondary" onClick={() => run(async () => { await api.delete(`/v1/admin/users/${u.id}/sip-password`); setSipSet(false) }, 'Mot de passe SIP retiré')}>Retirer</button>}
          </div></div>}
      </div>
      <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 6 }}>Le poste sert au bouton Appeler, à la fenêtre d'appel de l'ordinateur et au téléphone de l'app du cellulaire (qui s'y connecte tout seul).</div>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 12 }}>
        <button className="btn-primary" disabled={busy || !form.full_name.trim()} onClick={save}>{busy ? '…' : 'Enregistrer l\'accès'}</button>
        {msg && <span style={{ fontSize: 13, color: msg.ok ? '#059669' : '#DC2626' }}>{msg.t}</span>}
      </div>
    </div>
  )
}
