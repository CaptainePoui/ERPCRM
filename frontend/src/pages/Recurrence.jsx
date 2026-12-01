import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import DocumentView from '../components/DocumentView'
import AutoRecurringToggle from '../components/AutoRecurringToggle'
import { todayIso } from '../utils/date'
import { askConfirm, showAlert } from '../components/Dialog'
import DashStrip, { DashFilterBar, money } from '../components/DashStrip'

const FREQ_LABELS = { hebdomadaire: 'Hebdomadaire', mensuel: 'Mensuelle', bimestriel: 'Bimestrielle', trimestriel: 'Trimestrielle', biannuel: 'Biannuelle', annuel: 'Annuelle' }

// Pause de facturation (TASK-005.26) : debut + fin, ou debut + duree (mois et jours) -- l'un calcule l'autre
function addPeriod(iso, months, days) {
  const [y, m, d] = iso.split('-').map(Number)
  const t = new Date(Date.UTC(y, m - 1 + (months || 0), 1))
  const last = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 1, 0)).getUTCDate()
  t.setUTCDate(Math.min(d, last) + (days || 0))
  return t.toISOString().slice(0, 10)
}
function diffPeriod(a, b) {
  let months = 0
  while (addPeriod(a, months + 1, 0) <= b) months++
  const base = addPeriod(a, months, 0)
  return { months, days: Math.round((Date.parse(b) - Date.parse(base)) / 86400000) }
}

function PauseBox({ rb, onChanged }) {
  const today = todayIso()
  const [start, setStart] = useState(rb.pause_start || (rb.unpaused_next > today ? rb.unpaused_next : rb.unpaused_next))
  const [end, setEnd] = useState(rb.pause_end || '')
  const dur = start && end && end > start ? diffPeriod(start, end) : { months: '', days: '' }
  const [err, setErr] = useState(null)
  const setDur = (months, days) => setEnd(addPeriod(start, parseInt(months) || 0, parseInt(days) || 0))
  async function save() {
    setErr(null)
    try { await api.put(`/v1/recurring-billing/${rb.id}/pause`, { pause_start: start, pause_end: end }); onChanged() }
    catch (e) { setErr(e.response?.data?.detail || 'Pause impossible') }
  }
  async function clear() {
    if (!await askConfirm('Annuler la pause ? La facturation reprend au cycle normal.')) return
    await api.delete(`/v1/recurring-billing/${rb.id}/pause`); onChanged()
  }
  const left = rb.pause_end ? Math.max(0, Math.round((Date.parse(rb.pause_end) - Date.parse(today)) / 86400000)) : 0
  const inp = { padding: '4px 6px', fontSize: 13 }
  return (
    <div style={{ border: '1px dashed var(--c-border)', borderRadius: 8, padding: 10, marginBottom: 12, fontSize: 13 }}>
      <div style={{ fontWeight: 600, marginBottom: 6 }}>Pause de facturation</div>
      {rb.pause_start && (
        <div style={{ color: '#D97706', marginBottom: 8 }}>
          En pause du {rb.pause_start} au {rb.pause_end} — reprise le {rb.pause_end}{left > 0 ? ` (reste ${left} jour${left > 1 ? 's' : ''})` : ''}
          <button className="btn-secondary" style={{ fontSize: 11, padding: '2px 8px', marginLeft: 8 }} onClick={clear}>Annuler la pause</button>
        </div>
      )}
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <label>Début <input type="date" style={inp} value={start} onChange={e => setStart(e.target.value)} /></label>
        <label>Fin (reprise) <input type="date" style={inp} value={end} onChange={e => setEnd(e.target.value)} /></label>
        <span style={{ color: 'var(--c-muted)' }}>ou durée</span>
        <label><input type="number" min="0" style={{ ...inp, width: 60 }} value={dur.months} onChange={e => setDur(e.target.value, dur.days)} /> mois</label>
        <label><input type="number" min="0" style={{ ...inp, width: 60 }} value={dur.days} onChange={e => setDur(dur.months, e.target.value)} /> jours</label>
        <button className="btn-primary" style={{ fontSize: 12, padding: '4px 12px' }} disabled={!start || !end || end <= start} onClick={save}>
          {rb.pause_start ? 'Modifier la pause' : 'Mettre en pause'}</button>
      </div>
      <div style={{ fontSize: 11, color: 'var(--c-faint)', marginTop: 6 }}>Aucune facture pour les cycles qui commencent pendant la pause ; à la reprise, la facturation repart de cette date, au même rythme.</div>
      {err && <div style={{ color: '#DC2626', marginTop: 6 }}>{err}</div>}
    </div>
  )
}

// La prochaine facture de la facture periodique, rendue comme une vraie facture (TASK-005.26) -- rien n'est enregistre
function RecurringDocument({ rb }) {
  const [doc, setDoc] = useState(null)
  const [err, setErr] = useState(false)
  const version = `${rb.subtotal}|${rb.current_cycle_start}|${rb.lines.length}|${rb.pause_end}`
  useEffect(() => {
    let alive = true
    setErr(false)
    api.get(`/v1/recurring-billing/${rb.id}/preview`).then(r => alive && setDoc(r.data)).catch(() => alive && setErr(true))
    return () => { alive = false }
  }, [rb.id, version])
  if (err) return <div style={{ color: 'var(--c-faint)', padding: 16 }}>Document non disponible.</div>
  if (!doc) return <div className="loading">Chargement de la facture...</div>
  return <DocumentView html={doc.html} pages={doc.pages} />
}

// TASK-059 : tableau de bord des factures periodiques (calcule sur la liste) ; chaque carte filtre la liste.
// Revenu mensuel : sous-total ramene a un mois selon la frequence, actives et pas en pause.
const PER_MONTH = { hebdomadaire: 52 / 12, mensuel: 1, bimestriel: 1 / 2, trimestriel: 1 / 3, biannuel: 1 / 6, annuel: 1 / 12 }
const plusDays = n => { const d = new Date(); d.setDate(d.getDate() + n); return d.toLocaleDateString('en-CA') }
const paused = rb => rb.pause_start && rb.pause_start <= todayIso() && (!rb.pause_end || rb.pause_end > todayIso())
const RB_MATCH = {
  actives: rb => rb.is_active && !paused(rb),
  dues: rb => rb.is_active && rb.lines.length > 0 && rb.current_cycle_start <= todayIso(),
  semaine: rb => rb.is_active && rb.current_cycle_start > todayIso() && rb.current_cycle_start <= plusDays(7),
  mois: rb => rb.is_active && rb.current_cycle_start > todayIso() && rb.current_cycle_start <= plusDays(30),
  pause: rb => rb.is_active && !!rb.pause_start && (!rb.pause_end || rb.pause_end > todayIso()),
  fin: rb => rb.is_active && rb.end_date && rb.end_date >= todayIso() && rb.end_date <= plusDays(60),
  inactives: rb => !rb.is_active,
}
function RecurrenceDashboard({ items, active, onPick }) {
  const is = key => active?.key === key
  const pick = (key, label) => onPick(is(key) ? null : { key, label })
  const of = k => items.filter(RB_MATCH[k])
  const tot = (rows, f = rb => rb.next_total) => rows.reduce((s, rb) => s + Number(f(rb) || 0), 0)
  const act = of('actives'), dues = of('dues'), sem = of('semaine'), mois = of('mois'), pau = of('pause'), fin = of('fin'), ina = of('inactives')
  const mrr = tot(act, rb => rb.subtotal * (PER_MONTH[rb.frequency] || 1))
  return <DashStrip storageKey="recurrenceDashTab" tabs={[
    { key: 'resume', label: 'Résumé', cards: [
      { key: 'actives', label: 'Revenu mensuel récurrent', value: money(mrr), tone: 'green', active: is('actives'), onClick: () => pick('actives', 'Actives'),
        sub: `${act.length} actives · ${money(mrr * 12)} par année (avant taxes)` },
      { key: 'dues', label: 'À facturer maintenant', value: money(tot(dues)), tone: dues.length ? 'red' : undefined, active: is('dues'),
        onClick: () => pick('dues', 'Cycle dû, pas encore facturé'), sub: `${dues.length} cycles dus` },
      { key: 'semaine', label: 'Dans les 7 prochains jours', value: money(tot(sem)), active: is('semaine'), onClick: () => pick('semaine', 'Dans les 7 prochains jours'),
        sub: `${sem.length} factures (taxes incluses)` },
      { key: 'mois', label: 'Dans les 30 prochains jours', value: money(tot(mois)), active: is('mois'), onClick: () => pick('mois', 'Dans les 30 prochains jours'),
        sub: `${mois.length} factures (taxes incluses)` },
    ] },
    { key: 'suivi', label: 'À surveiller', cards: [
      { key: 'pause', label: 'En pause', value: pau.length, active: is('pause'), onClick: () => pick('pause', 'En pause'), sub: 'pause en cours ou prévue' },
      { key: 'fin', label: 'Se terminent bientôt', value: fin.length, active: is('fin'), onClick: () => pick('fin', 'Se terminent dans 60 jours'), sub: 'date de fin dans 60 jours' },
      { key: 'inactives', label: 'Inactives', value: ina.length, active: is('inactives'), onClick: () => pick('inactives', 'Inactives'), sub: 'ne facturent plus' },
    ] },
  ]} />
}

export default function Recurrence({ companyId = null }) {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [expanded, setExpanded] = useState(null)
  const navigate = useNavigate()

  function load() {
    setLoading(true)
    api.get('/v1/recurring-billing', { params: companyId ? { company_id: companyId } : {} }).then(r => setItems(r.data)).finally(() => setLoading(false))
  }
  useEffect(() => { load() }, [])

  async function generateInvoice(id) {
    if (!await askConfirm('Générer une facture maintenant avec les lignes actuelles de cette récurrence ?')) return
    try {
      const r = await api.post(`/v1/recurring-billing/${id}/generate-invoice`)
      load()
      if (r.data?.covered) showAlert(r.data.detail)   // cycle couvert par un echange (troc) : aucune facture
      if (r.data?.invoice_id) navigate(`/invoices/${r.data.invoice_id}`)   // redirige dans la fiche du client
    } catch (e) { showAlert(e.response?.data?.detail || 'Génération impossible') }
  }

  async function saveEndDate(rb, value) {
    try {
      await api.put(`/v1/recurring-billing/${rb.id}`, value ? { end_date: value } : { clear_end_date: true })
      load()
    } catch (e) { showAlert(e.response?.data?.detail || 'Date de fin invalide') }
  }

  // TASK-005.33 (Philippe 2026-11-16) : chaque facture creee par cette facture periodique est « a regler en troc »
  async function saveBarter(rb, value) {
    try {
      await api.put(`/v1/recurring-billing/${rb.id}`, { barter_settlement: value })
      load()
    } catch (e) { showAlert(e.response?.data?.detail || 'Changement impossible') }
  }

  const [search, setSearch] = useState('')
  const [dash, setDash] = useState(null)        // TASK-059
  const q = search.trim().toLowerCase()
  const shown = items.filter(rb => !dash || RB_MATCH[dash.key](rb)).filter(rb => !q || [rb.company_name, rb.name, rb.site_label].some(v => (v || '').toLowerCase().includes(q)))

  async function removeLine(lineId) {
    if (!await askConfirm('Retirer cette ligne de la récurrence ?')) return
    await api.delete(`/v1/recurring-billing/lines/${lineId}`)
    load()
  }

  const fmt = n => `${parseFloat(n || 0).toFixed(2)} $`

  return (
    <div>
      {!companyId && <>
      <h1 style={{ margin: 0, fontSize: 24, fontWeight: 700, color: 'var(--c-text)' }}>Factures périodiques</h1>
      <p style={{ color: 'var(--c-muted)', fontSize: 14, marginTop: 8, marginBottom: 16 }}>
        Une compagnie peut avoir plusieurs factures périodiques (ex. une par succursale). Celle marquée
        « Téléphonie » est liée au tenant SIPV : mise à jour automatiquement quand un poste ou un DID est
        ajouté ou retiré. Une date de fin (optionnelle) arrête la facturation ; un cycle déjà facturé ne peut
        pas être généré deux fois, et un cycle oublié est rattrapé (le plus ancien d'abord).
      </p>
      <AutoRecurringToggle settingKey="recurring_auto_sales"
        onText="Chaque cycle dû crée sa facture, émise mais « non transmise » : rien n'est envoyé au client tant que vous ne l'envoyez pas (filtre « Non transmises » dans Factures)."
        offText="Les factures se génèrent à la main (« Générer une facture maintenant » sur chaque récurrence)." />
      {!loading && <RecurrenceDashboard items={items} active={dash} onPick={setDash} />}
      <DashFilterBar dash={dash} count={shown.length} noun="périodique" onClear={() => setDash(null)} />
      <input className="search-input" placeholder="Rechercher (client, nom, succursale)..." value={search} onChange={e => setSearch(e.target.value)} style={{ marginBottom: 16 }} />
      </>}

      {loading ? <div className="loading">Chargement...</div> : items.length === 0 ? (
        <div className="empty-tab">{companyId ? 'Aucune facture périodique pour ce client.' : 'Aucune récurrence — active un tenant SIPV depuis une fiche compagnie pour en créer une.'}</div>
      ) : (
        shown.map(rb => companyId && expanded !== rb.id ? (
          <div key={rb.id} style={{ marginBottom: 20 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8 }}>
              {rb.pause_start && <span style={{ fontSize: 12, fontWeight: 600, color: '#D97706' }}>En pause jusqu'au {rb.pause_end}</span>}
              {!rb.is_active && <span style={{ fontSize: 12, color: 'var(--c-faint)' }}>Inactive</span>}
              <span style={{ flex: 1 }} />
              <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setExpanded(rb.id)}>Modifier</button>
            </div>
            <RecurringDocument rb={rb} />
          </div>
        ) : (
          <div key={rb.id} style={{ border: '1px solid var(--c-border)', borderRadius: 8, padding: 16, marginBottom: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer' }}
              onClick={() => companyId ? setExpanded(expanded === rb.id ? null : rb.id) : navigate(`/companies/${rb.company_id}?tab=entente`)}>
              <span style={{ fontSize: 12, color: 'var(--c-text-2)', fontFamily: 'monospace', whiteSpace: 'nowrap' }} title="Date de début → date de fin">
                {rb.start_date} → {rb.end_date || '…'}
              </span>
              <div style={{ fontWeight: 700, fontSize: 15, flex: 1 }}>
                {companyId ? (rb.name || rb.company_name) : <span style={{ color: 'var(--brand)' }} title="Ouvrir l'entente dans la fiche du client"
                  onClick={e => { e.stopPropagation(); navigate(`/companies/${rb.company_id}?tab=entente`) }}>{rb.company_name}</span>}
                {!companyId && rb.name && rb.name !== rb.company_name && <span style={{ fontWeight: 400, color: 'var(--c-muted)' }}> · {rb.name}</span>}
                {rb.site_label && <span style={{ fontWeight: 400, fontSize: 12, color: 'var(--c-faint)' }}> (succursale {rb.site_label})</span>}
                {rb.barter_settlement && <span style={{ marginLeft: 8, fontSize: 11, fontWeight: 600, color: 'var(--c-on-amber)', border: '1px solid var(--c-on-amber)', borderRadius: 10, padding: '1px 7px' }}>Troc</span>}
                {rb.is_telephony && <span style={{ marginLeft: 8, fontSize: 11, fontWeight: 600, color: '#2563EB', border: '1px solid #BFDBFE', background: 'var(--c-tint-blue)', borderRadius: 10, padding: '1px 7px' }}>Téléphonie</span>}
              </div>
              <span style={{ fontSize: 12, color: 'var(--c-muted)', whiteSpace: 'nowrap' }} title="Début du dernier cycle facturé">{rb.last_invoice_date ? `dernière : ${rb.last_invoice_date}` : 'jamais facturée'}</span>
              {rb.pause_start && <span style={{ fontSize: 11, fontWeight: 600, color: '#D97706', border: '1px solid #D97706', borderRadius: 10, padding: '1px 7px' }} title={`Reprise le ${rb.pause_end}`}>En pause</span>}
              <span style={{ fontSize: 12, color: rb.is_active ? '#059669' : 'var(--c-faint)' }}>{rb.is_active ? 'Active' : 'Inactive'}</span>
              <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>{FREQ_LABELS[rb.frequency] || rb.frequency}</span>
              <span style={{ fontSize: 12, fontFamily: 'monospace', whiteSpace: 'nowrap', color: rb.is_active && rb.current_cycle_start <= todayIso() && rb.lines.length ? '#D97706' : 'var(--c-muted)' }}
                title="Prochain cycle à facturer (le plus ancien pas encore facturé)">
                prochaine : {rb.current_cycle_start}
              </span>
              <span style={{ fontWeight: 700, fontFamily: 'monospace', minWidth: 90, textAlign: 'right' }}>{fmt(rb.subtotal)}</span>
              <span style={{ color: 'var(--c-faint)' }}>{expanded === rb.id ? '▾' : '▸'}</span>
            </div>

            {expanded === rb.id && (
              <div style={{ marginTop: 14, borderTop: '1px solid var(--c-surface-3)', paddingTop: 12 }}>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 13, color: 'var(--c-text-2)', marginBottom: 10 }}>
                  Date de fin (optionnelle)
                  <input type="date" defaultValue={rb.end_date || ''} onBlur={e => { if ((e.target.value || null) !== (rb.end_date || null)) saveEndDate(rb, e.target.value) }} />
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 13, color: 'var(--c-text-2)', marginBottom: 10, marginLeft: 24 }}
                  title="Chaque facture créée sera marquée « À régler en troc » : pas de frais de retard, comptée dans le troc et non dans les retards. Un paiement du client s'y applique quand même.">
                  <input type="checkbox" checked={!!rb.barter_settlement} onChange={e => saveBarter(rb, e.target.checked)} />
                  À régler en troc
                </label>
                <PauseBox key={`${rb.pause_start}|${rb.pause_end}|${rb.unpaused_next}`} rb={rb} onChanged={load} />
                {rb.lines.length === 0 ? (
                  <div style={{ fontSize: 13, color: 'var(--c-faint)', marginBottom: 10 }}>Aucune ligne pour le cycle actuel.</div>
                ) : (
                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13, marginBottom: 10 }}>
                    <thead>
                      <tr style={{ background: 'var(--c-surface-2)' }}>
                        {['Description', 'Qté', 'Prix unit.', 'Total', ''].map(h => (
                          <th key={h} style={{ textAlign: 'left', padding: '6px 10px', fontSize: 11, fontWeight: 600, color: 'var(--c-muted)', borderBottom: '1px solid var(--c-border)' }}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {rb.lines.map(l => (
                        <tr key={l.id} style={{ borderBottom: '1px solid var(--c-surface-3)' }}>
                          <td style={{ padding: '6px 10px' }}>
                            {l.description}
                            {l.is_prorata_credit && <span style={{ marginLeft: 6, fontSize: 10, color: '#D97706', fontWeight: 600 }}>PRORATA</span>}
                          </td>
                          <td style={{ padding: '6px 10px' }}>{l.qty}</td>
                          <td style={{ padding: '6px 10px', fontFamily: 'monospace' }}>{fmt(l.unit_price)}</td>
                          <td style={{ padding: '6px 10px', fontFamily: 'monospace' }}>{fmt(l.qty * l.unit_price)}</td>
                          <td style={{ padding: '6px 10px' }}><button className="inv-del-btn" onClick={() => removeLine(l.id)}>✕</button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: 12, color: 'var(--c-faint)' }}>Départ : {rb.start_date}
                    {companyId && <button className="btn-secondary" style={{ fontSize: 12, marginLeft: 12 }} onClick={() => setExpanded(null)}>Terminé</button>}</span>
                  <button className="btn-primary" style={{ fontSize: 12, padding: '5px 12px' }}
                    disabled={rb.lines.length === 0} onClick={() => generateInvoice(rb.id)}>
                    Générer une facture maintenant
                  </button>
                </div>
              </div>
            )}
          </div>
        ))
      )}
    </div>
  )
}
