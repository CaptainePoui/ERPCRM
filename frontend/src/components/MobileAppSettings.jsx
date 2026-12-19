// Réglages de l'app du cellulaire, dans l'ERP (TASK-064.1, Philippe 2026-12-16/17 : « tout ce qui est administration ou
// réglage va dans l'ERP de l'ordinateur, au même endroit, module Employés ») : adresse du bureau, taux ARC par année
// (lu automatiquement chaque nuit, D32 ; saisie à la main seulement si la lecture échoue), catégories des reçus.
// Remplace la page « Paramètres » de l'app. Mêmes routes (/v1/mobile/settings/*).
import { useEffect, useState } from 'react'
import api from '../services/api'
import { InlineBox } from '../pages/Employees'

const money = n => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD', minimumFractionDigits: 2, maximumFractionDigits: 3 }).format(n || 0)
const dfr = d => (d ? new Date(d.length === 10 ? d + 'T12:00:00' : d).toLocaleDateString('fr-CA', { day: 'numeric', month: 'long', year: 'numeric' }) : '')
const num = v => Number(String(v).replace(',', '.'))

export default function MobileAppSettings() {
  const [s, setS] = useState(null)
  const [error, setError] = useState(null)
  const [office, setOffice] = useState(null)
  const year = new Date().getFullYear()
  const [rate, setRate] = useState({ year, rate_tier1: '', rate_tier2: '', tier1_limit_km: 5000 })
  const [cat, setCat] = useState({ name: '', accounting_category_id: '' })
  const [msg, setMsg] = useState(null)
  const load = () => api.get('/v1/mobile/settings').then(r => setS(r.data)).catch(e => setError(e.response?.data?.detail || 'Erreur'))
  useEffect(() => { load() }, [])
  if (error) return <div style={{ color: '#DC2626' }}>{error}</div>
  if (!s) return <div className="loading">Chargement…</div>
  async function run(fn, ok) {
    setMsg(null)
    try { const r = await fn(); setMsg({ ok: true, text: ok + (r?.data?.recalculees != null ? ` — ${r.data.recalculees} dépense(s) non remboursée(s) recalculée(s)` : '') }); load() }
    catch (e) { setMsg({ ok: false, text: e.response?.data?.detail || 'Erreur' }) }
  }
  const sync = s.cra_sync
  const manual = !sync || !sync.ok
  const accs = s.accounting_categories || []
  const AccSelect = ({ value, onChange }) => (
    <select value={value || ''} onChange={e => onChange(e.target.value || null)} style={{ width: 260 }}>
      <option value="">— Catégorie comptable —</option>
      {accs.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
    </select>
  )
  return (
    <div style={{ maxWidth: 1100 }}>
      <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 12 }}>Réglages de l'app du cellulaire des employés. Les dépenses, remboursements et rapports de chacun sont dans sa fiche (onglet Employés).</div>
      {msg && <div style={{ color: msg.ok ? '#059669' : '#DC2626', fontSize: 13, marginBottom: 10 }}>{msg.ok ? '✓ ' : ''}{msg.text}</div>}

      <InlineBox>
        <h3 className="modal-title">🏢 Adresse du bureau</h3>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 8 }}>Pour le bouton « Retour au bureau » de la navigation dans l'app.</div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input style={{ flex: 1 }} value={office ?? s.office_address} onChange={e => setOffice(e.target.value)} placeholder="123, rue Exemple, Ville, QC" />
          <button className="btn-primary" disabled={office == null} onClick={() => run(async () => { const r = await api.put('/v1/mobile/settings/office', { address: office }); setOffice(null); return r }, 'Adresse enregistrée')}>Enregistrer</button>
        </div>
      </InlineBox>

      <InlineBox>
        <h3 className="modal-title">🧭 Navigation</h3>
        <label style={{ display: 'flex', gap: 8, alignItems: 'center', cursor: 'pointer' }}>
          <input type="checkbox" checked={!!s.allow_tolls}
            onChange={e => { const allow = e.target.checked; run(() => api.put('/v1/mobile/settings/tolls', { allow }), allow ? 'Péages acceptés' : 'Péages évités') }} />
          Accepter les ponts et routes à péage
        </label>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', marginTop: 4 }}>Décoché : la navigation de l'app les évite (toujours le chemin le plus rapide). S'il n'y a vraiment aucune autre route, l'écran avertit.</div>
      </InlineBox>

      <InlineBox>
        <h3 className="modal-title">🚗 Taux du kilométrage (ARC, allocation raisonnable)</h3>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 8 }}>Lu automatiquement chaque nuit sur le site de l'ARC (taux exonéré d'impôt).
          {sync && <> Dernière vérification : {dfr(sync.date)} — {sync.ok ? 'à jour' : <b style={{ color: '#DC2626' }}>échec ({sync.error})</b>}.</>}</div>
        {!s.rates.some(r => r.year === year) && !manual && <div style={{ fontSize: 13, color: '#D97706', marginBottom: 8 }}>Le taux de {year} n'est pas encore publié : celui de {year - 1} est utilisé et les dépenses sont marquées « taux à confirmer » ; elles seront recalculées dès sa publication.</div>}
        <table style={{ width: '100%', maxWidth: 640, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead><tr style={{ color: 'var(--c-muted)', fontSize: 12, textAlign: 'left' }}><th style={{ padding: '4px 0' }}>Année</th><th>Premiers km</th><th>Taux</th><th>Ensuite</th></tr></thead>
          <tbody>{s.rates.map(r => (
            <tr key={r.year} style={{ borderTop: '1px solid var(--c-surface-3)', cursor: manual ? 'pointer' : 'default' }} onClick={() => manual && setRate({ ...r })}>
              <td style={{ padding: '6px 0', fontWeight: 600 }}>{r.year}</td><td>{r.tier1_limit_km.toLocaleString('fr-CA')} km</td>
              <td>{money(r.rate_tier1)}/km</td><td>{money(r.rate_tier2)}/km</td></tr>))}</tbody>
        </table>
        {manual && <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap', marginTop: 12 }}>
          <div className="form-group" style={{ margin: 0, width: 100 }}><label>Année</label><input type="number" value={rate.year} onChange={e => setRate({ ...rate, year: e.target.value })} /></div>
          <div className="form-group" style={{ margin: 0, width: 150 }}><label>Premiers km</label><input type="number" value={rate.tier1_limit_km} onChange={e => setRate({ ...rate, tier1_limit_km: e.target.value })} /></div>
          <div className="form-group" style={{ margin: 0, width: 130 }}><label>Taux ($/km)</label><input value={rate.rate_tier1} onChange={e => setRate({ ...rate, rate_tier1: e.target.value })} /></div>
          <div className="form-group" style={{ margin: 0, width: 130 }}><label>Ensuite ($/km)</label><input value={rate.rate_tier2} onChange={e => setRate({ ...rate, rate_tier2: e.target.value })} /></div>
          <button className="btn-primary" disabled={!rate.rate_tier1 || !rate.rate_tier2}
            onClick={() => run(() => api.put('/v1/mobile/settings/rates', { year: num(rate.year), rate_tier1: num(rate.rate_tier1), rate_tier2: num(rate.rate_tier2), tier1_limit_km: num(rate.tier1_limit_km) }), `Taux ${rate.year} enregistré`)}>
            Enregistrer le taux {rate.year}</button>
        </div>}
      </InlineBox>

      <InlineBox>
        <h3 className="modal-title">🧾 Catégories des reçus</h3>
        <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 8 }}>Proposées à l'employé quand il photographie un reçu ; la catégorie comptable dit où la dépense va dans les livres au remboursement.</div>
        {s.categories.map(c => (
          <div key={c.id} style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', padding: '6px 0', borderTop: '1px solid var(--c-surface-3)' }}>
            <span style={{ flex: '1 1 200px', fontWeight: 600, textDecoration: c.is_active ? 'none' : 'line-through', color: c.is_active ? 'var(--c-text)' : 'var(--c-faint)' }}>{c.name}</span>
            <AccSelect value={c.accounting_category_id} onChange={v => run(() => api.put(`/v1/mobile/settings/categories/${c.id}`, { ...c, accounting_category_id: v }), 'Catégorie reliée')} />
            <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => { const nm = window.prompt('Nouveau nom', c.name); if (nm && nm.trim()) run(() => api.put(`/v1/mobile/settings/categories/${c.id}`, { ...c, name: nm.trim() }), 'Renommée') }}>Renommer</button>
            <button className="btn-secondary" style={{ fontSize: 12 }} title="D34 : réservée aux employés qui ont un véhicule de compagnie"
              onClick={() => run(() => api.put(`/v1/mobile/settings/categories/${c.id}`, { ...c, company_vehicle_only: !c.company_vehicle_only }), c.company_vehicle_only ? 'Pour tous les employés' : 'Réservée aux véhicules de compagnie')}>
              {c.company_vehicle_only ? '🚚 Véhicules seulement' : 'Pour tous'}</button>
            <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => run(() => api.put(`/v1/mobile/settings/categories/${c.id}`, { ...c, is_active: !c.is_active }), c.is_active ? 'Désactivée' : 'Réactivée')}>
              {c.is_active ? 'Désactiver' : 'Réactiver'}</button>
          </div>
        ))}
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginTop: 12 }}>
          <input style={{ flex: '1 1 200px' }} value={cat.name} onChange={e => setCat({ ...cat, name: e.target.value })} placeholder="Nouvelle catégorie" />
          <AccSelect value={cat.accounting_category_id} onChange={v => setCat({ ...cat, accounting_category_id: v || '' })} />
          <button className="btn-primary" disabled={!cat.name.trim()}
            onClick={() => run(async () => { const r = await api.post('/v1/mobile/settings/categories', { name: cat.name.trim(), accounting_category_id: cat.accounting_category_id || null, sort_order: s.categories.length }); setCat({ name: '', accounting_category_id: '' }); return r }, 'Catégorie ajoutée')}>+ Ajouter</button>
        </div>
      </InlineBox>
    </div>
  )
}
