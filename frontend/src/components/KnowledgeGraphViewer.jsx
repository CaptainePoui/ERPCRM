import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import ForceGraph3D from 'react-force-graph-3d'
import api from '../services/api'
import Autocomplete from './Autocomplete'

// TASK-039.1 : la vue 3D montre le deuxième cerveau (carte SQLite, TASK-062) au lieu de Graphiti.
// Les données internes restent celles des machines ; les libellés et couleurs ci-dessous sont la couche humaine.
const FAMILLES = [
  { key: 'projets', label: 'Projets et serveurs', types: ['project', 'server', 'project_note'], color: '#F8FAFC' },
  // TASK-062.1 : la structure rédigée (domaines -> concepts) à laquelle tout le reste se rattache
  { key: 'domaines', label: 'Domaines et concepts', types: ['domain', 'concept'], color: '#FACC15' },
  { key: 'services', label: 'Services', types: ['service'], color: '#F472B6' },
  { key: 'modules', label: 'Modules', types: ['module', 'dir'], color: '#38BDF8' },
  { key: 'scripts', label: 'Scripts', types: ['script'], color: '#94A3B8' },
  { key: 'ecrans', label: 'Écrans', types: ['screen', 'component'], color: '#A78BFA' },
  { key: 'donnees', label: 'Tables', types: ['table'], color: '#2DD4BF' },
  { key: 'reglages', label: 'Réglages', types: ['setting'], color: '#FDE68A' },
  { key: 'regles', label: 'Règles', types: ['rule', 'action', 'path'], color: '#FB923C' },
  { key: 'guides', label: 'Guides et décisions', types: ['guide', 'decision', 'component_note', 'interconnexion'], color: '#4ADE80' },
  { key: 'detail', label: 'Fonctions et routes', types: ['function', 'route'], color: '#64748B' },
]
const FAMILLE_DE = Object.fromEntries(FAMILLES.flatMap(f => f.types.map(t => [t, f])))
const STATUTS = [
  { key: 'calculé', label: 'Calculé', color: '#94A3B8' },
  { key: 'vérifié', label: 'Vérifié', color: '#22C55E' },
  { key: 'à_valider', label: 'À valider', color: '#F59E0B' },
  { key: 'validé', label: 'Validé', color: '#3B82F6' },
  { key: 'à_revoir', label: 'À revoir', color: '#F97316' },
  { key: 'anomalie', label: 'Anomalie', color: '#EF4444' },
]
const STATUT_DE = Object.fromEntries(STATUTS.map(s => [s.key, s]))
const TAILLE = { project: 14, domain: 11, concept: 7, server: 9, service: 6, dir: 5, project_note: 6, rule: 3, guide: 3, decision: 4, interconnexion: 5 }
const TYPE_LABEL = {
  project: 'Projet', server: 'Serveur', service: 'Service', dir: 'Dossier', module: 'Module', script: 'Script', screen: 'Écran',
  component: 'Composant d’écran', table: 'Table', setting: 'Réglage', rule: 'Règle', guide: 'Guide', decision: 'Décision',
  project_note: 'Fiche projet', component_note: 'Fiche composant', interconnexion: 'Interconnexion', action: 'Action',
  path: 'Chemin', function: 'Fonction', route: 'Route API', domain: 'Domaine', concept: 'Concept',
}
const LIEN_LABEL = {
  IMPORTS: 'importe', CALLS: 'appelle', WRITES: 'écrit', READS: 'lit', USES_MODEL: 'utilise le modèle', PART_OF: 'fait partie de',
  APPELLE_API: 'appelle l’API', APPLIES_TO: 's’applique à', FK: 'clé étrangère vers', USES_SETTING: 'utilise le réglage',
  RUNS_ON: 'tourne sur', SERVES: 'sert', CONFIGURES: 'configure', CONNECTS_TO: 'se connecte à', WRITES_ANY: 'écrit (dynamique)',
  HANDLED_BY: 'traitée par', COLUMN_OF: 'colonne de', MAPS_TABLE: 'table',
}
const pct = (c) => (c && c.source ? Math.round((100 * c.confirmes) / c.source) : 0)

export default function KnowledgeGraphViewer() {
  const [niveau, setNiveau] = useState('architecture')
  // TASK-062.1 : « nouvelle » = la refonte (domaines, concepts), à côté de l'actuelle jusqu'à l'accord de Philippe
  const [colorMode, setColorMode] = useState('type')
  const [hidden, setHidden] = useState(() => new Set(['scripts']))
  const [importsOnly, setImportsOnly] = useState(false)
  const [raw, setRaw] = useState({ nodes: [], links: [] })
  const [etat, setEtat] = useState(null)
  const [selected, setSelected] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [live, setLive] = useState(false)
  const [lastUpdate, setLastUpdate] = useState(null)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [dims, setDims] = useState({ width: 0, height: 640 })
  const [searchValue, setSearchValue] = useState(null)
  const containerRef = useRef(null)
  const fgRef = useRef(null)
  const stampRef = useRef(null)

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true)
    setError('')
    try {
      const e = await api.get('/v1/cerveau/etat')
      setEtat(e.data)
      // la carte n'est relue que si une nouvelle construction a été publiée (même date = rien de nouveau)
      if (!silent || stampRef.current !== e.data.date + niveau) {
        const r = await api.get('/v1/cerveau/graph', { params: { niveau } })
        setRaw(r.data)
        stampRef.current = e.data.date + niveau
      }
      setLastUpdate(new Date())
    } catch (err) {
      if (!silent) setError(err.response?.data?.detail || 'Lecture du deuxième cerveau impossible')
    } finally {
      if (!silent) setLoading(false)
    }
  }, [niveau])

  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (!live) return
    const id = setInterval(() => load(true), 5000)
    return () => clearInterval(id)
  }, [live, load])

  useEffect(() => {
    function onFs() { setIsFullscreen(document.fullscreenElement === containerRef.current) }
    document.addEventListener('fullscreenchange', onFs)
    return () => document.removeEventListener('fullscreenchange', onFs)
  }, [])
  useEffect(() => {
    function updateDims() {
      if (isFullscreen) setDims({ width: window.innerWidth, height: window.innerHeight })
      else if (containerRef.current) setDims({ width: containerRef.current.clientWidth, height: 640 })
    }
    updateDims()
    window.addEventListener('resize', updateDims)
    return () => window.removeEventListener('resize', updateDims)
  }, [isFullscreen])

  const data = useMemo(() => {
    const shownTypes = new Set(FAMILLES.filter(f => !hidden.has(f.key)).flatMap(f => f.types))
    const nodes = raw.nodes.filter(n => shownTypes.has(n.type)).map(n => ({ ...n }))
    const ids = new Set(nodes.map(n => n.id))
    const links = raw.links
      .filter(l => ids.has(l.source?.id ?? l.source) && ids.has(l.target?.id ?? l.target))
      .filter(l => importsOnly || !(Object.keys(l.types || {}).length === 1 && l.type === 'IMPORTS'))
      .map(l => ({ ...l, source: l.source?.id ?? l.source, target: l.target?.id ?? l.target }))
    return { nodes, links }
  }, [raw, hidden, importsOnly])

  const colorOf = useCallback(n => {
    if (colorMode === 'statut') return (STATUT_DE[n.statut] || STATUT_DE['calculé']).color
    return (FAMILLE_DE[n.type] || { color: '#CBD5E1' }).color
  }, [colorMode])

  function focusNode(item) {
    setSearchValue(item)
    if (!item) return
    const node = data.nodes.find(n => n.id === item.id)
    if (!node || !fgRef.current) return
    const dist = Math.hypot(node.x || 0, node.y || 0, node.z || 0)
    const r = dist > 0 ? 1 + 120 / dist : 1
    fgRef.current.cameraPosition({ x: (node.x || 0) * r, y: (node.y || 0) * r, z: (node.z || 1) * r }, node, 1500)
    setSelected(node)
  }
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen()
    else containerRef.current?.requestFullscreen()
  }
  function toggleFamille(k) {
    setHidden(prev => { const s = new Set(prev); s.has(k) ? s.delete(k) : s.add(k); return s })
  }

  const searchItems = useMemo(() => [...data.nodes]
    .sort((a, b) => (TAILLE[b.type] || 1) - (TAILLE[a.type] || 1) || a.label.length - b.label.length)
    .map(n => ({ id: n.id, label: `${n.label} — ${TYPE_LABEL[n.type] || n.type}` })), [data.nodes])

  const cov = etat?.couverture || {}
  const anomalies = etat ? Object.values(etat.anomalies || {}).reduce((a, b) => a + b, 0) : 0
  const familleCounts = useMemo(() => {
    const c = {}
    for (const n of raw.nodes) { const f = FAMILLE_DE[n.type]; if (f) c[f.key] = (c[f.key] || 0) + 1 }
    return c
  }, [raw.nodes])

  return (
    <div>
      <p style={{ color: 'var(--c-muted)', fontSize: 13, marginBottom: 12 }}>
        Deuxième cerveau : la carte de tes projets (composants, dépendances, interconnexions) avec tes règles et tes guides.
        Clic-glisser pour tourner, molette pour zoomer, clic sur un élément pour voir sa fiche.
      </p>

      {etat && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 18px', fontSize: 12, color: 'var(--c-text-2)', marginBottom: 12, padding: '8px 12px', border: '1px solid var(--c-border)', borderRadius: 8 }}>
          <span><b>Construction</b> {new Date(etat.date).toLocaleString('fr-CA')} ({etat.duree_s} s)</span>
          <span>{etat.noeuds.toLocaleString('fr-CA')} connaissances · {etat.relations.toLocaleString('fr-CA')} relations · {etat.connaissances_redigees} fiches rédigées</span>
          <span>
            {STATUTS.filter(s => etat.noeuds_par_statut?.[s.key]).map(s => (
              <span key={s.key} style={{ marginRight: 10 }}><span style={{ color: s.color }}>●</span> {s.label} {etat.noeuds_par_statut[s.key].toLocaleString('fr-CA')}</span>
            ))}
          </span>
          <span>Couverture : routes {pct(cov.routes)} % · tables {pct(cov.tables)} % · colonnes {pct(cov.colonnes)} % · appels d’écrans {pct(cov.appels_frontend)} % · fonctions {pct(cov.fonctions)} %</span>
          <span style={{ color: anomalies ? '#F97316' : 'var(--c-faint)' }}>Anomalies : {anomalies}</span>
          <span>Volume : {Math.round((etat.volume?.octets_sqlite || 0) / 1024).toLocaleString('fr-CA')} Ko ({etat.volume?.rapport_pct} % du code)</span>
          {etat.structure && (
            <span style={{ color: etat.structure.hors_projet ? '#EF4444' : '#22C55E' }}>
              Hors projet : {etat.structure.hors_projet} · sans propriétaire : {etat.structure.sans_proprietaire}
            </span>
          )}
        </div>
      )}

      <div style={{ display: 'flex', gap: 12, alignItems: 'flex-end', marginBottom: 10, flexWrap: 'wrap' }}>
        <div style={{ width: 260 }}>
          <Autocomplete label="Trouver un élément" items={searchItems} value={searchValue} onSelect={focusNode} placeholder="ex: sipv_client, Banque…" />
        </div>
        <div className="form-group" style={{ margin: 0 }}>
          <label>Niveau</label>
          <select value={niveau} onChange={e => setNiveau(e.target.value)} style={{ minWidth: 200 }}>
            <option value="architecture">Architecture</option>
            <option value="detail">Détail (fonctions, routes)</option>
          </select>
        </div>
        <div className="form-group" style={{ margin: 0 }}>
          <label>Couleur</label>
          <select value={colorMode} onChange={e => setColorMode(e.target.value)} style={{ minWidth: 130 }}>
            <option value="type">Par type</option>
            <option value="statut">Par statut</option>
          </select>
        </div>
        <button className="btn-secondary" onClick={() => load()}>Rafraîchir</button>
        <button className={live ? 'btn-primary' : 'btn-secondary'} onClick={() => setLive(v => !v)}>{live ? '● Live (5 s)' : 'Activer le live'}</button>
        <button className="btn-secondary" onClick={toggleFullscreen}>{isFullscreen ? 'Quitter le plein écran' : 'Plein écran'}</button>
        {!loading && !error && (
          <span style={{ fontSize: 12, color: 'var(--c-faint)', paddingBottom: 8 }}>
            {data.nodes.length} affichés · {data.links.length} liens{live && lastUpdate && ` · relu ${lastUpdate.toLocaleTimeString('fr-CA')}`}
          </span>
        )}
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 10 }}>
        {FAMILLES.filter(f => niveau === 'detail' || f.key !== 'detail').map(f => (
          <button key={f.key} onClick={() => toggleFamille(f.key)} className={`filter-tab${hidden.has(f.key) ? '' : ' active'}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <span style={{ width: 9, height: 9, borderRadius: '50%', background: colorMode === 'type' ? f.color : 'var(--c-faint)', display: 'inline-block' }} />
            {f.label} {familleCounts[f.key] ? `(${familleCounts[f.key]})` : ''}
          </button>
        ))}
        <button onClick={() => setImportsOnly(v => !v)} className={`filter-tab${importsOnly ? ' active' : ''}`}>Liens « importe » seuls</button>
      </div>
      {colorMode === 'statut' && (
        <div style={{ display: 'flex', gap: 14, fontSize: 12, marginBottom: 8, color: 'var(--c-text-2)', flexWrap: 'wrap' }}>
          {STATUTS.map(s => <span key={s.key}><span style={{ color: s.color }}>●</span> {s.label}</span>)}
        </div>
      )}

      {error && <div className="adm-error" style={{ marginBottom: 12 }}>{error}</div>}

      <div ref={containerRef} style={{ height: isFullscreen ? '100vh' : 640, border: '1px solid var(--c-border)', borderRadius: 8, overflow: 'hidden', position: 'relative', background: '#0B1120' }}>
        {loading && <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-faint)', fontSize: 13, zIndex: 1 }}>Chargement de la carte…</div>}
        {!loading && !error && data.nodes.length === 0 && <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-faint)', fontSize: 13, zIndex: 1 }}>Rien à afficher avec ces filtres.</div>}
        {!loading && data.nodes.length > 0 && (
          <ForceGraph3D
            ref={fgRef}
            graphData={data}
            width={dims.width}
            height={dims.height}
            backgroundColor="#0B1120"
            nodeId="id"
            nodeLabel={n => `${n.label} — ${TYPE_LABEL[n.type] || n.type} (${(STATUT_DE[n.statut] || {}).label || n.statut})`}
            nodeColor={colorOf}
            nodeVal={n => TAILLE[n.type] || 1.5}
            linkLabel={l => Object.entries(l.types || { [l.type]: l.poids }).map(([t, k]) => `${LIEN_LABEL[t] || t} ×${k}`).join(' · ')}
            linkColor={l => l.type === 'CONNECTS_TO' ? 'rgba(244,114,182,0.9)' : l.type === 'APPLIES_TO' ? 'rgba(251,146,60,0.5)' : 'rgba(148,163,184,0.25)'}
            linkWidth={l => l.type === 'CONNECTS_TO' ? 2 : 0}
            linkDirectionalParticles={l => (l.type === 'CONNECTS_TO' || l.type === 'APPELLE_API' ? 2 : 0)}
            linkDirectionalParticleWidth={1.4}
            onNodeClick={setSelected}
          />
        )}
        {isFullscreen && <button className="btn-secondary" onClick={toggleFullscreen} style={{ position: 'absolute', top: 12, right: 12, zIndex: 2 }}>✕ Quitter le plein écran</button>}

        {selected && (
          <div className="modal-overlay">
            <div className="modal-box" style={{ width: 520, maxHeight: '80vh', overflowY: 'auto' }} onClick={e => e.stopPropagation()}>
              <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6, textTransform: 'uppercase', display: 'flex', gap: 10 }}>
                <span style={{ color: (FAMILLE_DE[selected.type] || {}).color }}>{TYPE_LABEL[selected.type] || selected.type}</span>
                <span style={{ color: (STATUT_DE[selected.statut] || {}).color }}>{(STATUT_DE[selected.statut] || {}).label || selected.statut}</span>
              </div>
              <h3 className="modal-title">{selected.label}</h3>
              {selected.file && <div style={{ fontSize: 13, color: 'var(--c-text-2)', marginBottom: 8, wordBreak: 'break-all' }}>{selected.file}{selected.line ? `:${selected.line}` : ''}</div>}
              {selected.projet && <div style={{ fontSize: 12, color: 'var(--c-faint)', marginBottom: 8 }}>Projet : {selected.projet.toUpperCase()}</div>}
              {(() => {
                const idOf = ref => (ref && typeof ref === 'object' ? ref.id : ref)
                const rel = data.links.filter(l => idOf(l.source) === selected.id || idOf(l.target) === selected.id).map(l => {
                  const out = idOf(l.source) === selected.id
                  const other = data.nodes.find(n => n.id === (out ? idOf(l.target) : idOf(l.source)))
                  return { ...l, out, otherLabel: other ? `${other.label} (${TYPE_LABEL[other.type] || other.type})` : '?' }
                }).sort((a, b) => b.poids - a.poids)
                if (!rel.length) return null
                return (
                  <div style={{ marginTop: 12, borderTop: '1px solid var(--c-border)', paddingTop: 12 }}>
                    <div style={{ color: 'var(--c-faint)', fontSize: 11, textTransform: 'uppercase', marginBottom: 8 }}>Relations ({rel.length})</div>
                    {rel.slice(0, 80).map((l, i) => (
                      <div key={i} style={{ marginBottom: 6, fontSize: 12, color: 'var(--c-text-2)' }}>
                        {l.out ? '→' : '←'} {l.otherLabel}
                        <span style={{ color: 'var(--c-muted)' }}> — {Object.entries(l.types || { [l.type]: l.poids }).map(([t, k]) => `${LIEN_LABEL[t] || t} ×${k}`).join(', ')}</span>
                      </div>
                    ))}
                    {rel.length > 80 && <div style={{ fontSize: 12, color: 'var(--c-faint)' }}>… {rel.length - 80} autres</div>}
                  </div>
                )
              })()}
              <div className="modal-actions"><button className="btn-secondary" onClick={() => setSelected(null)}>Fermer</button></div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
