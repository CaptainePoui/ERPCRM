// Paramètres (administrateur) : adresse du bureau, taux ARC par année (lu automatiquement, D32), catégories des reçus.
// Bonus Simple IP retiré de l'écran (D33, 2026-12-10) : au-delà du taux ARC, l'allocation devient imposable.
import { useState } from 'react'
import mapi, { errMsg } from '../mapi'
import { Loading, dateFr, money, useLoad } from '../common'

export default function AdminSettings() {
  const { data: s, error, reload } = useLoad('/settings')
  const [office, setOffice] = useState(null)
  const [rate, setRate] = useState({ year: new Date().getFullYear(), rate_tier1: '', rate_tier2: '', tier1_limit_km: 5000 })
  const [cat, setCat] = useState({ name: '', accounting_category_id: '' })
  const [msg, setMsg] = useState(null)
  if (!s) return <Loading error={error} />
  const n = v => Number(String(v).replace(',', '.'))
  async function run(fn, ok) {
    setMsg(null)
    try { const r = await fn(); setMsg({ ok: true, text: ok + (r?.data?.recalculees != null ? ` — ${r.data.recalculees} dépense(s) non remboursée(s) recalculée(s)` : '') }); reload() }
    catch (e) { setMsg({ ok: false, text: errMsg(e) }) }
  }
  const year = new Date().getFullYear()
  const sync = s.cra_sync            // dernière lecture automatique (null = jamais faite)
  const manual = !sync || !sync.ok   // formulaire manuel seulement si la lecture automatique n'a pas fonctionné
  return (
    <div>
      {msg && <div className={msg.ok ? 'm-ok' : 'm-err'}>{msg.text}</div>}
      {sync && !sync.ok && <div className="m-warn">La lecture automatique du taux ARC a échoué le {dateFr(sync.date)} ({sync.error}). Entre le taux à la main ci-dessous.</div>}
      {!s.rates.some(r => r.year === year) && (!sync || sync.ok) && <div className="m-muted" style={{ fontSize: 14, margin: '4px 2px 10px' }}>Le taux ARC de {year} n'est pas encore publié : celui de {year - 1} est utilisé et les dépenses sont marquées « taux à confirmer » ; elles seront recalculées dès sa publication.</div>}
      <div className="m-card">
        <h2>Adresse du bureau</h2>
        <div className="m-muted" style={{ fontSize: 14, marginBottom: 6 }}>Pour le bouton « Retour » de la navigation.</div>
        <input className="m-search" value={office ?? s.office_address} onChange={e => setOffice(e.target.value)} placeholder="123, rue Exemple, Ville, QC" />
        <button className="m-btn small" style={{ marginTop: 8 }} disabled={office == null} onClick={() => run(() => mapi.put('/settings/office', { address: office }), 'Adresse enregistrée')}>Enregistrer</button>
      </div>
      <div className="m-card">
        <h2>Taux ARC (allocation raisonnable)</h2>
        <div className="m-muted" style={{ fontSize: 14, marginBottom: 6 }}>Lu automatiquement chaque nuit sur le site de l'ARC (taux exonéré d'impôt).
          {sync && <> Dernière vérification : {dateFr(sync.date)} — {sync.ok ? 'à jour' : 'échec'}.</>}</div>
        {[...s.rates].sort((a, b) => a.year - b.year).map(r => (   /* plus ancienne en haut, année en cours en bas */
          <div key={r.year} className="m-row" style={{ cursor: manual ? 'pointer' : 'default' }} onClick={() => manual && setRate({ ...r })}>
            <div className="m-grow"><div className="t">{r.year}</div><div className="s">{money(r.rate_tier1)}/km jusqu'à {r.tier1_limit_km.toLocaleString('fr-CA')} km, puis {money(r.rate_tier2)}/km</div></div>
          </div>
        ))}
        {manual && <>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginTop: 10 }}>
            <label className="m-field"><span>Année</span><input type="number" value={rate.year} onChange={e => setRate({ ...rate, year: e.target.value })} /></label>
            <label className="m-field"><span>Limite palier 1 (km)</span><input type="number" value={rate.tier1_limit_km} onChange={e => setRate({ ...rate, tier1_limit_km: e.target.value })} /></label>
            <label className="m-field"><span>Palier 1 ($/km)</span><input type="number" step="0.01" inputMode="decimal" value={rate.rate_tier1} onChange={e => setRate({ ...rate, rate_tier1: e.target.value })} /></label>
            <label className="m-field"><span>Palier 2 ($/km)</span><input type="number" step="0.01" inputMode="decimal" value={rate.rate_tier2} onChange={e => setRate({ ...rate, rate_tier2: e.target.value })} /></label>
          </div>
          <button className="m-btn small" disabled={!rate.rate_tier1 || !rate.rate_tier2}
            onClick={() => run(() => mapi.put('/settings/rates', { year: n(rate.year), rate_tier1: n(rate.rate_tier1), rate_tier2: n(rate.rate_tier2), tier1_limit_km: n(rate.tier1_limit_km) }), `Taux ${rate.year} enregistré`)}>
            Enregistrer le taux {rate.year}</button>
        </>}
      </div>
      <div className="m-card">
        <h2>Catégories des reçus</h2>
        {s.categories.map(c => (
          <div key={c.id} className="m-row" style={{ cursor: 'default', flexWrap: 'wrap' }}>
            <div className="m-grow" style={{ minWidth: 160 }}><div className="t" style={c.is_active ? {} : { textDecoration: 'line-through' }}>{c.name}</div>
              <div className="s">Livres : {c.accounting_category || '—'}</div></div>
            <select style={{ maxWidth: 150 }} value={c.accounting_category_id || ''} onChange={e => run(() => mapi.put(`/settings/categories/${c.id}`, { ...c, accounting_category_id: e.target.value || null }), 'Catégorie reliée')}>
              <option value="">— Catégorie comptable —</option>
              {(s.accounting_categories || []).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
            <button className="m-chip" style={{ border: 0 }} onClick={() => { const nm = window.prompt('Nouveau nom', c.name); if (nm && nm.trim()) run(() => mapi.put(`/settings/categories/${c.id}`, { ...c, name: nm }), 'Renommée') }}>Renommer</button>
            <button className="m-chip" style={{ border: 0 }} onClick={() => run(() => mapi.put(`/settings/categories/${c.id}`, { ...c, is_active: !c.is_active }), c.is_active ? 'Désactivée' : 'Réactivée')}>{c.is_active ? 'Désactiver' : 'Réactiver'}</button>
            <button className={`m-chip ${c.company_vehicle_only ? 'orange' : ''}`} style={{ border: 0 }} title="D34 : réservée aux employés qui ont un véhicule de compagnie"
              onClick={() => run(() => mapi.put(`/settings/categories/${c.id}`, { ...c, company_vehicle_only: !c.company_vehicle_only }), c.company_vehicle_only ? 'Pour tous les employés' : 'Réservée aux véhicules de compagnie')}>
              {c.company_vehicle_only ? '🚚 Véhicules seulement' : 'Pour tous'}</button>
          </div>
        ))}
        <div style={{ marginTop: 10 }}>
          <input className="m-search" value={cat.name} onChange={e => setCat({ ...cat, name: e.target.value })} placeholder="Nouvelle catégorie" />
          <select className="m-search" style={{ marginTop: 8 }} value={cat.accounting_category_id} onChange={e => setCat({ ...cat, accounting_category_id: e.target.value })}>
            <option value="">— Catégorie comptable —</option>
            {(s.accounting_categories || []).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
          <button className="m-btn small" style={{ marginTop: 8 }} disabled={!cat.name.trim()}
            onClick={() => run(async () => { const r = await mapi.post('/settings/categories', { name: cat.name, accounting_category_id: cat.accounting_category_id || null, sort_order: s.categories.length }); setCat({ name: '', accounting_category_id: '' }); return r }, 'Catégorie ajoutée')}>Ajouter</button>
        </div>
      </div>
    </div>
  )
}
