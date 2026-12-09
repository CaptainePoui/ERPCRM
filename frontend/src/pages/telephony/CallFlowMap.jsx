// Plan des appels (nommé « Carte des appels » jusqu'au 2026-12-07) — TASK-063 (moteur de configuration téléphonique ; calcul, règles et « Appliquer » dans SIPV, TASK-S065).
// Philippe (2026-12-06) : « construire les configurations téléphoniques sous forme de cartes mentales interactives …
// linéaire, de gauche à droite … générés automatiquement ». La carte est calculée par SIPV à partir des liens réels (rien
// n'est stocké ici). « Modifier » prend le contrôle (verrou de la compagnie, un technicien passe devant un client), chaque
// changement va au brouillon (montré sur la carte, rien ne change pour les appels), « Appliquer » écrit tout d'un coup
// dans SIPV avec le journal avant / après ; brouillon et verrou suivis en direct (TASK-058).
// Retour de Philippe (2026-12-06) : pas de panneau à droite (la carte prend toute la place) → petits menus et fenêtres
// près du bloc ; « + » à côté du bloc et clic droit « Ajouter » ; les 12 touches du pavé apparaissent pour un
// réceptionniste, « Masquer les touches vides » ; déplacer la carte en glissant le fond ; roulette = zoom là où est la
// souris (« comme dans la crypto ») ; − / + / Ajuster gardés ; cadre agrandissable.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import api from '../../services/api'
import { useLiveRefresh } from '../../services/live'
import { askConfirm, showAlert } from '../../components/Dialog'

const COL_GAP = 60      // espace entre deux colonnes (la ligne et sa pastille ronde)
const ROW_GAP = 18      // espace vertical entre deux blocs voisins
const ROW_GAP_EMPTY = 8 // touches vides : plus serrées
const PAD = 40          // marge autour de la carte
const FONT = "600 14px 'Manrope Variable', 'Segoe UI', system-ui, sans-serif"
const FONT_ROOT = "800 18px 'Manrope Variable', 'Segoe UI', system-ui, sans-serif"
const FONT_INFO = "500 12px 'Manrope Variable', 'Segoe UI', system-ui, sans-serif"
const FONT_SMALL = "600 12px 'Manrope Variable', 'Segoe UI', system-ui, sans-serif"
const ZOOM_MIN = 0.25, ZOOM_MAX = 2

// Endroits modifiables depuis la carte (même liste que SIPV, core/flow_drafts.py EDITABLE)
const EDITABLE = { did: ['destination', 'after_message'], ivr: ['option', 'greeting'], ring_group: ['failover'], schedule: ['closed', 'rule'] }
const family = slot => (slot || '').split(':')[0]
const isStep = slot => (slot || '').includes('>')   // étape propre à la construction (« option:1>no_answer »)
const isEditable = link => !!link && (isStep(link.slot) || (EDITABLE[link.owner_kind] || []).includes(family(link.slot)))
const ruleFor = (catalog, link) => isStep(link.slot) ? catalog.find(c => c.slot === 'step') : catalog.find(c => c.owner_kind === link.owner_kind && c.slot === family(link.slot))
const RELATION_KINDS = ['did', 'extension', 'voicemail', 'ivr', 'queue', 'ring_group', 'paging_group', 'parking_lot', 'schedule', 'prompt']
const LS_HIDE = 'callflow.hideEmptyKeys'
const LS_HIDE_IVR = 'callflow.hideEmptyKeysByIvr'

let _canvas
function textWidth(text, font) {
  _canvas = _canvas || document.createElement('canvas')
  const ctx = _canvas.getContext('2d')
  ctx.font = font
  return ctx.measureText(text || '').width
}

function shortEdge(edge) {
  if (!edge || edge === 'Horaire') return null
  const m = edge.match(/^Si personne ne répond \(étape (\d+)\)$/)
  if (m) return `Ensuite · étape ${m[1]}`
  return edge
}

// Retire les touches vides masquées (avant le placement, pour que la carte se resserre) : choix fait pour CE réceptionniste
// (clic droit), sinon la case générale
const emptyHidden = (ivrId, hideEmpty, perIvr) => (perIvr[ivrId] !== undefined ? perIvr[ivrId] : hideEmpty)
function prune(n, hideEmpty, perIvr) {
  const children = (n.children || [])
    .filter(c => !(c.kind === 'empty_key' && emptyHidden(c.link?.owner_id, hideEmpty, perIvr)))
    .map(c => prune(c, hideEmpty, perIvr))
  return { ...n, children }
}

// L'arbre de SIPV -> blocs placés. Chaque libellé de branche (« Option 1 », « Ouvert ») devient son propre petit bloc,
// comme dans l'image de référence : [Option 1] —o— [Poste 222].
function layout(root) {
  const nodes = []
  const links = []
  const colWidth = []

  function measure(n, isEdge, compact) {
    const isRoot = n.kind === 'did'
    const label = n.state === 'inactive' && !isEdge ? `${n.label} (désactivé)` : n.label
    const font = isRoot ? FONT_ROOT : (compact ? FONT_SMALL : FONT)
    const w1 = textWidth(label, font)
    const w2 = n.info && !isEdge && !compact ? textWidth(n.info, FONT_INFO) : 0
    const w = Math.min(Math.max(Math.ceil(Math.max(w1, w2)) + (isRoot ? 48 : 36), compact ? 64 : (isEdge ? 84 : 110)), 320)
    const h = isRoot ? 58 : compact ? 30 : (n.info && !isEdge ? 58 : 42)
    return { w, h, label, compact }
  }

  function expand(n, depth, parent) {
    const edge = shortEdge(n.edge)
    const compact = n.kind === 'empty_key'
    let attachTo = parent
    let d = depth
    if (edge && parent) {
      const e = { key: `${n.key}-edge`, kind: 'edge', label: edge, state: compact ? 'empty' : 'ok', depth: d, children: [], isEdge: true, src: n, changed: !!n.edge_changed, inherited: n.inherited, edgeSkipped: n.edge_skipped }   // la branche n'est « modifiée » que si ses coups changent
      Object.assign(e, measure(e, true, compact))
      parent.children.push(e)
      attachTo = e
      d += 1
    }
    const item = { ...n, depth: d, children: [], src: n }
    Object.assign(item, measure(n, false, compact))
    if (attachTo) attachTo.children.push(item)
    for (const c of n.children || []) expand(c, d + 1, item)
    return item
  }
  const top = expand(root, 0, null)

  function widths(n) {
    colWidth[n.depth] = Math.max(colWidth[n.depth] || 0, n.w)
    n.children.forEach(widths)
  }
  widths(top)
  const colX = [PAD]
  for (let i = 1; i < colWidth.length; i++) colX[i] = colX[i - 1] + colWidth[i - 1] + COL_GAP

  let cursor = PAD
  function place(n) {
    n.x = colX[n.depth]
    if (!n.children.length) {
      n.y = cursor
      cursor += n.h + (n.compact ? ROW_GAP_EMPTY : ROW_GAP)
    } else {
      n.children.forEach(place)
      const first = n.children[0], last = n.children[n.children.length - 1]
      n.y = Math.max(PAD, (first.y + first.h / 2 + last.y + last.h / 2) / 2 - n.h / 2)
    }
    nodes.push(n)
    for (const c of n.children) links.push({ from: n, to: c })
  }
  place(top)
  const width = colX[colX.length - 1] + colWidth[colWidth.length - 1] + PAD
  const height = Math.max(cursor + PAD, ...nodes.map(n => n.y + n.h + PAD))
  return { nodes, links, width, height }
}

function stateStyle(n, selected) {
  const base = {
    position: 'absolute', left: n.x, top: n.y, width: n.w, height: n.h, boxSizing: 'border-box',
    display: 'flex', flexDirection: 'column', justifyContent: 'center', padding: '0 14px',
    // bordure toujours en propriétés séparées (largeur / style / couleur) : mélanger « border » et ses parties faisait
    // disparaître la bordure d'un bloc après l'avoir sélectionné puis désélectionné
    borderRadius: 12, borderWidth: 2, borderStyle: 'solid', borderColor: 'var(--brand)', outline: 'none', outlineOffset: 0,
    background: 'var(--c-surface)', color: 'var(--c-text)', boxShadow: 'none',
    cursor: 'pointer', transition: 'box-shadow .15s', userSelect: 'none',
  }
  if (n.kind === 'did') Object.assign(base, { borderWidth: 3, borderRadius: 14, padding: '0 20px' })
  if (n.kind === 'edge') Object.assign(base, { color: 'var(--c-text-2)', alignItems: 'center' })
  if (n.kind === 'greeting') Object.assign(base, { borderWidth: 1.5 })
  if (n.compact) Object.assign(base, { borderRadius: 9, borderWidth: 1.5, borderStyle: 'dashed', borderColor: 'var(--c-border-strong)', color: 'var(--c-faint)', padding: '0 10px', alignItems: 'center' })
  if (n.state === 'missing') Object.assign(base, { borderColor: 'var(--c-on-red)', borderStyle: 'dashed', background: 'var(--c-tint-red)', color: 'var(--c-on-red)' })
  if (n.state === 'inactive') Object.assign(base, { borderColor: 'var(--c-border-strong)', color: 'var(--c-muted)' })
  if (n.state === 'loop') Object.assign(base, { borderStyle: 'dashed', color: 'var(--c-text-2)' })
  if (n.state === 'terminal') Object.assign(base, { borderColor: 'var(--c-border-strong)', color: 'var(--c-text-2)' })
  if (n.state === 'empty' && !n.compact) Object.assign(base, { borderColor: 'var(--c-border-strong)', borderStyle: 'dashed', color: 'var(--c-muted)' })
  if (n.state === 'skipped' || n.edgeSkipped) Object.assign(base, { opacity: 0.4, borderColor: 'var(--c-border-strong)', color: 'var(--c-muted)' })   // sauté (pas de double)
  if (n.changed) Object.assign(base, { outline: '2px dashed #D97706', outlineOffset: 3 })   // changé dans le brouillon
  // choisi : plein bleu avec un contour bleu clair bien visible et un halo (comme l'« option 1 » de l'image de référence)
  if (selected) Object.assign(base, { background: 'var(--brand)', borderColor: '#9FD0FF', borderStyle: 'solid', borderWidth: n.kind === 'did' ? 3 : 2, color: '#fff', boxShadow: '0 0 0 4px rgba(61, 143, 224, 0.35)' })
  return base
}

function IssueBadge({ issues }) {
  if (!issues?.length) return null
  const err = issues.some(i => i.level === 'error')
  return (
    <span title={issues.map(i => i.message).join('\n')} style={{
      position: 'absolute', top: -9, right: -9, minWidth: 20, height: 20, borderRadius: 10, padding: '0 5px', boxSizing: 'border-box',
      background: err ? 'var(--c-on-red)' : '#D97706', color: '#fff', fontSize: 12, fontWeight: 800,
      display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 0 2px var(--c-surface)',
    }}>{err ? '!' : issues.length}</span>
  )
}

function Connectors({ links }) {
  const paths = [], dots = []
  const byParent = new Map()
  for (const l of links) {
    if (!byParent.has(l.from)) byParent.set(l.from, [])
    byParent.get(l.from).push(l.to)
  }
  for (const [p, kids] of byParent) {
    const px = p.x + p.w, py = p.y + p.h / 2
    const withDot = kids.length > 1 || p.kind === 'edge'
    const jx = withDot ? px + 18 : px
    const faint = p.compact
    if (withDot) {
      paths.push(<path key={`${p.key}-stub`} d={`M ${px} ${py} L ${jx - 6} ${py}`} opacity={faint ? 0.35 : 1} />)
      dots.push(<circle key={`${p.key}-dot`} cx={jx} cy={py} r={faint ? 4 : 6} opacity={faint ? 0.35 : 1} />)
    }
    for (const c of kids) {
      const cx = c.x, cy = c.y + c.h / 2
      const sx = withDot ? jx + (faint ? 4 : 6) : jx
      const dx = Math.max((cx - sx) / 2, 12)
      paths.push(<path key={`${p.key}-${c.key}`} opacity={c.compact ? 0.35 : ((c.state === 'skipped' || c.edgeSkipped) ? 0.4 : 1)}
        d={Math.abs(cy - py) < 1 ? `M ${sx} ${py} L ${cx} ${cy}` : `M ${sx} ${py} C ${sx + dx} ${py}, ${cx - dx} ${cy}, ${cx} ${cy}`} />)
    }
  }
  return (
    <>
      <g fill="none" stroke="var(--brand)" strokeWidth={2.5} strokeLinecap="round">{paths}</g>
      <g fill="var(--c-surface)" stroke="var(--brand)" strokeWidth={2.5}>{dots}</g>
    </>
  )
}

// Bandeau du constructeur : qui tient la main, le brouillon, Modifier / Appliquer / Abandonner / Terminer
function BuilderBar({ state, busy, onTake, onApply, onDiscard, onRelease }) {
  const lock = state?.lock
  const count = state?.draft?.count || 0
  const wrap = (bg, fg, children) => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', padding: '10px 14px', borderRadius: 12, background: bg, color: fg, fontSize: 14 }}>{children}</div>
  )
  if (state?.editing) {
    return wrap('var(--c-tint-blue)', 'var(--c-on-blue)', <>
      <span style={{ fontWeight: 800 }}>Vous modifiez la configuration</span>
      <span style={{ flex: 1 }}>{count ? `${count} changement${count > 1 ? 's' : ''} en brouillon — rien ne change pour les appels avant « Appliquer »` : 'Cliquez un bloc (ou clic droit) pour le changer'}</span>
      <button className="btn-primary" disabled={!count || busy} onClick={onApply}>Appliquer{count ? ` (${count})` : ''}</button>
      <button className="btn-secondary" disabled={!count || busy} onClick={onDiscard}>Abandonner</button>
      <button className="btn-secondary" disabled={busy} onClick={onRelease}>Terminer</button>
    </>)
  }
  if (lock) {
    const client = lock.holder_type === 'client'
    return wrap('var(--c-tint-amber)', 'var(--c-on-amber)', <>
      <span style={{ fontWeight: 800 }}>{lock.holder_label} modifie la configuration en ce moment</span>
      <span style={{ flex: 1 }}>{count ? `Brouillon : ${count} changement${count > 1 ? 's' : ''} (suivi en direct)` : 'Aucun changement en brouillon pour l\'instant'}</span>
      {client
        ? <button className="btn-primary" disabled={busy} onClick={onTake}>Prendre le contrôle</button>
        : <span style={{ fontSize: 13 }}>Attendez qu'il ait terminé.</span>}
    </>)
  }
  return wrap('var(--c-surface)', 'var(--c-text-2)', <>
    <span style={{ fontWeight: 700, color: 'var(--c-text)' }}>Lecture seule</span>
    <span style={{ flex: 1 }}>{count ? `Brouillon non appliqué de ${state.draft.updated_by_label} : ${count} changement${count > 1 ? 's' : ''}` : 'La carte montre la configuration réelle.'}</span>
    <button className="btn-primary" disabled={busy} onClick={onTake}>Modifier</button>
  </>)
}

// Petit menu d'actions près du bloc (clic ou clic droit) — se ferme en cliquant à côté (aucune saisie dedans)
function ActionMenu({ menu, onClose }) {
  const ref = useRef(null)
  useEffect(() => {
    const down = e => { if (ref.current && !ref.current.contains(e.target)) onClose() }
    const key = e => { if (e.key === 'Escape') onClose() }
    setTimeout(() => document.addEventListener('mousedown', down), 0)
    document.addEventListener('keydown', key)
    return () => { document.removeEventListener('mousedown', down); document.removeEventListener('keydown', key) }
  }, [onClose])
  return (
    <div ref={ref} data-menu="1" style={{
      position: 'absolute', left: menu.x, top: menu.y, zIndex: 20, minWidth: 240, maxWidth: 360,
      background: 'var(--c-surface)', border: '1px solid var(--c-border-strong)', borderRadius: 12, boxShadow: 'var(--c-shadow-pop)', padding: 6,
    }}>
      <div style={{ padding: '6px 10px 8px', fontSize: 12, color: 'var(--c-muted)', fontWeight: 700 }}>{menu.title}</div>
      {menu.issues?.map((i, k) => (
        <div key={`i${k}`} style={{ margin: '0 4px 6px', fontSize: 12, padding: '6px 8px', borderRadius: 8,
          background: i.level === 'error' ? 'var(--c-tint-red)' : 'var(--c-tint-amber)', color: i.level === 'error' ? 'var(--c-on-red)' : 'var(--c-on-amber)' }}>{i.message}</div>
      ))}
      {menu.items.length === 0 && <div style={{ padding: '6px 10px', fontSize: 13, color: 'var(--c-faint)' }}>Rien à faire ici</div>}
      {menu.items.map(it => (
        <button key={it.label} onClick={() => { onClose(); it.run() }}
          style={{ display: 'block', width: '100%', textAlign: 'left', padding: '8px 10px', border: 'none', borderRadius: 8, background: 'none',
            cursor: 'pointer', fontSize: 14, fontWeight: 600, color: it.danger ? 'var(--c-on-red)' : 'var(--c-text)' }}
          onMouseEnter={e => { e.currentTarget.style.background = 'var(--c-surface-3)' }}
          onMouseLeave={e => { e.currentTarget.style.background = 'none' }}>
          {it.label}
        </button>
      ))}
    </div>
  )
}

// Fenêtre « Choisir la destination » : d'abord de grosses boîtes (Poste, Messagerie, Message, Réceptionniste, File ;
// en petit Raccrocher et Numéro externe), puis la liste de cette catégorie seulement (Philippe, 2026-12-07 : « j'ai vu
// poste 104, je n'ai pas vu que c'était messagerie … si j'avais vu un gros bouton Messagerie »). Seules les catégories
// permises à cet endroit (règles de SIPV) apparaissent. Se ferme seulement par Annuler ou en choisissant.
const CATEGORIES = [
  { key: 'extension', label: 'Poste', hint: 'Faire sonner un poste' },
  { key: 'voicemail', label: 'Messagerie', hint: 'Laisser un message dans une boîte vocale' },
  { key: 'message', label: 'Message', hint: 'Faire entendre un message enregistré' },
  { key: 'ivr', label: 'Réceptionniste', hint: 'Un menu avec des options (touches)' },
  { key: 'queue', label: "File d'attente", hint: 'Attendre le prochain agent libre' },
]
function categoryItems(library, cat) {
  const out = []
  const seen = new Set()
  for (const item of library) {
    const val = item.as?.[cat]
    if (val === undefined) continue
    let label = item.label
    if (cat === 'voicemail') {
      if (seen.has(val)) continue          // une seule ligne par boîte vocale
      const name = item.label.split(' — ')[1]
      label = `Messagerie ${val}${name ? ` — ${name}` : ''}`
    }
    seen.add(val)
    out.push({ key: `${cat}|${val}`, label: label + (item.active ? '' : ' (désactivé)'), ttype: cat, tval: val })
  }
  return out
}
function DestinationPicker({ picker, library, catalog, onPick, onCancel, onCreateIvr }) {
  const [cat, setCat] = useState(null)        // catégorie choisie, ou 'external'
  const [q, setQ] = useState('')
  const [newName, setNewName] = useState(null) // création d'un réceptionniste : nom en cours (null = fermé)
  const [creating, setCreating] = useState(false)
  async function create(name) {
    const n = (name || '').trim()
    if (!n) return
    setCreating(true)
    try { const item = await onCreateIvr(n); if (item) onPick({ ttype: 'ivr', tval: item.id }) } finally { setCreating(false) }
  }
  const [ext, setExt] = useState('')
  const rule = ruleFor(catalog, picker.link)
  const accepts = rule?.accepts || []
  const cats = CATEGORIES.filter(c => accepts.includes(c.key)).map(c => ({ ...c, items: categoryItems(library, c.key) }))
  const digits = ext.replace(/\D/g, '')
  const extOk = digits.length === 10 || (digits.length === 11 && digits.startsWith('1'))
  const fmt = d => { const x = d.length === 11 ? d.slice(1) : d; return `${x.slice(0, 3)}-${x.slice(3, 6)}-${x.slice(6)}` }
  const big = { display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4, padding: '16px 18px', borderRadius: 12, border: '1.5px solid var(--c-border-strong)', background: 'var(--c-surface)', color: 'var(--c-text)', cursor: 'pointer', textAlign: 'left' }
  const current = cats.find(c => c.key === cat)
  const shown = current ? current.items.filter(i => i.label.toLowerCase().includes(q.trim().toLowerCase())) : []
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 'min(640px, 94vw)' }}>
        <div className="modal-title">{picker.title}</div>
        {!cat && <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: 10 }}>
            {cats.map(c => (
              <button key={c.key} style={{ ...big, opacity: c.items.length ? 1 : 0.5 }} disabled={!c.items.length} onClick={() => { setCat(c.key); setQ('') }}
                onMouseEnter={e => { e.currentTarget.style.borderColor = 'var(--brand)' }} onMouseLeave={e => { e.currentTarget.style.borderColor = 'var(--c-border-strong)' }}>
                <span style={{ fontSize: 16, fontWeight: 800 }}>{c.label}</span>
                <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>{c.items.length ? c.hint : 'Aucun dans cette compagnie'}</span>
              </button>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 16, marginTop: 14, fontSize: 13 }}>
            {accepts.includes('hangup') && <button className="btn-secondary" style={{ padding: '4px 10px' }} onClick={() => onPick({ ttype: 'hangup', tval: '' })}>Raccrocher</button>}
            {accepts.includes('external') && <button className="btn-secondary" style={{ padding: '4px 10px' }} onClick={() => setCat('external')}>Numéro externe…</button>}
          </div>
        </>}
        {cat === 'external' && <>
          <div style={{ fontSize: 14, color: 'var(--c-text-2)', marginBottom: 8 }}>Numéro de téléphone externe (cellulaire, autre bureau) :</div>
          <input className="ifield" autoFocus placeholder="514-555-1234" value={ext} onChange={e => setExt(e.target.value)} style={{ width: 220 }} />
          {ext && !extOk && <div style={{ fontSize: 12, color: 'var(--c-on-red)', marginTop: 6 }}>10 chiffres, par exemple 514-555-1234</div>}
          <div className="modal-actions">
            <button className="btn-secondary" onClick={() => setCat(null)}>← Retour</button>
            <button className="btn-primary" disabled={!extOk} onClick={() => onPick({ ttype: 'external', tval: digits.length === 11 ? digits.slice(1) : digits })}>
              {extOk ? `Envoyer vers ${fmt(digits)}` : 'OK'}
            </button>
          </div>
        </>}
        {current && <>
          <input className="ifield" autoFocus placeholder={`Rechercher (${current.label.toLowerCase()})…`} value={q} onChange={e => setQ(e.target.value)} style={{ width: '100%' }} />
          <div style={{ maxHeight: '50vh', overflowY: 'auto', marginTop: 10, display: 'flex', flexDirection: 'column', gap: 4 }}>
            {/* comme la recherche de contacts : un nom qui n'existe pas propose de le créer */}
            {cat === 'ivr' && q.trim() && !current.items.some(i => i.label.toLowerCase() === `réceptionniste ${q.trim().toLowerCase()}`) && (
              <button disabled={creating} onClick={() => create(q)} style={{ textAlign: 'left', padding: '9px 12px', borderRadius: 8, border: '1.5px dashed var(--brand)', background: 'var(--c-tint-blue)', color: 'var(--c-on-blue)', cursor: 'pointer', fontSize: 14, fontWeight: 700 }}>
                + Créer « {q.trim()} »
              </button>
            )}
            {shown.length === 0 && !(cat === 'ivr' && q.trim()) && <div style={{ padding: 10, color: 'var(--c-muted)', fontSize: 14 }}>Rien ne correspond.</div>}
            {shown.map(i => (
              <button key={i.key} onClick={() => onPick(i)} style={{ textAlign: 'left', padding: '9px 12px', borderRadius: 8, border: '1px solid var(--c-border)', background: 'var(--c-surface)', color: 'var(--c-text)', cursor: 'pointer', fontSize: 14, fontWeight: 600 }}
                onMouseEnter={e => { e.currentTarget.style.borderColor = 'var(--brand)' }} onMouseLeave={e => { e.currentTarget.style.borderColor = 'var(--c-border)' }}>
                {i.label}
              </button>
            ))}
          </div>
          {cat === 'ivr' && newName !== null && (
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 12, padding: 10, borderRadius: 10, background: 'var(--c-surface-2)', border: '1px solid var(--c-border)' }}>
              <input className="ifield" autoFocus placeholder="Nom du nouveau réceptionniste" value={newName} onChange={e => setNewName(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') create(newName) }} style={{ flex: 1 }} />
              <button className="btn-primary" disabled={!newName.trim() || creating} onClick={() => create(newName)}>Créer</button>
              <button className="btn-secondary" onClick={() => setNewName(null)}>Annuler</button>
            </div>
          )}
          <div className="modal-actions" style={{ justifyContent: 'space-between' }}>
            <div style={{ display: 'flex', gap: 8 }}>
              {cat === 'ivr' && newName === null && <button className="btn-secondary" onClick={() => setNewName(q.trim())}>+ Créer un nouveau réceptionniste</button>}
              <button className="btn-secondary" onClick={() => { setCat(null); setNewName(null) }}>← Retour</button>
            </div>
            <button className="btn-secondary" onClick={onCancel}>Annuler</button>
          </div>
        </>}
        {!cat && <div className="modal-actions"><button className="btn-secondary" onClick={onCancel}>Annuler</button></div>}
      </div>
    </div>
  )
}

// Fenêtre « Nombre de sonneries » (5 secondes par sonnerie) — boutons seulement
function CoupsDialog({ initial, onOk, onCancel }) {
  const [coups, setCoups] = useState(initial || 4)
  const ok = Number.isInteger(+coups) && +coups >= 1 && +coups <= 24
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 'min(420px, 92vw)' }}>
        <div className="modal-title">Combien de sonneries avant de passer à la suite ?</div>
        <div className="form-group">
          <input className="ifield" type="number" min={1} max={24} autoFocus value={coups} onChange={e => setCoups(e.target.value)} style={{ width: 120 }} />
          <span style={{ marginLeft: 10, color: 'var(--c-muted)', fontSize: 14 }}>sonneries · {ok ? +coups * 5 : '—'} secondes (5 s par sonnerie)</span>
        </div>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onCancel}>Annuler</button>
          <button className="btn-primary" disabled={!ok} onClick={() => onOk(+coups)}>OK</button>
        </div>
      </div>
    </div>
  )
}

// Fenêtre « Ce qui l'utilise » (relations dans les deux sens) — fermée par le bouton seulement
function RelationsDialog({ companyId, target, onClose }) {
  const [rel, setRel] = useState(null)
  useEffect(() => {
    api.get(`/v1/telephony/company/${companyId}/usages/${target.kind}/${target.id}`).then(r => setRel(r.data)).catch(() => setRel({ used_by: [], uses: [] }))
  }, [companyId, target.kind, target.id])
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 'min(560px, 92vw)' }}>
        <div className="modal-title">{target.label}</div>
        {!rel && <div style={{ color: 'var(--c-muted)' }}>Chargement…</div>}
        {rel && <>
          <div style={{ fontSize: 14, fontWeight: 800, color: 'var(--c-text)' }}>Utilisé par</div>
          {rel.used_by.length === 0 && <div style={{ fontSize: 14, color: 'var(--c-muted)', marginTop: 4 }}>Rien d'autre</div>}
          {rel.used_by.map((u, k) => <div key={k} style={{ fontSize: 14, color: 'var(--c-text-2)', marginTop: 4 }}>{u.owner_label} <span style={{ color: 'var(--c-muted)' }}>· {u.role}</span></div>)}
          {rel.uses.length > 0 && <div style={{ fontSize: 14, fontWeight: 800, color: 'var(--c-text)', marginTop: 14 }}>Utilise</div>}
          {rel.uses.map((u, k) => (
            <div key={k} style={{ fontSize: 14, color: u.missing ? 'var(--c-on-red)' : 'var(--c-text-2)', marginTop: 4 }}>
              <span style={{ color: 'var(--c-muted)' }}>{u.role} :</span>{' '}
              {u.targets.length ? u.targets.map(t => t.label).join(', ') : (u.terminal || (u.missing ? `introuvable (« ${u.target_value} »)` : u.target_value))}
            </div>
          ))}
        </>}
        <div className="modal-actions"><button className="btn-primary" onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  )
}

// Fenêtre « Inspecter le poste » : ce que fait un appel qui arrive à ce poste (sa vraie configuration) — bouton seulement
function InspectDialog({ companyId, ext, onClose }) {
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState(null)
  useEffect(() => {
    api.get(`/v1/telephony/company/${companyId}/builder/extension/${ext.id}`).then(r => setInfo(r.data))
      .catch(e => setErr(e.response?.data?.detail || 'Poste indisponible'))
  }, [companyId, ext.id])
  const row = (k, v, strong) => (
    <div style={{ display: 'flex', gap: 12, padding: '7px 0', borderBottom: '1px solid var(--c-border)', fontSize: 14 }}>
      <span style={{ width: 200, flexShrink: 0, color: 'var(--c-muted)' }}>{k}</span>
      <span style={{ color: 'var(--c-text)', fontWeight: strong ? 800 : 600 }}>{v}</span>
    </div>
  )
  const fw = (x, own) => `${x.to}${x.configured ? '' : (own ? ` (${own})` : '')}`
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 'min(600px, 92vw)' }}>
        <div className="modal-title">{ext.label}</div>
        {err && <div style={{ color: 'var(--c-on-red)' }}>{err}</div>}
        {!info && !err && <div style={{ color: 'var(--c-muted)' }}>Chargement…</div>}
        {info && <>
          {row('Connecté en ce moment', info.registered == null ? 'Inconnu' : (info.registered ? 'Oui' : 'Non'), true)}
          {row('Poste actif', info.active ? 'Oui' : 'Non (désactivé)')}
          {row('Renvoi inconditionnel', info.immediate || 'Aucun', !!info.immediate)}
          {row('Ne pas déranger', info.dnd ? 'Activé' : 'Non', info.dnd)}
          {row('Sonne pendant', `${info.ring_coups} sonneries (${info.ring_seconds} s)`)}
          {row(`Après ${info.ring_coups} sonneries`, fw(info.no_answer, 'boîte vocale par défaut'))}
          {row('Occupé', fw(info.busy, `comme après ${info.ring_coups} sonneries`))}
          {row('Hors ligne', fw(info.offline, `comme après ${info.ring_coups} sonneries`))}
          {row('Boîte vocale', info.voicemail.enabled ? `Active${info.voicemail.email ? ` · ${info.voicemail.email}` : ''}` : 'Désactivée')}
          {row('Horaire du poste', info.schedule || 'Aucun')}
          {info.max_calls ? row('Appels simultanés max.', info.max_calls) : null}
          <div style={{ fontSize: 12, color: 'var(--c-faint)', marginTop: 10 }}>Ces réglages valent pour tous les appels qui arrivent à ce poste. Ils se modifient dans la fiche du poste.</div>
        </>}
        <div className="modal-actions"><button className="btn-primary" onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  )
}

export default function CallFlowMap({ companyId }) {
  const [data, setData] = useState(null)       // { roots, issues }
  const [didId, setDidId] = useState(null)
  const [map, setMap] = useState(null)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)
  const [view, setView] = useState({ x: 0, y: 0, z: 1 })   // déplacement + zoom de la carte
  const [hideEmpty, setHideEmpty] = useState(() => { try { return localStorage.getItem(LS_HIDE) === '1' } catch { return false } })
  const [perIvr, setPerIvr] = useState(() => { try { return JSON.parse(localStorage.getItem(LS_HIDE_IVR) || '{}') } catch { return {} } })
  const [fontsReady, setFontsReady] = useState(!document.fonts || document.fonts.status === 'loaded')
  const [builder, setBuilder] = useState(null)
  const [library, setLibrary] = useState([])
  const [catalog, setCatalog] = useState([])
  const [busy, setBusy] = useState(false)
  const [draftErrors, setDraftErrors] = useState([])
  const [menu, setMenu] = useState(null)        // { x, y, title, issues, items }
  const [picker, setPicker] = useState(null)    // { link, title }
  const [relations, setRelations] = useState(null)
  const [inspect, setInspect] = useState(null)
  const [coupsFor, setCoupsFor] = useState(null)   // { link, target, ring }
  const [tip, setTip] = useState(null)       // bulle d'explication : { x, y, lines }
  const tipTimer = useRef(null)
  const boxRef = useRef(null)
  const drag = useRef(null)
  const placedDid = useRef(null)
  const base = `/v1/telephony/company/${companyId}`
  const [searchParams, setSearchParams] = useSearchParams()
  const wantedDid = searchParams.get('did')   // numéro choisi, gardé dans l'adresse (« Ouvrir le plan », F5)
  const chooseDid = id => {
    setDidId(id)
    setSearchParams(prev => { const next = new URLSearchParams(prev); next.set('did', id); return next }, { replace: true })
  }

  useEffect(() => { document.fonts?.ready.then(() => setFontsReady(true)) }, [])

  const loadRoots = useCallback(() => api.get(`${base}/flows`).then(r => {
    setData(r.data)
    const rootFor = id => r.data.roots.find(x => x.id === id || (x.member_ids || []).includes(id))?.id
    setDidId(cur => (cur && rootFor(cur)) || (wantedDid && rootFor(wantedDid)) || ((r.data.roots.find(x => x.is_active) || r.data.roots[0])?.id || null))
  }).catch(e => setError(e.response?.data?.detail || 'Plan des appels indisponible')), [base])  // eslint-disable-line react-hooks/exhaustive-deps
  // le numéro de l'adresse change (« Ouvrir le plan » arrive juste après l'affichage) -> on le suit
  useEffect(() => {
    const root = wantedDid && data?.roots?.find(x => x.id === wantedDid || (x.member_ids || []).includes(wantedDid))
    if (root) setDidId(root.id)
  }, [wantedDid, data])
  const loadBuilder = useCallback(() => api.get(`${base}/builder`).then(r => setBuilder(r.data)).catch(() => {}), [base])
  const loadMap = useCallback(() => {
    if (!didId) { setMap(null); return Promise.resolve() }
    return api.get(`${base}/builder/map/did/${didId}`).then(r => setMap(r.data))
      .catch(e => setError(e.response?.data?.detail || 'Plan des appels indisponible'))
  }, [base, didId])

  useEffect(() => {
    setError(null)
    loadRoots(); loadBuilder()
    api.get(`${base}/builder/library`).then(r => setLibrary(r.data)).catch(() => {})
    api.get('/v1/telephony/flows/catalog').then(r => setCatalog(r.data)).catch(() => {})
  }, [base, loadRoots, loadBuilder])
  useEffect(() => { setSelected(null); setMenu(null); loadMap() }, [loadMap])

  // En direct : quelqu'un prend la main, change le brouillon ou applique -> l'écran suit sans rafraîchir (TASK-058)
  useLiveRefresh(['telephony_drafts', 'telephony_locks'], () => { loadBuilder(); loadMap(); loadRoots() })

  const placed = useMemo(() => (map && fontsReady ? layout(prune(map.root, hideEmpty, perIvr)) : null), [map, fontsReady, hideEmpty, perIvr])

  // Ajuster : toute la carte dans le cadre, centrée
  const fit = useCallback(() => {
    const box = boxRef.current
    if (!placed || !box) return
    const z = Math.min(1, Math.max(ZOOM_MIN, Math.min((box.clientWidth - 20) / placed.width, (box.clientHeight - 20) / placed.height)))
    setView({ z, x: (box.clientWidth - placed.width * z) / 2, y: Math.max(0, (box.clientHeight - placed.height * z) / 2) })
  }, [placed])
  // Disposition gardée pour chaque plan (déplacement + zoom), même après un F5 (Philippe, 2026-12-09 : « quand je
  // reviens dessus elle revient à l'état par défaut, c'est très nuisible pour le suivi »). Préférence de cet écran
  // seulement (navigateur) ; sans disposition gardée : 100 %, collée à gauche, centrée en hauteur.
  const viewKey = id => `callflow.view.${companyId}.${id}`
  useEffect(() => {
    const box = boxRef.current
    if (!placed || !box || placedDid.current === didId) return
    placedDid.current = didId
    let saved = null
    try { saved = JSON.parse(localStorage.getItem(viewKey(didId)) || 'null') } catch { saved = null }
    if (saved && Number.isFinite(saved.z) && Number.isFinite(saved.x) && Number.isFinite(saved.y)) setView(saved)
    else setView({ z: 1, x: 0, y: Math.max(0, (box.clientHeight - placed.height) / 2) })
  }, [placed, didId])   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!didId || placedDid.current !== didId) return
    const t = setTimeout(() => { try { localStorage.setItem(viewKey(didId), JSON.stringify(view)) } catch { /* préférence locale */ } }, 300)
    return () => clearTimeout(t)
  }, [view, didId])   // eslint-disable-line react-hooks/exhaustive-deps

  // Zoom autour d'un point du cadre (la roulette : là où est la souris ; les boutons : le centre)
  const zoomAt = useCallback((factor, px, py) => {
    setView(v => {
      const z = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, v.z * factor))
      const k = z / v.z
      return { z, x: px - (px - v.x) * k, y: py - (py - v.y) * k }
    })
  }, [])
  useEffect(() => {
    const box = boxRef.current
    if (!box) return
    const onWheel = e => {
      e.preventDefault()   // la roulette zoome la carte au lieu de faire défiler la page
      const r = box.getBoundingClientRect()
      zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top)
      setMenu(null)
      clearTimeout(tipTimer.current); setTip(null)
    }
    box.addEventListener('wheel', onWheel, { passive: false })
    return () => box.removeEventListener('wheel', onWheel)
  }, [zoomAt, placed])
  const zoomCenter = factor => { const b = boxRef.current; if (b) zoomAt(factor, b.clientWidth / 2, b.clientHeight / 2) }

  // Glisser le fond = déplacer la carte
  function onDown(e) {
    if (e.button !== 0 || e.target.closest('[data-node]') || e.target.closest('[data-menu]')) return
    drag.current = { sx: e.clientX, sy: e.clientY, x: view.x, y: view.y, moved: false }
    stopTip()
    setMenu(null)
  }
  function onMove(e) {
    const d = drag.current
    if (!d) return
    const dx = e.clientX - d.sx, dy = e.clientY - d.sy
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true
    setView(v => ({ ...v, x: d.x + dx, y: d.y + dy }))
  }
  function onUp() {
    const d = drag.current
    drag.current = null
    if (d && !d.moved) setSelected(null)
  }

  async function act(fn) {
    setBusy(true)
    try { return await fn() } catch (e) { showAlert(e.response?.data?.detail || 'Action impossible') } finally { setBusy(false) }
  }
  const take = () => act(async () => { setBuilder((await api.post(`${base}/builder/take`)).data) })
  const release = () => act(async () => { setBuilder((await api.post(`${base}/builder/release`)).data); setDraftErrors([]) })
  // un changement demandé en lecture seule prend d'abord le contrôle (comme cliquer « Modifier »)
  async function ensureEditing() {
    if (builder?.editing) return true
    const r = await api.post(`${base}/builder/take`)
    setBuilder(r.data)
    return r.data.editing
  }
  const addEdit = edit => act(async () => {
    if (!await ensureEditing()) return
    const r = (await api.put(`${base}/builder/draft`, edit)).data
    setBuilder(r); setDraftErrors(r.check?.new_errors || []); await loadMap()
  })
  const undo = link => act(async () => {
    if (!await ensureEditing()) return
    setBuilder((await api.post(`${base}/builder/draft/undo`, link)).data); setDraftErrors([]); await loadMap()
  })
  // Créer un réceptionniste depuis la fenêtre de choix (créé tout de suite dans SIPV, branché ensuite au brouillon)
  async function createIvr(name) {
    try {
      if (!await ensureEditing()) return null
      const r = await api.post(`${base}/builder/ivr`, { name })
      const lib = await api.get(`${base}/builder/library`)
      setLibrary(lib.data)
      return r.data
    } catch (e) { showAlert(e.response?.data?.detail || 'Création impossible'); return null }
  }
  const discard = () => act(async () => {
    if (!await askConfirm('Abandonner tous les changements du brouillon ? La configuration réelle n\'a pas bougé.')) return
    setBuilder((await api.delete(`${base}/builder/draft`)).data); setDraftErrors([]); await loadMap()
  })
  const apply = () => act(async () => {
    const n = builder?.draft?.count || 0
    if (!await askConfirm(`Appliquer ${n} changement${n > 1 ? 's' : ''} ? Les appels suivront la nouvelle configuration tout de suite.`)) return
    const r = (await api.post(`${base}/builder/apply`)).data
    setBuilder(r); setDraftErrors([]); await Promise.all([loadMap(), loadRoots()])
  })

  // Les choix possibles sur un bloc (clic, clic droit ou « + »)
  function menuFor(n) {
    const src = n.src || n
    const link = src.link
    const items = []
    const where = n.kind === 'edge' ? n.label : (src.edge ? shortEdge(src.edge) || src.label : src.label)
    if (isEditable(link)) {
      const empty = src.kind === 'empty_key' || src.state === 'empty'
      const step = isStep(link.slot)
      items.push({ label: empty ? 'Ajouter une destination…' : 'Changer la destination…', run: () => setPicker({ link, title: `${where} — choisir la destination`, ring: src.ring_seconds }) })
      if (step && link.slot.endsWith('>no_answer')) {
        items.push({ label: 'Nombre de sonneries…', run: () => setCoupsFor({ link, target: src.target, ring: src.ring_seconds }) })
      }
      if (step && !src.inherited) items.push({ label: 'Retirer l\'étape (le réglage du poste reprend)', danger: true, run: () => addEdit({ op: 'remove', ...link }) })
      if (!step && !empty) items.push({ label: 'Retirer de la carte', danger: true, run: () => addEdit({ op: 'remove', ...link }) })
      if (src.changed) items.push({ label: 'Annuler ce changement', run: () => undo(link) })
    }
    const ivrId = src.kind === 'greeting' ? src.link?.owner_id : (src.kind === 'ivr' ? src.id : null)
    if (ivrId && src.state !== 'loop') {
      const hidden = emptyHidden(ivrId, hideEmpty, perIvr)
      items.push({ label: hidden ? 'Afficher les touches vides' : 'Masquer les touches vides', run: () => setIvrHidden(ivrId, !hidden) })
    }
    if (src.kind === 'extension' && src.id && src.state !== 'loop') items.push({ label: 'Inspecter le poste', run: () => setInspect({ id: src.id, label: src.label }) })
    const relKind = src.kind === 'greeting' ? 'prompt' : src.kind
    if (src.id && RELATION_KINDS.includes(relKind) && src.state !== 'loop') {
      items.push({ label: 'Voir ce qui l\'utilise', run: () => setRelations({ kind: relKind, id: src.id, label: src.label }) })
    }
    return { title: n.kind === 'edge' ? `${n.label} → ${src.label}` : (src.kind_label ? `${src.kind_label} · ${src.label}` : src.label), issues: src.issues || [], items }
  }
  function openMenu(n, clientX, clientY) {
    const r = boxRef.current.getBoundingClientRect()
    setSelected(n.key)
    setMenu({ ...menuFor(n), x: Math.min(clientX - r.left, r.width - 260), y: Math.min(clientY - r.top, r.height - 80) })
  }
  const canAdd = n => {
    const src = n.src || n
    return (isEditable(src.link) && (src.kind === 'empty_key' || src.state === 'empty')) || (src.kind === 'greeting' && emptyHidden(src.link?.owner_id, hideEmpty, perIvr))
  }
  // la case générale masque / affiche tout d'un coup (elle efface les choix faits réceptionniste par réceptionniste)
  function toggleHide(v) {
    setHideEmpty(v)
    setPerIvr({})
    try { localStorage.setItem(LS_HIDE, v ? '1' : '0'); localStorage.setItem(LS_HIDE_IVR, '{}') } catch { /* préférence locale seulement */ }
  }
  function setIvrHidden(ivrId, v) {
    setPerIvr(cur => {
      const next = { ...cur, [ivrId]: v }
      try { localStorage.setItem(LS_HIDE_IVR, JSON.stringify(next)) } catch { /* préférence locale seulement */ }
      return next
    })
  }

  // Bulle d'explication : la souris reste 1 seconde sur un bloc (Philippe, 2026-12-07 : « on met 1 sec »)
  function tipLines(n) {
    const src = n.src || n
    const lines = []
    if (n.kind === 'edge') lines.push(src.edge_explain || `Branche « ${n.label} » vers ${src.label}.`)
    else if (src.explain) lines.push(src.explain)
    if (src.inherited) lines.push(src.link ? 'Réglage du poste : la construction n\'a rien prévu ici. Cliquez pour prévoir une autre destination pour ce chemin (le poste ne change pas).' : 'Réglage du poste (modifiable dans « Inspecter le poste »).')
    if (n.edgeSkipped) lines.push('Sauté : le poste précédent est en renvoi inconditionnel vers celui-ci, il ne sonne qu\'une fois.')
    if (n.kind === 'edge' ? n.changed : src.changed) lines.push('Changé dans le brouillon : rien ne change pour les appels avant « Appliquer ».')
    for (const i of (n.kind === 'edge' ? [] : src.issues || [])) lines.push(`${i.level === 'error' ? '⚠ ' : ''}${i.message}`)
    return lines
  }
  function startTip(n, e) {
    clearTimeout(tipTimer.current)
    const r = boxRef.current.getBoundingClientRect()
    const x = e.clientX - r.left, y = e.clientY - r.top
    tipTimer.current = setTimeout(() => {
      const lines = tipLines(n)
      if (lines.length) setTip({ x: Math.min(x + 14, r.width - 380), y: Math.min(y + 18, r.height - 120), lines })
    }, 1000)
  }
  function stopTip() { clearTimeout(tipTimer.current); setTip(null) }

  if (error) return <div style={{ padding: 16, color: 'var(--c-on-red)', background: 'var(--c-tint-red)', borderRadius: 10 }}>{error}</div>
  if (!data) return <div style={{ padding: 16, color: 'var(--c-muted)' }}>Chargement du plan des appels…</div>

  const tenantIssues = (data.issues || []).slice().sort((a, b) => (a.level === b.level ? 0 : a.level === 'error' ? -1 : 1))

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {builder && <BuilderBar state={builder} busy={busy} onTake={take} onApply={apply} onDiscard={discard} onRelease={release} />}
      {draftErrors.length > 0 && (
        <div style={{ padding: '10px 14px', borderRadius: 12, background: 'var(--c-tint-red)', color: 'var(--c-on-red)', fontSize: 13 }}>
          <b>Le brouillon ne pourra pas être appliqué tel quel :</b> {draftErrors.map(e => `${e.owner_label} (${e.role}) : ${e.message}`).join(' ; ')}
        </div>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--c-muted)' }}>Numéro</div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', flex: 1 }}>
          {data.roots.length === 0 && <span style={{ fontSize: 14, color: 'var(--c-muted)' }}>Aucun numéro de téléphone dans cette compagnie.</span>}
          {data.roots.map(r => (
            <button key={r.id} onClick={() => chooseDid(r.id)} title={r.label || ''}
              style={{
                padding: '6px 12px', borderRadius: 999, fontSize: 13, fontWeight: 700, cursor: 'pointer',
                border: `1.5px solid ${r.id === didId ? 'var(--brand)' : 'var(--c-border-strong)'}`,
                background: r.id === didId ? 'var(--brand)' : 'var(--c-surface)',
                color: r.id === didId ? '#fff' : (r.is_active ? 'var(--c-text)' : 'var(--c-faint)'),
              }}>
              {r.group_id ? `${r.display} · ${r.member_ids.length} numéros` : r.display}{!r.is_active && ' · inactif'}
            </button>
          ))}
        </div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, fontWeight: 600, color: 'var(--c-text-2)', cursor: 'pointer' }}>
          <input type="checkbox" checked={hideEmpty} onChange={e => toggleHide(e.target.checked)} /> Masquer les touches vides
        </label>
        {placed && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button className="btn-secondary" style={{ padding: '4px 10px' }} onClick={() => zoomCenter(1 / 1.2)}>−</button>
            <span style={{ fontSize: 13, color: 'var(--c-muted)', width: 44, textAlign: 'center' }}>{Math.round(view.z * 100)} %</span>
            <button className="btn-secondary" style={{ padding: '4px 10px' }} onClick={() => zoomCenter(1.2)}>+</button>
            <button className="btn-secondary" style={{ padding: '4px 10px' }} onClick={fit}>Ajuster</button>
          </div>
        )}
      </div>

      <div ref={boxRef} onMouseDown={onDown} onMouseMove={onMove} onMouseUp={onUp} onMouseLeave={() => { drag.current = null }}
        style={{
          position: 'relative', height: '72vh', minHeight: 320, resize: 'vertical', overflow: 'hidden', borderRadius: 14,
          border: '1px solid var(--c-border)', cursor: drag.current ? 'grabbing' : 'grab',
          background: 'radial-gradient(circle, var(--c-border) 1px, transparent 1px) 0 0 / 22px 22px, var(--c-surface-2)',
        }}>
        {placed && (
          <div style={{ position: 'absolute', left: 0, top: 0, width: placed.width, height: placed.height, transform: `translate(${view.x}px, ${view.y}px) scale(${view.z})`, transformOrigin: '0 0' }}>
            <svg width={placed.width} height={placed.height} style={{ position: 'absolute', left: 0, top: 0, pointerEvents: 'none' }}>
              <Connectors links={placed.links} />
            </svg>
            {placed.nodes.map(n => {
              const sel = selected === n.key
              const issues = n.kind === 'edge' ? [] : (n.issues || [])
              return (
                <div key={n.key} data-node="1" style={stateStyle(n, sel)}
                  onClick={e => { e.stopPropagation(); stopTip(); openMenu(n, e.clientX, e.clientY) }}
                  onContextMenu={e => { e.preventDefault(); e.stopPropagation(); openMenu(n, e.clientX, e.clientY) }}
                  onMouseEnter={e => { if (!sel) e.currentTarget.style.boxShadow = 'var(--c-shadow-pop)'; startTip(n, e) }}
                  onMouseLeave={e => { if (!sel) e.currentTarget.style.boxShadow = 'none'; stopTip() }}>
                  <div style={{ font: n.kind === 'did' ? FONT_ROOT : (n.compact ? FONT_SMALL : FONT), whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{n.label}</div>
                  {n.info && n.kind !== 'edge' && !n.compact && (
                    <div style={{ font: FONT_INFO, color: sel ? '#fff' : 'var(--c-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', marginTop: 2 }}>{n.info}</div>
                  )}
                  <IssueBadge issues={issues} />
                  {n.changed && (
                    <span style={{ position: 'absolute', bottom: -10, left: 10, padding: '0 6px', borderRadius: 6, background: '#D97706', color: '#fff', fontSize: 10, fontWeight: 800, letterSpacing: '.03em', lineHeight: '16px' }}>MODIFIÉ</span>
                  )}
                  {sel && canAdd(n) && (
                    <button title="Ajouter" onClick={e => { e.stopPropagation(); openMenu(n, e.clientX, e.clientY) }}
                      style={{ position: 'absolute', right: -34, top: '50%', transform: 'translateY(-50%)', width: 24, height: 24, borderRadius: 12, border: 'none',
                        background: 'var(--brand)', color: '#fff', fontSize: 18, fontWeight: 800, lineHeight: '22px', cursor: 'pointer', boxShadow: '0 0 0 3px var(--brand-bg)' }}>+</button>
                  )}
                </div>
              )
            })}
          </div>
        )}
        {menu && <ActionMenu menu={menu} onClose={() => setMenu(null)} />}
        {tip && !menu && (
          <div style={{ position: 'absolute', left: tip.x, top: tip.y, zIndex: 15, maxWidth: 360, pointerEvents: 'none', padding: '10px 12px', borderRadius: 10,
            background: 'var(--c-surface)', border: '1px solid var(--c-border-strong)', boxShadow: 'var(--c-shadow-pop)', fontSize: 13, lineHeight: 1.45, color: 'var(--c-text-2)' }}>
            {tip.lines.map((l, k) => <div key={k} style={{ marginTop: k ? 6 : 0, color: l.startsWith('⚠') ? 'var(--c-on-red)' : undefined }}>{l}</div>)}
          </div>
        )}
        <div style={{ position: 'absolute', right: 12, bottom: 10, fontSize: 12, color: 'var(--c-faint)', pointerEvents: 'none' }}>
          Glisser le fond pour se déplacer · roulette pour zoomer · clic ou clic droit sur un bloc pour les choix
        </div>
      </div>

      {tenantIssues.length > 0 && (
        <div style={{ background: 'var(--c-surface)', border: '1px solid var(--c-border)', borderRadius: 12, padding: 16 }}>
          <div style={{ fontSize: 14, fontWeight: 800, color: 'var(--c-text)', marginBottom: 8 }}>
            À vérifier dans cette compagnie <span style={{ color: 'var(--c-muted)', fontWeight: 600 }}>· {tenantIssues.length}</span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {tenantIssues.map((i, k) => (
              <div key={k} style={{ display: 'flex', gap: 10, alignItems: 'baseline', fontSize: 13 }}>
                <span style={{ flexShrink: 0, width: 8, height: 8, borderRadius: 4, marginTop: 4, background: i.level === 'error' ? 'var(--c-on-red)' : '#D97706' }} />
                <span style={{ color: 'var(--c-text)', fontWeight: 700 }}>{i.owner_label}</span>
                {i.role && <span style={{ color: 'var(--c-muted)' }}>{i.role}</span>}
                <span style={{ color: 'var(--c-text-2)' }}>{i.message}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {picker && (
        <DestinationPicker picker={picker} library={library} catalog={catalog} onCreateIvr={createIvr}
          onCancel={() => setPicker(null)}
          onPick={i => { const p = picker; setPicker(null); addEdit({ op: 'set', ...p.link, target_type: i.ttype, target_value: i.tval, ...(isStep(p.link.slot) && p.link.slot.endsWith('>no_answer') && p.ring ? { ring_seconds: p.ring } : {}) }) }} />
      )}
      {relations && <RelationsDialog companyId={companyId} target={relations} onClose={() => setRelations(null)} />}
      {inspect && <InspectDialog companyId={companyId} ext={inspect} onClose={() => setInspect(null)} />}
      {coupsFor && (
        <CoupsDialog initial={Math.max(1, Math.round((coupsFor.ring || 20) / 5))} onCancel={() => setCoupsFor(null)}
          onOk={c => { const f = coupsFor; setCoupsFor(null); addEdit({ op: 'set', ...f.link, target_type: f.target?.type || 'hangup', target_value: f.target?.value || '', ring_seconds: c * 5 }) }} />
      )}
    </div>
  )
}
