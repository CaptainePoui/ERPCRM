// Bande de tableau de bord compacte, commune a toutes les pages (TASK-059, Philippe 2026-11-14 : « petite affaire cute et
// compacte… en haut, et des petits onglets si tu as besoin de plus d'informations »). Modele : components/InvoicesDashboard.jsx.
// tabs = [{ key, label, cards: [{ key?, label, value, sub, tone, onClick, children }] }] ; storageKey garde l'onglet choisi.
import { useState } from 'react'

export const money = v => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(v || 0)

export function DashCard({ label, value, sub, tone, active, onClick, children }) {
  const Tag = onClick ? 'button' : 'div'      // une boite sans clic a elle laisse passer les clics de ses lignes
  const color = tone === 'red' ? 'var(--c-on-red, #DC2626)' : tone === 'green' ? 'var(--c-on-green, #059669)' : 'var(--c-text)'
  return (
    <Tag type={onClick ? 'button' : undefined} onClick={onClick}
      style={{ flex: '1 1 0', minWidth: 0, textAlign: 'left', padding: '8px 12px', borderRadius: 10, cursor: onClick ? 'pointer' : 'default',
               background: active ? 'var(--c-tint-blue, rgba(37,99,235,.12))' : 'var(--c-surface)', color: 'var(--c-text)',
               border: `1px solid ${active ? 'var(--brand, #2563EB)' : 'var(--c-border)'}` }}>
      <div style={{ fontSize: 11, color: 'var(--c-muted)', textTransform: 'uppercase', letterSpacing: '.04em', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</div>
      {value != null && <div style={{ fontSize: 19, fontWeight: 700, color, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{value}</div>}
      {sub && <div style={{ fontSize: 12, color: 'var(--c-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{sub}</div>}
      {children}
    </Tag>
  )
}

// Petite liste cliquable dans une carte (« Qui doit le plus », « Par technicien »…) : rows = [{ key, name, value, active, onClick }]
export function DashList({ rows }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', marginTop: 2 }}>
      {rows.length === 0 && <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>—</span>}
      {rows.map(r => (
        <span key={r.key} role={r.onClick ? 'button' : undefined} tabIndex={r.onClick ? 0 : undefined}
          onClick={r.onClick ? e => { e.stopPropagation(); r.onClick() } : undefined}
          style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 12, cursor: r.onClick ? 'pointer' : 'default', padding: '0 2px', borderRadius: 4,
                   background: r.active ? 'var(--c-tint-blue, rgba(37,99,235,.12))' : 'transparent' }}>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.name}</span>
          <strong style={{ whiteSpace: 'nowrap' }}>{r.value}</strong>
        </span>))}
    </div>
  )
}

export default function DashStrip({ tabs, storageKey }) {
  const [tab, setTab] = useState(() => { try { return localStorage.getItem(storageKey) || tabs[0].key } catch { return tabs[0].key } })
  const cur = tabs.find(t => t.key === tab) || tabs[0]
  function pickTab(k) { setTab(k); try { localStorage.setItem(storageKey, k) } catch { /* navigation privee */ } }
  return (
    <div style={{ marginBottom: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
      {tabs.length > 1 && <div style={{ display: 'flex', gap: 4 }}>
        {tabs.map(t => (
          <button key={t.key} type="button" onClick={() => pickTab(t.key)}
            style={{ fontSize: 12, padding: '2px 10px', borderRadius: 12, cursor: 'pointer', border: '1px solid var(--c-border)',
                     background: cur.key === t.key ? 'var(--brand, #2563EB)' : 'transparent', color: cur.key === t.key ? '#fff' : 'var(--c-muted)' }}>{t.label}</button>
        ))}
      </div>}
      <div style={{ display: 'flex', gap: 8 }}>
        {cur.cards.map((c, i) => <DashCard key={c.key || i} {...c} />)}
      </div>
    </div>
  )
}

// Bandeau « Tableau de bord : X · N lignes  ✕ Retirer le filtre » sous la bande
export function DashFilterBar({ dash, count, noun, onClear }) {
  if (!dash) return null
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, marginBottom: 8 }}>
      <span style={{ color: 'var(--c-muted)' }}>Tableau de bord : <strong style={{ color: 'var(--c-text)' }}>{dash.label}</strong> · {count} {noun}{count > 1 ? 's' : ''}</span>
      <button type="button" className="btn-secondary" style={{ fontSize: 12, padding: '2px 10px' }} onClick={onClear}>✕ Retirer le filtre</button>
    </div>
  )
}

// Debuts de periode « AAAA-MM-JJ » a l'heure locale : ce mois-ci, mois passe, cette annee
const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
export const periodStart = {
  month: () => { const d = new Date(); return iso(new Date(d.getFullYear(), d.getMonth(), 1)) },
  prev: () => { const d = new Date(); return iso(new Date(d.getFullYear(), d.getMonth() - 1, 1)) },
  year: () => `${new Date().getFullYear()}-01-01`,
}
// Filtre de periode d'une carte : { from, to } sur une date « AAAA-MM-JJ »
export const inPeriod = (day, dash) => !!day && day >= dash.from && (!dash.to || day < dash.to)
