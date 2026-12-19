// Écrans du poste SIP de l'app (TASK-064 point 2) : appel entrant (qui appelle, ticket en cours, factures en souffrance),
// barre d'appel en bas (muet, attente, raccrocher), page « Téléphone » (réglage du poste, clavier) et chrono du ticket.
// Philippe 2026-12-10 : « quand j'appuie sur le numéro du ticket ça prend l'appel… le chrono de ce ticket-là… prendre des
// notes même sur la route… mettre l'appel en mute, la raccrocher et la mettre en attente… si je la mets en mute c'est
// parce que je suis en auto et que je vais devoir dicter… je ne veux pas que le client m'entende ».
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import mapi, { errMsg } from './mapi'
import * as phone from './phone'
import { AddNumberSheet, Overdue } from './pages/Calls'
import { BackTitle } from './common'
import { holdScreen } from './tracker'
import { listRecs, delRec, shareRec } from './recordings'

export function usePhone() {
  const [s, setS] = useState({ ...phone.state })
  useEffect(() => {
    const f = e => setS(e.detail)
    window.addEventListener('m-phone', f)
    return () => window.removeEventListener('m-phone', f)
  }, [])
  return s
}

function useTick(on) {
  const [, t] = useState(0)
  useEffect(() => { if (!on) return; const i = setInterval(() => t(x => x + 1), 1000); return () => clearInterval(i) }, [on])
}
const dur = ms => { const s = Math.max(0, Math.floor(ms / 1000)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` }
const fmt = n => { const d = String(n || '').replace(/\D/g, '').replace(/^1(?=\d{10}$)/, ''); return d.length === 10 ? `${d.slice(0, 3)} ${d.slice(3, 6)}-${d.slice(6)}` : (n || 'Numéro masqué') }
const who = c => c.card?.contact?.name || c.card?.company?.name || c.name || fmt(c.number)

// Monté une fois dans l'app : poste démarré, liens « tel: » envoyés au poste, écran d'appel entrant, barre d'appel
export function PhoneLayer() {
  const s = usePhone()
  const nav = useNavigate()
  useEffect(() => { phone.start() }, [])
  const inCall = !!s.call
  useEffect(() => { if (!inCall) return; holdScreen(true, 'appel'); return () => holdScreen(false, 'appel') }, [inCall])   // appel = écran allumé
  useEffect(() => {
    // Tous les « Appeler » de l'app : par le poste (numéro d'entreprise) s'il est connecté, sinon le téléphone comme avant
    const onClick = e => {
      const a = e.target.closest?.('a[href^="tel:"]')
      if (!a || !phone.isReady() || phone.state.call) return
      e.preventDefault()
      phone.call(a.getAttribute('href').slice(4), 'lien').catch(err => alert(err.message))
    }
    document.addEventListener('click', onClick, true)
    return () => document.removeEventListener('click', onClick, true)
  }, [])
  useTick(!!s.call && s.call.phase === 'active')
  const c = s.call
  if (!c) return s.lastFail && !location.pathname.startsWith('/m/telephone') ? (
    <div style={{ position: 'fixed', left: 8, right: 8, bottom: 'calc(env(safe-area-inset-bottom) + 8px)', zIndex: 70, background: '#B91C1C', color: '#fff',
      borderRadius: 10, padding: '10px 12px', display: 'flex', gap: 10, alignItems: 'center', boxShadow: '0 3px 12px rgba(0,0,0,.3)' }}>
      <span style={{ flex: 1 }}>📞 {s.lastFail}</span>
      <button className="m-btn small sec" style={{ width: 'auto' }} onClick={phone.clearFail}>OK</button>
    </div>) : null

  if (c.dir === 'in' && c.phase === 'ringing') {
    const tk = c.card?.ticket
    return (
      <div className="m-overlay" style={{ alignItems: 'stretch', zIndex: 80 }}>
        <div className="m-sheet" style={{ borderRadius: 0, maxHeight: '100%', display: 'flex', flexDirection: 'column', paddingTop: 'calc(env(safe-area-inset-top) + 24px)' }}>
          <div className="m-muted m-center">📞 Appel entrant</div>
          <h2 className="m-center" style={{ fontSize: 28, margin: '10px 0 4px' }}>{who(c)}</h2>
          {c.card?.contact && c.card?.company && <div className="m-center m-muted">{c.card.company.name}</div>}
          <div className="m-center m-muted" style={{ marginBottom: 14 }}>{fmt(c.number)}</div>
          {tk && <button className="m-btn" style={{ minHeight: 72, marginBottom: 10, flexDirection: 'column', gap: 2 }} onClick={() => { phone.answer(); nav(`/m/t/${tk.id}?appel=1`) }}>
            <span>🎫 {tk.number} — répondre et ouvrir le ticket</span><span style={{ fontWeight: 400, fontSize: 15 }}>{tk.title}</span></button>}
          {!tk && c.card?.company_open_tickets > 0 && <div className="m-muted m-center">{c.card.company_open_tickets} ticket(s) ouvert(s) pour l'entreprise</div>}
          <Overdue o={c.card?.overdue} />
          <div style={{ flex: 1 }} />
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <button className="m-btn red" style={{ minHeight: 70 }} onClick={phone.hangup}>Refuser</button>
            <button className="m-btn green" style={{ minHeight: 70 }} onClick={phone.answer}>Répondre</button>
          </div>
        </div>
      </div>
    )
  }

  return <CallScreen c={c} />
}

// Écran d'appel plein écran, comme l'app téléphone d'un cellulaire (Philippe 2026-12-13 : « je n'aime pas ton interface,
// l'appel devient en bas… j'aimerais avoir un téléphone normal… une fois que je suis dans une conversation, j'ai plus
// besoin des derniers appels »). « ⌄ » le réduit en petite barre (pour consulter un ticket pendant l'appel).
// Icônes (2026-12-13, Philippe : « tu as mis un clavier à la place d'un pavé numérique… le micro et le haut-parleur on
// dirait qu'ils sont à l'envers ») : pavé de 9 points, micro / micro barré
const PadIcon = () => (<svg width="30" height="30" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
  {[4, 12, 20].flatMap(y => [4, 12, 20].map(x => <circle key={`${x}${y}`} cx={x} cy={y} r="2.4" />))}</svg>)
const MicIcon = ({ off }) => (<svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
  <rect x="9" y="3" width="6" height="11" rx="3" fill="currentColor" stroke="none" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7" />
  {off && <path d="M4 3l16 18" strokeWidth="2.4" />}</svg>)
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#']
function RoundBtn({ icon, label, on, onClick, disabled, color }) {
  return (
    <button onClick={onClick} disabled={disabled} style={{ background: 'none', border: 0, color: '#fff', display: 'flex', flexDirection: 'column',
      alignItems: 'center', gap: 6, font: 'inherit', fontSize: 13, opacity: disabled ? .35 : 1, padding: 0 }}>
      <span style={{ width: 72, height: 72, borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 28,
        background: on ? (color || '#fff') : 'rgba(255,255,255,.14)', color: on && !color ? '#11284A' : '#fff' }}>{icon}</span>
      {label}
    </button>
  )
}
function CallScreen({ c }) {
  const [mini, setMini] = useState(() => /\/m\/t\//.test(location.pathname))     // réponse « ouvrir le ticket » : réduit
  const [pad, setPad] = useState(false)
  const [typed, setTyped] = useState('')
  const active = c.phase === 'active'
  const label = active ? (c.held ? 'En attente' : dur(Date.now() - c.startedAt)) : c.phase === 'ringing' ? 'Ça sonne…' : 'Appel…'
  if (mini) return (
    <button onClick={() => setMini(false)} style={{ position: 'fixed', left: 8, right: 8, bottom: 'calc(env(safe-area-inset-bottom) + 8px)', zIndex: 70,
      background: c.recAt ? '#B91C1C' : 'var(--m-green)', color: '#fff', border: 0, borderRadius: 12, padding: '12px 14px', font: 'inherit', fontWeight: 700,
      display: 'flex', gap: 10, alignItems: 'center', boxShadow: '0 3px 12px rgba(0,0,0,.3)' }}>
      <span style={{ flex: 1, minWidth: 0, textAlign: 'left', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>📞 {who(c)}{c.muted ? ' · 🔇' : ''}{c.recAt ? ' · ⏺' : ''}</span>
      <span>{label}</span><span style={{ opacity: .85 }}>⌃</span>
    </button>
  )
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'linear-gradient(#163563, #0B1A30)', color: '#fff', display: 'flex', flexDirection: 'column',
      padding: 'calc(env(safe-area-inset-top) + 10px) 20px calc(env(safe-area-inset-bottom) + 22px)' }}>
      <div style={{ display: 'flex', alignItems: 'center' }}>
        <button onClick={() => setMini(true)} aria-label="Réduire l'appel" style={{ background: 'rgba(255,255,255,.14)', border: 0, color: '#fff', borderRadius: 18,
          padding: '6px 14px', font: 'inherit', fontSize: 15 }}>⌄ Réduire</button>
      </div>
      <div style={{ textAlign: 'center', marginTop: 18 }}>
        <div style={{ fontSize: 30, fontWeight: 700, lineHeight: 1.15, overflowWrap: 'anywhere' }}>{who(c)}</div>
        {c.card?.contact && c.card?.company && <div style={{ opacity: .8, marginTop: 4 }}>{c.card.company.name}</div>}
        <div style={{ opacity: .8, marginTop: 2 }}>{fmt(c.number)}</div>
        <div style={{ fontSize: 18, marginTop: 10, fontVariantNumeric: 'tabular-nums' }}>{label}</div>
        {typed && <div style={{ fontSize: 24, letterSpacing: 2, marginTop: 6, overflowWrap: 'anywhere' }}>{typed}</div>}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, alignItems: 'center', marginTop: 12, minHeight: 30 }}>
        {c.muted && <span style={{ background: '#D97A00', borderRadius: 14, padding: '4px 12px', fontWeight: 700, fontSize: 14 }}>🔇 Muet : le client ne t'entend pas</span>}
        {c.recAt && <span style={{ background: '#B91C1C', borderRadius: 14, padding: '4px 12px', fontWeight: 700, fontSize: 14 }}>⏺ Enregistrement {dur(Date.now() - c.recAt)}</span>}
      </div>
      <div style={{ flex: 1 }} />
      {pad ? (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 72px)', justifyContent: 'center', columnGap: 26, rowGap: 14 }}>
          {KEYS.map(d => (
            <button key={d} onClick={() => { setTyped(t => t + d); phone.dtmf(d) }} style={{ width: 72, height: 72, borderRadius: '50%', border: 0,
              background: 'rgba(255,255,255,.14)', color: '#fff', font: 'inherit', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
              <span style={{ fontSize: 32, lineHeight: 1 }}>{d}</span>
            </button>))}
        </div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', rowGap: 22, maxWidth: 300, width: '100%', margin: '0 auto' }}>
          {/* Grille 2 × 2, Enregistrer en bas à droite, loin du Raccrocher (2026-12-13). Oreille/haut-parleur retiré : Safari ne laisse pas une page web choisir l'écouteur */}
          {[<RoundBtn key="m" icon={<MicIcon off={c.muted} />} label={c.muted ? 'Rétablir' : 'Muet'} on={c.muted} color="#D97A00" disabled={!active} onClick={phone.toggleMute} />,
            <RoundBtn key="k" icon={<PadIcon />} label="Clavier" disabled={!active} onClick={() => setPad(true)} />,
            <RoundBtn key="h" icon={c.held ? '▶' : '⏸'} label={c.held ? 'Reprendre' : 'Attente'} on={c.held} disabled={!active} onClick={phone.toggleHold} />,
            <RoundBtn key="r" icon="⏺" label={c.recAt ? 'Arrêter' : 'Enregistrer'} on={!!c.recAt} color="#B91C1C" disabled={!active} onClick={phone.toggleRecord} />,
          ].filter(Boolean).map(b => <div key={b.key} style={{ display: 'flex', justifyContent: 'center' }}>{b}</div>)}
        </div>
      )}
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', marginTop: pad ? 26 : 48, position: 'relative' }}>
        <button onClick={phone.hangup} aria-label="Raccrocher" style={{ width: 78, height: 78, borderRadius: '50%', border: 0, background: '#E0342B', color: '#fff',
          display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <svg width="36" height="36" viewBox="0 0 24 24" fill="#fff" aria-hidden="true" style={{ transform: 'rotate(135deg)' }}>
            <path d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25c1.1.37 2.3.57 3.6.57a1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1z" /></svg></button>
        {pad && <button onClick={() => setPad(false)} style={{ position: 'absolute', right: 0, background: 'none', border: 0, color: '#fff', font: 'inherit', fontSize: 16 }}>Masquer</button>}
      </div>
    </div>
  )
}

// Page « Téléphone » : état du poste et clavier. Le poste est réglé par l'administrateur dans ERPCRM (Admin › Employés).
export function PhonePage() {
  const s = usePhone()
  useEffect(() => { holdScreen(true, 'telephone'); return () => holdScreen(false, 'telephone') }, [])
  const [cfg, setCfg] = useState(null)
  const [num, setNum] = useState('')
  const src = useRef('')                 // d'où vient le contenu de la case (journal de l'appel, 2026-12-13)
  const mark = x => { if (!src.current.split('+').includes(x)) src.current = src.current ? `${src.current}+${x}` : x }
  const [msg, setMsg] = useState(null)
  useEffect(() => { mapi.get('/sip/config').then(r => setCfg(r.data)).catch(e => setMsg(errMsg(e))) }, [])
  function dial() {
    setMsg(null)
    if (!num) { src.current = 'rappel'; setNum(phone.lastDialed()); return }      // case vide : le dernier numéro réapparaît, 2e appui = rappel
    phone.call(num, src.current || '?').catch(e => setMsg(e.message))
  }
  // Après un appel, la case se vide (Philippe 2026-12-12 : « je ne veux pas avoir à effacer mon numéro pour recomposer »)
  const inCall = !!s.call
  useEffect(() => { if (!inCall) { setNum(''); src.current = '' } }, [inCall])
  // Historique sous le clavier (Philippe 2026-12-12 : « voir c'est quoi que j'ai composé » ; ajouter un contact depuis
  // un numéro de la liste, à la place du bouton vert qui restait 10 min sur toutes les pages)
  const [hist, setHist] = useState(null)
  const [adding, setAdding] = useState(null)
  const [ok, setOk] = useState(null)
  // TASK-064.2 : plus de page « Derniers appels » séparée ; la liste se charge aussi PENDANT un appel (avant : seulement
  // hors appel, il fallait raccrocher pour voir l'historique) et se relit à la fin de l'appel
  const loadHist = () => mapi.get('/calls/recent').then(r => setHist(r.data.slice(0, 15))).catch(() => {})
  useEffect(() => { const t = setTimeout(loadHist, inCall ? 0 : 1500); return () => clearTimeout(t) }, [inCall])
  const STATUS = { registered: ['green', `● Poste ${cfg?.extension || ''} connecté — tes appels partent avec le numéro de Simple IP`], connecting: ['orange', s.busy ? 'Poste 221 occupé par une connexion précédente : nouvel essai automatique (moins de 2 min)…'.replace('221', cfg?.extension || '') : 'Connexion…'],
    error: ['red', s.error || 'Erreur'], starting: ['orange', 'Connexion…'],
    off: ['', cfg && !cfg.configured ? 'Poste pas encore réglé' : 'Poste arrêté'] }   // 2026-12-11 : « pas encore réglé » s'affichait pendant le chargement
  const [cls, txt] = STATUS[s.status] || STATUS.off
  return (
    <div>
      <BackTitle>Téléphone</BackTitle>
      <div className={`m-chip ${cls}`} style={{ marginBottom: 10, whiteSpace: 'normal' }}>{txt}</div>
      {msg && <div className="m-err">{msg}</div>}
      {s.lastFail && <div className="m-err">{s.lastFail}</div>}
      {cfg && !cfg.configured && <div className="m-card m-muted">Ton poste est réglé par l'administrateur dans ERPCRM (Admin › Employés, clic sur l'employé : poste et mot de passe SIP). Dès que c'est fait, il se connecte ici tout seul.</div>}
      {/* 2026-12-13 : le pavé reste toujours affiché (poste pas encore connecté = seulement « Appeler » grisé), sinon la
          liste des derniers appels montait à sa place et on croyait le pavé disparu */}
      {cfg?.configured && <div className="m-card">
        {/* autoComplete off (2026-12-13) : iOS proposait « mon numéro » (le cell de Philippe) dans cette case */}
        <input className="m-search" type="tel" inputMode="tel" autoComplete="off" autoCorrect="off" name="numero-a-composer" value={num}
          onChange={e => { mark('case'); setNum(e.target.value) }} placeholder="Numéro à composer" />
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8, margin: '10px 0' }}>
          {['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'].map(d => (
            <button key={d} className="m-btn sec" style={{ minHeight: 56, fontSize: 22 }} onClick={() => { if (!s.call) mark('clavier'); setNum(n => n + d); if (s.call) phone.dtmf(d); else phone.keyTone(d) }}>{d}</button>))}
        </div>
        {/* Philippe 2026-12-11 : « Effacer » enlève seulement le dernier chiffre (pas tout le numéro) */}
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="m-btn sec" style={{ flex: '0 0 34%' }} disabled={!num} onClick={() => setNum(n => n.slice(0, -1))} aria-label="Effacer le dernier chiffre">⌫ Effacer</button>
          <button className="m-btn green" style={{ flex: 1 }} disabled={s.status !== 'registered' || (!num && !phone.lastDialed()) || !!s.call} onClick={dial}>📞 Appeler</button>
        </div>
      </div>}
      {ok && <div className="m-ok">{ok}</div>}
      {hist?.length > 0 && <div className="m-card" style={{ padding: '6px 12px' }}>
        <h2 style={{ fontSize: 16, margin: '6px 0' }}>Derniers appels</h2>
        {hist.map(c => {
          const who = c.contact?.name || c.company?.name || c.caller_name || c.number_fmt || 'Numéro masqué'
          return (
            <div key={c.id} style={{ borderTop: '1px solid var(--m-line, #E5E7EB)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 0' }}>
              <button disabled={!c.number || !!s.call} onClick={() => { setOk(null); src.current = 'liste'; setNum(c.number) }} title="Mettre ce numéro dans la case"
                style={{ flex: 1, minWidth: 0, textAlign: 'left', background: 'none', border: 0, padding: 0, font: 'inherit', color: 'inherit' }}>
                <div style={{ fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  <span style={{ color: c.direction === 'out' ? 'var(--m-blue)' : 'var(--m-green)' }}>{c.direction === 'out' ? '↗' : '↙'}</span> {who}</div>
                <div className="m-muted" style={{ fontSize: 13 }}>{(c.contact || c.company || c.caller_name) && c.number_fmt ? `${c.number_fmt} · ` : ''}
                  {new Date(c.at).toLocaleString('fr-CA', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</div>
              </button>
              {c.number && !c.contact && <button className="m-chip blue" style={{ border: 0, font: 'inherit', fontSize: 13, fontWeight: 700, flexShrink: 0 }}
                onClick={() => { setOk(null); setAdding(c) }}>+ Contact</button>}
            </div>
            {(c.ticket || c.contact || c.company || c.overdue) && <div style={{ padding: '0 0 8px' }}>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {c.ticket && <Link to={`/m/t/${c.ticket.id}`} className="m-chip blue">Ticket en cours : {c.ticket.number}</Link>}
                {c.contact && <Link className="m-chip" to={`/m/p/${c.contact.id}`}>Contact</Link>}
                {c.company && <Link className="m-chip" to={`/m/c/${c.company.id}`}>Entreprise</Link>}
              </div>
              <Overdue o={c.overdue} />
            </div>}
          </div>)
        })}
      </div>}
      {adding && <AddNumberSheet number={adding.number} numberFmt={adding.number_fmt} onClose={() => setAdding(null)}
        onDone={m => { setAdding(null); setOk(m); loadHist() }} />}
      {s.status === 'error' && <button className="m-btn sec" onClick={() => phone.start()}>Réessayer</button>}
      <MyRecordings />
    </div>
  )
}

// Mes enregistrements : gardés sur le cellulaire (recordings.js) ; chaque ligne a son lecteur, son partage et sa poubelle
function MyRecordings() {
  const [recs, setRecs] = useState([])
  const [open, setOpen] = useState(null)          // id -> lecteur ouvert dans sa ligne
  const [urls, setUrls] = useState({})
  useEffect(() => {
    const load = () => listRecs().then(setRecs)
    load(); window.addEventListener('m-recs', load)
    return () => window.removeEventListener('m-recs', load)
  }, [])
  useEffect(() => () => Object.values(urls).forEach(u => URL.revokeObjectURL(u)), [])   // eslint-disable-line react-hooks/exhaustive-deps
  if (!recs.length) return null
  const play = r => {
    if (!urls[r.id]) setUrls(u => ({ ...u, [r.id]: URL.createObjectURL(r.blob) }))
    setOpen(o => (o === r.id ? null : r.id))
  }
  const when = at => new Date(at).toLocaleString('fr-CA', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
  return (
    <div className="m-card" style={{ padding: '6px 12px' }}>
      <h2 style={{ fontSize: 16, margin: '6px 0 2px' }}>Mes enregistrements</h2>
      <div className="m-muted" style={{ fontSize: 12, marginBottom: 4 }}>Gardés sur ce cellulaire seulement. « 💾 » pour les mettre dans Fichiers.</div>
      {recs.map(r => (
        <div key={r.id} style={{ padding: '8px 0', borderTop: '1px solid var(--m-line, #E5E7EB)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>⏺ {r.name || fmt(r.number)}</div>
              <div className="m-muted" style={{ fontSize: 13 }}>{when(r.at)} · {dur(r.duration)}</div>
            </div>
            <button className="m-chip blue" style={{ border: 0, font: 'inherit', fontSize: 15, flexShrink: 0 }} onClick={() => play(r)} aria-label="Écouter">{open === r.id ? '■' : '▶'}</button>
            <button className="m-chip blue" style={{ border: 0, font: 'inherit', fontSize: 15, flexShrink: 0 }} onClick={() => shareRec(r)} aria-label="Enregistrer dans Fichiers">💾</button>
            <button className="m-chip" style={{ border: 0, font: 'inherit', fontSize: 15, flexShrink: 0 }} aria-label="Supprimer"
              onClick={() => { if (confirm('Supprimer cet enregistrement de ce cellulaire ?')) delRec(r.id) }}>🗑</button>
          </div>
          {open === r.id && urls[r.id] && <audio src={urls[r.id]} controls autoPlay playsInline style={{ width: '100%', marginTop: 6 }} />}
        </div>
      ))}
    </div>
  )
}

// Chrono du ticket (dans la fiche du ticket) : démarrer / pause, temps travaillé
export function TicketTimer({ ticketId, highlight }) {
  const [t, setT] = useState(null)
  const [err, setErr] = useState(null)
  useEffect(() => { mapi.get(`/tickets/${ticketId}/timer`).then(r => setT({ ...r.data, at: Date.now() })).catch(() => {}) }, [ticketId])
  useTick(!!t?.running)
  if (!t) return null
  const secs = t.worked_seconds + (t.running ? Math.floor((Date.now() - t.at) / 1000) : 0)
  const hms = `${Math.floor(secs / 3600)}:${String(Math.floor(secs / 60) % 60).padStart(2, '0')}:${String(secs % 60).padStart(2, '0')}`
  async function act(a) {
    setErr(null)
    try { const r = await mapi.post(`/tickets/${ticketId}/timer/${a}`); setT({ ...r.data, at: Date.now() }) } catch (e) { setErr(errMsg(e)) }
  }
  return (
    <div className="m-card" style={highlight ? { border: '2px solid var(--m-green)' } : {}}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <div style={{ flex: 1 }}><div className="m-muted" style={{ fontSize: 14 }}>Chrono du ticket</div><b style={{ fontSize: 26 }}>⏱ {hms}</b></div>
        <button className={`m-btn small ${t.running ? 'sec' : 'green'}`} onClick={() => act(t.running ? 'pause' : 'start')}>{t.running ? '⏸ Pause' : '▶ Démarrer'}</button>
      </div>
      {err && <div className="m-err">{err}</div>}
    </div>
  )
}
