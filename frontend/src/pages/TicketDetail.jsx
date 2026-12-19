import { useState, useEffect, useRef, Fragment } from 'react'
import { useBack } from '../components/navTrail'
import EntityLink from '../components/EntityLink'
import { useParams, useNavigate, Link } from 'react-router-dom'
import api, { getToken } from '../services/api'
import { useLiveRefresh } from '../services/live'
import NewTaskModal from '../components/NewTaskModal'
import { AssistModal } from '../components/AssistTab'
import './Tickets.css'
import { parseDay } from '../utils/date'
import HistoryButton from '../components/HistoryButton'
import { askChoice, askConfirm, showAlert } from '../components/Dialog'
import { askNotificationPermission, showNotification } from '../components/ticketReminder'
import { ZekoText, streamZeko, zekoReducer, ZekoThinking, useEnterSends, isSendKey, EnterToggle, BUSY_RING } from '../components/ZekoChat'
import ConversationsSection from '../components/ConversationsSection'
import Autocomplete from '../components/Autocomplete'
import DocumentView from '../components/DocumentView'
import { CallButton, fmtNumber } from '../components/Phone'
import { IconPhone } from '../components/Icons'
import { fullTitle, shortName } from '../utils/shortName'

// TASK-006.5 étape 1 (2026-10-17) : le ticket = une conversation libre (texte + images, horodatée) et UN seul temps.
// Le chrono est tenu par le serveur (périodes) ; il démarre au bouton Démarrer ou au début de l'écriture, jamais à
// la simple ouverture ; un clic dessus corrige le temps (correction gardée : avant/après, qui, quand).
// Quitter la page n'arrête rien : les chronos actifs restent visibles en haut de l'écran (Layout).

const PRIORITY_LABELS = {
  faible:   { label: 'Faible',    color: '#6B7280' },
  normal:   { label: 'Normal',    color: 'var(--brand)' },
  urgent:   { label: 'Urgent',    color: '#D97706' },
  critique: { label: 'Critique',  color: '#DC2626' },
}

const STATUS_LABELS = {
  ouvert:              { label: 'Ouvert',                   color: 'var(--brand)' },
  en_cours:            { label: 'En cours',                 color: '#059669' },
  en_attente:          { label: 'En attente',                color: '#D97706' },
  en_attente_client:   { label: "En attente d'une réponse",  color: '#7C3AED' },
  facture:             { label: 'Facturé',                  color: '#0891B2' },
  ferme:               { label: 'Fermé',                    color: '#6B7280' },
}

const QUICK_TRANSITIONS = {
  ouvert:            ['en_cours'],
  en_attente_client: ['en_cours'],
}

// TASK-006.31 : un fichier placé dans le texte y laisse un repère, montré comme le fichier lui-même à cet endroit.
// Même motif que backend/app/core/ticket_attachments.py (MARKER_RE).
const MARKER_RE = /\[(?:Image|Fichier) : ([^\]\n]+)\]/g
const markerOf = f => `[${f.type?.startsWith('image/') ? 'Image' : 'Fichier'} : ${f.name}]`

export function fmtSecs(s) {
  s = Math.max(0, Math.floor(s))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60
  return `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}`
}

function fmtHM(s) {
  const neg = s < 0
  s = Math.abs(Math.round(s / 60))
  const h = Math.floor(s / 60), m = s % 60
  return `${neg ? '−' : ''}${h > 0 ? `${h} h ${String(m).padStart(2, '0')}` : `${m} min`}`
}

function fmtWhen(iso) {
  const d = new Date(iso)
  return d.toLocaleDateString('fr-CA') + ' ' + d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })
}

// « 1:20 », « 1h20 », « 1 h 20 » = 1 h 20 min ; « 80 » = 80 minutes
function parseDuration(txt) {
  const t = (txt || '').trim().toLowerCase().replace(/\s+/g, '')
  if (!t) return null
  let m = t.match(/^(\d+)[:h](\d{0,2})(?::(\d{1,2}))?m?i?n?$/)
  if (m) return (parseInt(m[1]) * 3600) + (parseInt(m[2] || '0') * 60) + parseInt(m[3] || '0')
  m = t.match(/^(\d+)(m|min)?$/)
  if (m) return parseInt(m[1]) * 60
  return null
}

const isClosed = t => ['ferme', 'facture'].includes(t?.status)

const STOP_LABELS = { pause: 'pause', fermeture: 'fermeture du ticket', autre_ticket: 'pause au démarrage d’un autre ticket', attente_client: 'en attente du client', navigateur_ferme: 'aucun écran ouvert — pause à la dernière présence', bascule_pr: 'bouton RP (le temps continue dans une nouvelle période)', inactivite: 'pause depuis le début de l’inactivité' }

export default function TicketDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const goBack = useBack('/tickets')
  const [ticket, setTicket] = useState(null)
  const [users, setUsers] = useState([])          // menu « Assigné » : utilisateurs actifs
  useEffect(() => { api.get('/v1/ref/users/managers').then(r => setUsers(r.data)).catch(() => setUsers([])) }, [])
  const [loading, setLoading] = useState(true)
  const [catalogue, setCatalogue] = useState([])
  const [sendingSum, setSendingSum] = useState(false)
  const [sumMsg, setSumMsg] = useState('')
  const [showTaskModal, setShowTaskModal] = useState(false)
  const [showAssist, setShowAssist] = useState(false)   // TASK-060 : assistance a distance
  const [showPreview, setShowPreview] = useState(false) // TASK-006.37 : aperçu du courriel au client
  const [showInvPreview, setShowInvPreview] = useState(false) // TASK-006.47 : aperçu de la facture (et cadeau de temps)
  const [taskRefreshKey, setTaskRefreshKey] = useState(0)
  const [editingContactEmail, setEditingContactEmail] = useState(false)
  const [contactEmailDraft, setContactEmailDraft] = useState('')
  const [savingContactEmail, setSavingContactEmail] = useState(false)
  const [showMissingEmailModal, setShowMissingEmailModal] = useState(false)
  const [showDonner, setShowDonner] = useState(false)
  const [showOpens, setShowOpens] = useState(false)
  const [opens, setOpens] = useState([])
  const [opensLoading, setOpensLoading] = useState(false)
  const [showTimeLog, setShowTimeLog] = useState(false)
  const [zekoLive, setZekoLive] = useState(null)      // réponse de Zéko en cours dans le fil
  const zekoAbortRef = useRef(null)
  const [enterSends, setEnterSends] = useEnterSends()

  // ── Chrono : valeur du serveur + secondes écoulées depuis la réponse (jamais l'heure de l'appareil) ──
  const fetchedAtRef = useRef(Date.now())
  const [tick, setTick] = useState(0)
  const [startAsk, setStartAsk] = useState(null)       // { others: [...] } — fenêtre « un autre ticket est actif »
  const [rpSet, setRpSet] = useState(false)           // TASK-006.63 : la fenêtre change le total RP (au lieu d'en ajouter)
  const [rpMinutes, setRpMinutes] = useState(null)     // TASK-006.61 : « Seulement X minutes » en RP (null = fermé)
  const [editTime, setEditTime] = useState(null)       // { value, reason } pendant la correction
  const typingStartDeclinedRef = useRef(false)         // « Annuler » au début de l'écriture : ne pas redemander à chaque touche
  const startingRef = useRef(false)

  // ── Message en cours ──
  const [draft, setDraft] = useState('')
  const [files, setFiles] = useState([])               // [{ file, url }]
  const draftRef = useRef(null)                        // TASK-006.31 : la boîte de texte
  // Hauteur de la boîte (Philippe, 2026-12-11 : « doubler la hauteur » et garder la taille quand je l'agrandis) :
  // 8 lignes par défaut ; la hauteur tirée au coin est retenue dans ce navigateur pour tous les tickets.
  const [draftHeight] = useState(() => { try { return Number(localStorage.getItem('ticketDraftHeight')) || null } catch { return null } })
  const draftObs = useRef(null)
  const draftBox = el => {                             // ref de la boîte : observe sa taille et retient la hauteur tirée
    draftRef.current = el
    draftObs.current?.disconnect(); draftObs.current = null
    if (!el || typeof ResizeObserver === 'undefined') return
    let first = true
    draftObs.current = new ResizeObserver(() => {
      if (first) { first = false; return }             // la première mesure = la taille d'ouverture, pas un geste
      const h = el.offsetHeight
      try { if (h) localStorage.setItem('ticketDraftHeight', String(h)) } catch { /* stockage bloqué */ }
    })
    draftObs.current.observe(el)
  }
  const caretRef = useRef(null)                        // dernière position du curseur (gardée quand on clique 📎)
  const [sending, setSending] = useState(false)
  const lastLocalEditRef = useRef(0)

  function applyTicket(t) {
    setTicket(prev => { if (prev && prev.my_running !== t.my_running) window.dispatchEvent(new Event('erpcrm-timers')); return t })
    fetchedAtRef.current = Date.now()
    setTick(x => x + 1)
    if (Date.now() - lastLocalEditRef.current > 5000) setDraft(t.draft_message || '')
  }

  const reloadTicket = () => api.get(`/v1/tickets/${id}`).then(r => applyTicket(r.data))

  useEffect(() => {
    setLoading(true)
    Promise.all([api.get(`/v1/tickets/${id}`), api.get('/v1/catalogue')]).then(([r, c]) => {
      applyTicket(r.data)
      setCatalogue(c.data.filter(i => i.id === r.data.catalogue_item_id || (i.is_active && i.type === 'connaissance'))) // services liés au taux horaire (famille « Connaissance »)
      setLoading(false)
    })
  }, [id])

  // Suit les changements faits ailleurs (autre appareil, réponse du client par courriel)
  useEffect(() => {
    const iv = setInterval(() => api.get(`/v1/tickets/${id}`).then(r => applyTicket(r.data)).catch(() => {}), 15000)
    return () => clearInterval(iv)
  }, [id])
  useLiveRefresh(['tickets', 'ticket_messages', 'ticket_attachments', 'ticket_time_periods', 'ticket_time_adjustments'],   // TASK-058
    () => api.get(`/v1/tickets/${id}`).then(r => applyTicket(r.data)).catch(() => {}))

  useEffect(() => {
    if (!ticket?.open_periods) return
    const iv = setInterval(() => setTick(x => x + 1), 1000)
    return () => clearInterval(iv)
  }, [ticket?.open_periods])

  // Brouillon gardé côté serveur (2 s après la dernière frappe)
  const draftSaveRef = useRef(null)
  function onDraftChange(v) {
    setDraft(v)
    lastLocalEditRef.current = Date.now()
    clearTimeout(draftSaveRef.current)
    draftSaveRef.current = setTimeout(() => api.put(`/v1/tickets/${id}`, { draft_message: v }).catch(() => {}), 2000)
    if (v.trim() && ticket && !ticket.my_running && !isClosed(ticket) && !startAsk && !typingStartDeclinedRef.current) startTimer(true)
  }

  // Démarrer : si d'autres chronos de ce technicien tournent, on demande (pause / laisser tourner / annuler)
  async function startTimer(fromTyping = false) {
    if (startingRef.current) return
    startingRef.current = true
    try {
      const others = (await api.get('/v1/tickets/timers/active')).data.filter(a => a.ticket_id !== id)
      if (others.length) { setStartAsk({ others, fromTyping }); return }
      applyTicket((await api.post(`/v1/tickets/${id}/timer/start`, { pause_others: false })).data)
    } finally { startingRef.current = false }
  }
  async function answerStart(choice) {
    const ask = startAsk
    setStartAsk(null)
    if (choice === 'cancel') { if (ask?.fromTyping) typingStartDeclinedRef.current = true; return }
    applyTicket((await api.post(`/v1/tickets/${id}/timer/start`, { pause_others: choice === 'pause' })).data)
  }
  async function pauseTimer() {
    applyTicket((await api.post(`/v1/tickets/${id}/timer/pause`)).data)
  }

  // ── Garder actif (Philippe 2026-12-10) ──
  // Par défaut, le chrono se met en pause quand on quitte la page du ticket, et après 2 min sans bouger la souris ni
  // taper (fenêtre qui reste jusqu'au retour). « Garder actif » (halo, éteint par défaut, retenu par ticket sur cet
  // ordinateur) le laisse tourner hors de la page et sans activité.
  const KEEP_KEY = `erpcrm.chrono.garder.${id}`
  const [keepActive, setKeepActive] = useState(() => { try { return localStorage.getItem(KEEP_KEY) === '1' } catch { return false } })
  const [idlePause, setIdlePause] = useState(null)        // heure de la mise en pause pour inactivité
  const keepRef = useRef(keepActive)
  const runningRef = useRef(false)
  const lastActRef = useRef(Date.now())
  useEffect(() => { try { setKeepActive(localStorage.getItem(KEEP_KEY) === '1') } catch { /* */ } }, [id])
  useEffect(() => { keepRef.current = keepActive; try { localStorage.setItem(KEEP_KEY, keepActive ? '1' : '0') } catch { /* */ } }, [keepActive, KEEP_KEY])
  useEffect(() => { runningRef.current = !!ticket?.my_running }, [ticket?.my_running])
  const pauseNow = () => fetch(`/api/v1/tickets/${id}/timer/pause`, { method: 'POST', keepalive: true, headers: { Authorization: `Bearer ${getToken()}` } })
    .then(() => window.dispatchEvent(new Event('erpcrm-timers'))).catch(() => {})
  // On quitte la page (autre page, autre ticket, onglet fermé) : pause, sauf « Garder actif »
  useEffect(() => {
    const onUnload = () => { if (runningRef.current && !keepRef.current) pauseNow() }
    window.addEventListener('beforeunload', onUnload)
    return () => { window.removeEventListener('beforeunload', onUnload); onUnload() }
  }, [id])
  // TASK-006.76 (Philippe 2026-12-16) : N minutes (Administration › Tickets, 2 par défaut) sans souris ni clavier ->
  // le chrono CONTINUE et une fenêtre demande, en durées seulement (Philippe : « c'est un chronomètre », jamais d'heure) :
  // « Non, enlever les 1 h 45 » (pause rétroactive au début de l'inactivité) ou « Oui, garder les 1 h 45 ». Plus de pause automatique.
  const idleMsRef = useRef(120000)
  const idleRef = useRef(null)
  const ticketRef = useRef(null)
  ticketRef.current = ticket
  useEffect(() => { api.get('/v1/settings').then(r => { idleMsRef.current = (r.data.ticket_idle_minutes ?? 2) * 60000 }).catch(() => {}) }, [])
  useEffect(() => {
    const act = () => { if (!idleRef.current) lastActRef.current = Date.now() }   // fenêtre ouverte : l'heure du début reste
    const evs = ['mousemove', 'mousedown', 'keydown', 'wheel', 'touchstart']
    evs.forEach(e => window.addEventListener(e, act, { passive: true }))
    const iv = setInterval(() => {
      if (idleRef.current || !runningRef.current || keepRef.current || !idleMsRef.current) return
      if (Date.now() - lastActRef.current < idleMsRef.current) return
      idleRef.current = new Date(lastActRef.current)
      setIdlePause(idleRef.current)
      // TASK-006.83 : la question peut être cachée sous une autre fenêtre (autre écran) -> notification Windows ; un clic
      // ramène à ce ticket
      const tk = ticketRef.current
      showNotification(`Chrono ${tk?.number || 'du ticket'}${tk?.company_name ? ` — ${tk.company_name}` : ''}`,
        `Aucune activité depuis ${Math.round(idleMsRef.current / 60000)} min. Garder ce temps dans le chrono ?`)
    }, 10000)
    return () => { evs.forEach(e => window.removeEventListener(e, act)); clearInterval(iv) }
  }, [id])
  function idleAnswer(pause) {
    const since = idleRef.current
    idleRef.current = null; setIdlePause(null); lastActRef.current = Date.now()
    if (!pause || !since) return
    api.post(`/v1/tickets/${id}/timer/pause`, { at: since.toISOString() })
      .then(r => { applyTicket(r.data); window.dispatchEvent(new Event('erpcrm-timers')) }).catch(() => {})
  }

  // Bouton PR — relations publiques (TASK-006.58, Philippe 2026-12-09) : questions du client, prévente… le chrono
  // continue, mais ce temps n'est jamais facturé ; il est compté à part pour les statistiques.
  async function togglePr() {
    if (!ticket.pr_mode) {
      const c = await askChoice('RP — relations publiques : à partir de maintenant, le temps du ticket compte comme RP (jamais facturé, montré à 0 $ sur la facture, compté à part pour les statistiques). Mettre aussi le temps déjà fait sur ce ticket en RP ?',
        [['cancel', 'Annuler'], ...(ticket.pr_seconds > 0 ? [['edit', `Modifier le temps RP (${fmtHM(ticket.pr_seconds)})`]] : []),
         ['now', 'Non, à partir de maintenant'], ['minutes', 'Seulement X minutes'], ['all', 'Oui, tout le temps du ticket']])
      if (c === 'cancel' || !c) return
      if (c === 'minutes') { setRpMinutes(''); setRpSet(false); return }   // TASK-006.61
      if (c === 'edit') { editRp(); return }                                // TASK-006.63
      applyTicket((await api.post(`/v1/tickets/${id}/pr`, { on: true, include_past: c === 'all' })).data)
    } else {
      applyTicket((await api.post(`/v1/tickets/${id}/pr`, { on: false })).data)
    }
  }

  // TASK-006.61 (Philippe 2026-12-15) : X minutes du temps déjà fait passent en RP ; le chrono et le mode ne changent pas
  // TASK-006.63 (Philippe 2026-12-15 : « ce n'est pas 18 min mais 14 min, je n'ai aucun moyen de le changer ») : le total RP
  function editRp() { setRpMinutes(String(Math.round(ticket.pr_seconds / 60))); setRpSet(true) }
  async function saveRpMinutes() {
    const m = parseInt(rpMinutes, 10)
    if (!(m > 0) && !(rpSet && m === 0)) return
    try {
      applyTicket((await api.post(`/v1/tickets/${id}/pr`, rpSet ? { on: false, set_minutes: m } : { on: false, minutes: m })).data)
      setRpMinutes(null)
    } catch (e) { showAlert(e.response?.data?.detail || 'Erreur') }
  }

  async function saveTime() {
    const secs = parseDuration(editTime.value)
    if (secs === null) return
    const r = await api.put(`/v1/tickets/${id}/time`, { seconds: secs, reason: editTime.reason })
    setEditTime(null)
    applyTicket(r.data)
    window.dispatchEvent(new Event('erpcrm-timers'))
  }

  // ── Images : coller, glisser ou choisir ──
  function addFiles(list) {
    let arr = Array.from(list || []).filter(f => f.size > 0)
    if (!arr.length) return
    // Deux fichiers du même nom dans un message (photos « image.jpg » du cellulaire) : « image (2).jpg », pour que
    // chaque repère du texte désigne un seul fichier
    const taken = new Set(files.map(f => f.file.name))
    arr = arr.map(f => {
      let name = f.name || 'fichier', n = 2
      const dot = name.lastIndexOf('.'), base = dot > 0 ? name.slice(0, dot) : name, ext = dot > 0 ? name.slice(dot) : ''
      while (taken.has(name)) name = `${base} (${n++})${ext}`
      taken.add(name)
      return name === f.name ? f : new File([f], name, { type: f.type })
    })
    setFiles(prev => [...prev, ...arr.map(f => ({ file: f, url: f.type.startsWith('image/') ? URL.createObjectURL(f) : null }))])
    // TASK-006.79 : gardé tout de suite sur le serveur (avec le brouillon) : on peut quitter le ticket et revenir
    arr.forEach(f => { const fd = new FormData(); fd.append('file', f, f.name); api.post(`/v1/tickets/${id}/draft-files`, fd).catch(() => setSumMsg(`${f.name} : pas gardé sur le serveur`)) })
    // TASK-006.31 : le repère va où est le curseur, sur sa propre ligne, et on continue d'écrire en dessous
    const at = caretRef.current == null ? draft.length : Math.min(caretRef.current, draft.length)
    const before = draft.slice(0, at), after = draft.slice(at)
    const ins = (before && !before.endsWith('\n') ? '\n' : '') + arr.map(markerOf).join('\n') + '\n'
    onDraftChange(before + ins + after)
    const pos = (before + ins).length
    caretRef.current = pos
    requestAnimationFrame(() => { const t = draftRef.current; if (t) { t.focus(); t.setSelectionRange(pos, pos) } })
    if (ticket && !ticket.my_running && !isClosed(ticket) && !startAsk && !typingStartDeclinedRef.current) startTimer(true)
  }
  function onPaste(e) {
    const imgs = Array.from(e.clipboardData?.items || []).filter(i => i.kind === 'file').map(i => i.getAsFile()).filter(Boolean)
    if (imgs.length) { e.preventDefault(); addFiles(imgs.map((f, i) => f.name && f.name !== 'image.png' ? f : new File([f], `capture-${Date.now()}-${i}.png`, { type: f.type || 'image/png' }))) }
  }
  function removeFile(i) {
    const f = files[i]
    if (f) onDraftChange(draft.replace(markerOf(f.file) + '\n', '').replace(markerOf(f.file), ''))   // son repère part aussi
    if (f) api.delete(`/v1/tickets/${id}/draft-files/${encodeURIComponent(f.file.name)}`).catch(() => {})
    setFiles(prev => { const f = prev[i]; if (f?.url) URL.revokeObjectURL(f.url); return prev.filter((_, j) => j !== i) })
  }

  async function sendMessage() {
    if (sending || (!draft.trim() && !files.length)) return false
    setSending(true)
    // 2026-11-23 : la sauvegarde du brouillon (2 s après la frappe) est annulée dès le clic, avant l'envoi ; sinon
    // elle partait pendant l'envoi et remettait le message envoyé comme brouillon (resté dans la boîte)
    clearTimeout(draftSaveRef.current)
    try {
      const fd = new FormData()
      // repère sans fichier -> retiré ; TASK-006.79 : les fichiers sont déjà sur le serveur (brouillon), le serveur
      // joint au message ceux que le texte nomme
      const names = new Set(files.map(f => f.file.name))
      fd.append('body', draft.replace(MARKER_RE, (m, n) => names.has(n.trim()) ? m : '').replace(/\n{3,}/g, '\n\n'))
      const r = await api.post(`/v1/tickets/${id}/messages`, fd)
      files.forEach(f => f.url && URL.revokeObjectURL(f.url))
      setFiles([])
      caretRef.current = null
      lastLocalEditRef.current = 0
      typingStartDeclinedRef.current = false
      applyTicket(r.data)
      // TASK-006.64 (Philippe, 2026-12-15) : Zéko répond seulement si le message commence par « Z » suivi d'une espace
      // (ou « Zéko ») ; un compte rendu sans ce signal est enregistré sans réponse (« Zéko, réponds » reste au survol)
      if (/^\s*(z|z[ée]ko)[\s,:]/i.test(draft)) askZeko()
      return true
    } catch (e) {
      const detail = e.response?.data?.detail
      if (detail?.saved) {
        // 2026-11-23 (TASK-006.36) : message enregistré, seul l'affichage a planté -> boîte vidée, on le dit clairement
        files.forEach(f => f.url && URL.revokeObjectURL(f.url))
        setFiles([]); setDraft(''); caretRef.current = null; lastLocalEditRef.current = 0
        setSumMsg(detail.message)
        setTimeout(() => setSumMsg(''), 15000)
        reloadTicket().catch(() => {})
        return true
      }
      api.put(`/v1/tickets/${id}`, { draft_message: draft }).catch(() => {})   // envoi échoué : le texte reste gardé
      setSumMsg((typeof detail === 'string' && detail) || 'Erreur : le message n’est PAS envoyé (il reste dans la boîte)')
      setTimeout(() => setSumMsg(''), 8000)
      return false
    } finally { setSending(false) }
  }

  async function askZeko() {
    const ctrl = new AbortController()
    zekoAbortRef.current = ctrl
    setZekoLive({ text: '', steps: [], thinking: true, error: null })
    try {
      await streamZeko(`/api/v1/zeko/tickets/${id}/reply`, null, ev => {
        if (ev.type === 'erreur') setZekoLive(l => ({ ...l, error: ev.texte }))
        else setZekoLive(l => zekoReducer(l, ev))
      }, ctrl.signal)
    } catch (e) {
      if (e.name !== 'AbortError') { setSumMsg(e.message || 'Zéko n’a pas pu répondre'); setTimeout(() => setSumMsg(''), 6000) }
    } finally {
      zekoAbortRef.current = null
      applyTicket((await api.get(`/v1/tickets/${id}`)).data)
      setZekoLive(l => (l?.error ? l : null))
    }
  }
  useEffect(() => () => zekoAbortRef.current?.abort(), [])

  async function deleteAttachment(aid) {
    if (!await askConfirm('Supprimer cette image ?')) return
    applyTicket((await api.delete(`/v1/tickets/attachments/${aid}`)).data)
  }
  // TASK-006.72 : ce message (et ceux d'après) part dans un nouveau ticket « Suite du … » ; ce ticket reprend l'état
  // qu'il avait avant que la réponse le rouvre
  async function splitToNewTicket(mid) {
    if (!await askConfirm("Faire un nouveau ticket avec ce message (et ceux d'après) ? Si cette réponse avait rouvert ce ticket, il reprend son état d'avant (fermé ou facturé).")) return
    try { navigate(`/tickets/${(await api.post(`/v1/tickets/${id}/messages/${mid}/split-to-new-ticket`)).data.id}`) }
    catch (e) { setSumMsg(e.response?.data?.detail || 'Erreur'); setTimeout(() => setSumMsg(''), 5000) }
  }
  async function mergeBack() {
    if (!await askConfirm(`Ramener ce ticket dans le ${ticket.follows_label} ? Ses messages y retournent, le ${ticket.follows_label} se rouvre et ce ticket-ci est supprimé.`)) return
    try { navigate(`/tickets/${(await api.post(`/v1/tickets/${id}/merge-back`)).data.id}`) }
    catch (e) { setSumMsg(e.response?.data?.detail || 'Erreur'); setTimeout(() => setSumMsg(''), 6000) }
  }

  async function donnerTemps(mins) {
    applyTicket((await api.post(`/v1/tickets/${id}/time/offer`, { seconds: mins * 60 })).data)
  }
  async function cancelOffer(aid, question = 'Retirer ce temps offert ?') {
    if (!await askConfirm(question)) return
    applyTicket((await api.delete(`/v1/tickets/${id}/time/offer/${aid}`)).data)
  }

  async function update(fields) {
    const t = (await api.put(`/v1/tickets/${id}`, fields)).data
    applyTicket(t)
    // TASK-006.49 (Philippe 2026-12-01 : « une fois que je ferme un ticket, retourne à ma liste ; ça me sert à rien de
    // rester dans un ticket fermé ») : « → Fermé » et la fermeture sans courriel ramènent à la liste des tickets
    if (fields.status === 'ferme' && isClosed(t)) navigate('/tickets')
  }

  async function deleteTicket() {
    if (!await askConfirm('Supprimer ce ticket ?')) return
    await api.delete(`/v1/tickets/${id}`)
    navigate('/tickets')
  }

  async function saveContactEmail() {
    if (!contactEmailDraft.trim()) return
    setSavingContactEmail(true)
    try {
      await api.patch(`/v1/companies/${ticket.company_id}/contacts/${ticket.contact_id}`, { email: contactEmailDraft.trim() })
      applyTicket((await api.get(`/v1/tickets/${id}`)).data)
      setEditingContactEmail(false)
    } finally { setSavingContactEmail(false) }
  }

  // TASK-006.30 : un courriel par bouton. « En attente d'une réponse » (met mon chrono en pause), « Envoyer le résumé »
  // (où on est rendu, l'état ne change pas), « Fermer » (courriel « Ticket fermé » ; sans courriel du contact, il ferme seulement)
  const SUMMARY = {
    attente: { payload: { wait_for_client: true }, done: "Courriel envoyé, en attente d'une réponse ✓" },
    suivi:   { payload: {},                        done: 'Résumé envoyé au client ✓' },
    ferme:   { payload: { close: true },           done: 'Ticket fermé, courriel envoyé au client ✓' },
  }
  const [pendingKind, setPendingKind] = useState('attente')   // bouton à reprendre après « Pas de courriel »
  async function summaryAction(kind) {
    // TASK-006.25 (Philippe 2026-11-17) : ce qui est écrit dans la boîte part d'abord, comme « Envoyer » ; puis la demande
    // est enregistrée et Zéko envoie le courriel quand il a fini d'écrire le texte du client -- un seul clic
    if ((draft.trim() || files.length) && !await sendMessage()) return
    if (!ticket.contact_email) {
      if (kind === 'ferme') { await update({ status: 'ferme' }); return }
      setPendingKind(kind); setContactEmailDraft(''); setShowMissingEmailModal(true); return
    }
    await sendSummary(kind)
  }
  async function sendSummary(kind) {
    setSendingSum(true); setSumMsg('')
    try {
      const t = (await api.post(`/v1/tickets/${id}/send-summary`, SUMMARY[kind].payload)).data
      applyTicket(t)
      if (!t.pending_summary_kind) setSumMsg(SUMMARY[kind].done)
      // TASK-006.49 : « ✓ Fermer » ramène à la liste -- fermé tout de suite, ou Zéko finit le courriel puis ferme
      // (s'il échoue, le ticket reste ouvert dans la liste avec son message rouge)
      if (kind === 'ferme' && (isClosed(t) || t.pending_summary_kind === 'ferme')) navigate('/tickets')
    } catch (e) {
      setSumMsg(e.response?.data?.detail || 'Erreur envoi courriel')
    } finally { setSendingSum(false); setTimeout(() => setSumMsg(''), 4000) }
  }
  async function cancelPending() {
    if (!await askConfirm('Annuler ce courriel ? Rien ne sera envoyé au client et l’état du ticket ne change pas.')) return
    applyTicket((await api.delete(`/v1/tickets/${id}/send-summary`)).data)
  }
  async function saveClientText(mid, text) {
    try { applyTicket((await api.put(`/v1/tickets/${id}/messages/${mid}/client-text`, { text })).data) }
    catch (e) { setSumMsg(e.response?.data?.detail || 'Erreur'); setTimeout(() => setSumMsg(''), 5000) }
  }
  async function retryClientText(mid) {
    applyTicket((await api.post(`/v1/tickets/${id}/messages/${mid}/client-text/retry`)).data)
  }
  async function saveContactEmailAndSend() {
    if (!contactEmailDraft.trim()) return
    setSavingContactEmail(true)
    try {
      await api.patch(`/v1/companies/${ticket.company_id}/contacts/${ticket.contact_id}`, { email: contactEmailDraft.trim() })
      setShowMissingEmailModal(false)
      await sendSummary(pendingKind)
    } finally { setSavingContactEmail(false) }
  }

  // TASK-006.33 : bande d'une demande que Zéko réglait (boutons « Zéko, règle… » retirés, TASK-006.75) ; reste pour
  // les anciennes demandes (sûr -> changement fait, ticket fermé, courriel au client ;
  // pas sûr -> une question ici, Oui / Non)
  const [zrBusy, setZrBusy] = useState(false)
  const [closeClicked, setCloseClicked] = useState(false)     // « Fermer » cliqué : bleu avec ✓ pendant l'envoi
  // TASK-006.77 : documents du ticket (courriels reliés, fichiers des messages) puis de la compagnie ; montrés dans les
  // messages (case cochée par défaut, retenue sur cet ordinateur) ; décochée : seulement leur nom (lien)
  const [docs, setDocs] = useState({ ticket: [], company: [] })
  const [docsOpen, setDocsOpen] = useState(false)
  const [docsInline, setDocsInline] = useState(() => { try { return localStorage.getItem('erpcrm.ticket.docs.inline') !== '0' } catch { return true } })
  useEffect(() => { try { localStorage.setItem('erpcrm.ticket.docs.inline', docsInline ? '1' : '0') } catch { /* */ } }, [docsInline])
  const nMsgs = ticket?.messages?.length
  // TASK-006.79 : fichiers du brouillon repris du serveur en revenant dans le ticket (aperçu des images)
  useEffect(() => {
    let live = true
    api.get(`/v1/tickets/${id}/draft-files`).then(async r => {
      const got = await Promise.all(r.data.map(async d => {
        let url = null
        if (d.media_type.startsWith('image/')) {
          try { url = URL.createObjectURL((await api.get(`/v1/tickets/${id}/draft-files/${encodeURIComponent(d.name)}`, { responseType: 'blob' })).data) } catch { /* */ }
        }
        return { file: { name: d.name, type: d.media_type, size: d.size }, url }
      }))
      if (live) setFiles(got)
    }).catch(() => {})
    return () => { live = false }
  }, [id])
  const loadDocs = () => api.get(`/v1/tickets/${id}/documents`).then(r => setDocs(r.data)).catch(() => {})
  useEffect(() => { loadDocs() }, [id, nMsgs])
  // un courriel relié au ticket (support@, « Faire un ticket ») ou un fichier ajouté ailleurs : la liste se refait seule
  useLiveRefresh(['mail_messages', 'ticket_attachments', 'ticket_messages'], loadDocs)
  async function zekoRequest(action) {
    setZrBusy(true)
    try {
      applyTicket((action === 'start' ? await api.post(`/v1/tickets/${id}/zeko-request`)
                                      : await api.put(`/v1/tickets/${id}/zeko-request`, { action })).data)
    } catch (e) { setSumMsg(e.response?.data?.detail || 'Erreur'); setTimeout(() => setSumMsg(''), 5000) }
    setZrBusy(false)
  }

  async function toggleOpens() {
    if (showOpens) { setShowOpens(false); return }
    setShowOpens(true); setOpensLoading(true)
    try { setOpens((await api.get(`/v1/track/ticket/${id}/opens`)).data) } finally { setOpensLoading(false) }
  }

  if (loading) return <div className="page"><div className="loading">Chargement...</div></div>
  if (!ticket) return null

  const p = PRIORITY_LABELS[ticket.priority] || PRIORITY_LABELS.normal
  const s = STATUS_LABELS[ticket.status] || STATUS_LABELS.ouvert
  const quickTransitions = QUICK_TRANSITIONS[ticket.status] || []
  const closed = isClosed(ticket)
  const zekoBusy = !!zekoLive && !zekoLive.error
  const zekoWriting = ticket.messages.some(m => m.author_kind === 'tech' && m.client_text_state === 'a_faire')
  void tick
  const liveSecs = ticket.worked_seconds + ticket.open_periods * Math.floor((Date.now() - fetchedAtRef.current) / 1000)
  const othersRunning = ticket.open_periods - (ticket.my_running ? 1 : 0)
  const corrections = ticket.adjustments.filter(a => a.kind === 'correction')
  const offers = ticket.adjustments.filter(a => a.kind === 'offert')
  const rpAdjs = ticket.adjustments.filter(a => a.kind === 'pr')
  const btn = { fontSize: 13, padding: '6px 16px', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }
  // TASK-006.30 : mêmes boutons en haut et juste au-dessus de la boîte de message (Philippe : « plus le message devient
  // grand, plus les boutons sont haut »)
  const pendingSum = ticket.pending_summary_kind
  const PENDING_LABEL = { attente: "« En attente de votre réponse »", suivi: '« Suivi »', ferme: '« Ticket fermé »' }
  const busySum = sendingSum || !!pendingSum
  const pendingBanner = pendingSum && (
    <div style={{ border: `1px solid ${ticket.pending_summary_error ? '#DC2626' : 'var(--brand)'}`, borderRadius: 8, padding: '8px 12px', fontSize: 13, background: 'var(--c-surface)' }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        {ticket.pending_summary_error
          ? <span style={{ color: '#DC2626' }}>✗ {ticket.pending_summary_error}</span>
          : <span>⏳ Zéko écrit la réponse au client — il enverra le courriel {PENDING_LABEL[pendingSum]} dès qu'il aura fini{pendingSum === 'ferme' ? ' et fermera le ticket' : pendingSum === 'attente' ? " et mettra le ticket en attente d'une réponse" : ''}.</span>}
        <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 8px', marginLeft: 'auto' }} onClick={cancelPending}>Annuler ce courriel</button>
      </div>
      {ticket.pending_summary_error && ticket.messages.filter(m => m.author_kind === 'tech' && m.client_text_state === 'erreur').map(m => (
        <ClientTextFix key={m.id} m={m} onSave={text => saveClientText(m.id, text)} onRetry={() => retryClientText(m.id)} />
      ))}
    </div>
  )
  const zr = ticket.zeko_request
  const zrWorking = zr && ['analyse', 'oui', 'en_cours'].includes(zr.etat)
  const zrBanner = zr && (
    <div style={{ border: `1px solid ${zr.erreur || zr.etat === 'erreur' ? '#DC2626' : 'var(--brand)'}`, borderRadius: 8, padding: '8px 12px', fontSize: 13,
                  background: 'var(--c-surface)', marginBottom: 10, display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
      <span style={{ flex: 1, minWidth: 260 }}>
        <b style={{ color: 'var(--brand)' }}>Zéko : </b>
        {zr.etat === 'analyse' && '⏳ je lis la demande du client…'}
        {(zr.etat === 'oui' || zr.etat === 'en_cours') && `⏳ je fais le changement${zr.changement ? ` (${zr.changement})` : ''}, puis je ferme le ticket et j'écris au client…`}
        {zr.etat === 'question' && zr.question}
        {zr.etat === 'fait' && <>✓ {zr.resultat} Ticket fermé{zr.erreur ? '' : ', le client a reçu le courriel « Ticket fermé »'}.</>}
        {(zr.etat === 'impossible' || zr.etat === 'refuse') && zr.raison}
        {zr.etat === 'erreur' && <span style={{ color: '#DC2626' }}>{zr.erreur}</span>}
        {zr.erreur && zr.etat !== 'erreur' && <div style={{ color: '#DC2626', marginTop: 4 }}>✗ {zr.erreur}</div>}
      </span>
      {zr.etat === 'question' && <>
        <button className="btn-primary" style={{ fontSize: 12 }} disabled={zrBusy} onClick={() => zekoRequest('oui')}>Oui</button>
        <button className="btn-secondary" style={{ fontSize: 12 }} disabled={zrBusy} onClick={() => zekoRequest('non')}>Non</button>
      </>}
      {!zrWorking && zr.etat !== 'question' && <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 8px' }} onClick={() => zekoRequest('fermer')}>OK</button>}
    </div>
  )
  const actionButtons = closed
    ? <button className="btn-secondary" onClick={() => update({ status: 'ouvert' })} style={{ fontSize: 12 }}>↩ Ouvrir</button>
    : <>
        <button className="btn-secondary" onClick={() => summaryAction('attente')} disabled={busySum} style={{ fontSize: 12 }}>📧 En attente d'une réponse</button>
        <button className="btn-secondary" onClick={() => summaryAction('suivi')} disabled={busySum} style={{ fontSize: 12 }}>📨 Envoyer le résumé</button>
        {/* Philippe 2026-12-16 : « Fermer » transparent (un bouton bleu avec ✓ avait l'air déjà fermé) ; bleu avec ✓ une fois cliqué */}
        {pendingSum === 'ferme' || (busySum && closeClicked)
          ? <button className="btn-primary" disabled style={{ fontSize: 12 }}>✓ Fermer</button>
          : <button className="btn-secondary" onClick={() => { setCloseClicked(true); summaryAction('ferme') }} disabled={busySum} style={{ fontSize: 12 }}>Fermer</button>}
      </>
  // Philippe 2026-11-17 : en bas, les boutons vont à DROITE du dernier message de gauche (client / Zéko), de mon côté,
  // pour ne pas prendre une ligne de plus au-dessus de la boîte de message. Dernier message = le mien : ligne à droite.
  const lastMsg = ticket.messages[ticket.messages.length - 1]
  const asideAt = zekoLive ? 'live' : lastMsg ? (lastMsg.author_kind === 'tech' ? null : lastMsg.id) : ticket.description ? 'desc' : null
  const asideButtons = (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 6, flexShrink: 0 }}>
      {/* Philippe 2026-11-17 : sur une seule ligne, dans l'ordre En attente d'une réponse · Envoyer le résumé · Fermer */}
      <div style={{ display: 'flex', gap: 8, whiteSpace: 'nowrap' }}>{actionButtons}</div>
      {sumMsg && <span style={{ fontSize: 12, color: sumMsg.includes('✓') ? '#059669' : '#DC2626' }}>{sumMsg}</span>}
    </div>
  )
  const withAside = (key, node) => asideAt !== key ? node : (
    <div key={key} style={{ display: 'flex', gap: 12, alignItems: 'flex-end' }}>
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>{node}</div>
      {asideButtons}
    </div>
  )

  return (
    <div className="page">
      <div className="tkt-sticky-header">
        <div className="page-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <button className="btn-secondary" onClick={goBack} style={{ padding: '6px 12px' }}>← Retour</button>
            <div>
              <h1 className="page-title" style={{ marginBottom: 2 }}>{ticket.title}</h1>
              <p className="page-sub">{ticket.number} · <EntityLink kind="company" id={ticket.company_id} title={fullTitle(ticket.company_name)}>{shortName(ticket.company_name)}</EntityLink>{ticket.contact_name && <> · <EntityLink kind="contact" id={ticket.contact_id}>{ticket.contact_name}</EntityLink></>}</p>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <span className="tkt-badge" style={{ background: p.color }}>{p.label}</span>
            {/* TASK-006.56 : l'état est un menu (En cours, En attente d'une réponse, Envoyer le résumé, Fermer ; fermé : Ouvrir) */}
            <StatusMenu label={s.label} color={s.color} closed={closed} busy={busySum}
              transitions={quickTransitions.map(t => ({ label: `→ ${STATUS_LABELS[t]?.label}`, run: () => update({ status: t }) }))}
              onOpen={() => update({ status: 'ouvert' })} onSummary={summaryAction} />
            <button className="btn-secondary" onClick={() => setShowAssist(true)} style={{ fontSize: 12 }}>💻 Assistance</button>
            {/* TASK-006.84 (Philippe 2026-12-19) : bleu dégradé de Zéko tant qu'il réécrit un message pour le client ; redevient normal quand l'aperçu est prêt */}
            <button className={`btn-secondary${zekoWriting ? ' zeko-writing' : ''}`} onClick={() => { if (!zekoWriting) setShowPreview(true) }} style={{ fontSize: 12 }}
              title={zekoWriting ? 'Zéko réécrit le texte pour le client — le bouton s’ouvrira quand il redeviendra normal' : "Voir le courriel que le client recevrait (rien n'est envoyé)"}>👁 Aperçu client</button>
            <button className="btn-secondary" onClick={() => setShowInvPreview(true)} style={{ fontSize: 12 }} title="Voir la facture que la fermeture créerait, et offrir du temps en cadeau (rien n'est facturé)">🧾 Aperçu facture</button>
            {!closed && <button className="btn-danger" onClick={deleteTicket} title="Supprimer ce ticket" style={{ padding: '6px 11px' }}>✕</button>}
          </div>
        </div>
        {sumMsg && <div style={{ padding: '0 0 8px', fontSize: 13, color: sumMsg.includes('✓') ? '#059669' : '#DC2626' }}>{sumMsg}</div>}
        {pendingSum && <div style={{ padding: '0 0 8px', fontSize: 13, color: ticket.pending_summary_error ? '#DC2626' : 'var(--brand)' }}>
          {ticket.pending_summary_error ? '✗ Courriel au client en attente : voir en bas du ticket' : `⏳ Zéko écrit la réponse au client — courriel ${PENDING_LABEL[pendingSum]} envoyé dès qu'il aura fini`}
          {/* TASK-006.65 : annulable ici aussi (le bouton du bas restait hors de vue) */}
          <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 8px', marginLeft: 10 }} onClick={cancelPending}>Annuler ce courriel</button></div>}

        {zrBanner}
        {ticket.follows_ticket_id && (
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, marginBottom: 8 }}>
            <span style={{ border: '1px solid var(--c-border)', borderRadius: 12, padding: '2px 10px', color: 'var(--c-text-2)' }}>
              ↩ Suite du <Link to={`/tickets/${ticket.follows_ticket_id}`}>{ticket.follows_label}</Link>
            </span>
            {!closed && <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 8px' }} onClick={mergeBack}
              title="Ce nouveau ticket n'avait pas lieu d'être : ses messages retournent dans l'ancien, qui se rouvre">Ramener dans le {ticket.follows_label}</button>}
          </div>
        )}
        <ExternalRefs ticket={ticket} closed={closed} onChange={applyTicket} />

        {/* ── Le chrono du ticket : LE temps du ticket ── */}
        <div style={{ background: ticket.pr_mode ? '#4C1D95' : '#1E293B', color: '#fff', padding: '10px 20px', borderRadius: 10, display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', marginBottom: 10, transition: 'background .2s' }}>
          {editTime ? (
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <input autoFocus value={editTime.value} onChange={e => setEditTime(x => ({ ...x, value: e.target.value }))}
                onKeyDown={e => { if (e.key === 'Enter') saveTime(); if (e.key === 'Escape') setEditTime(null) }}
                placeholder="1:20 ou 80" style={{ width: 110, fontFamily: 'monospace', fontSize: 20, fontWeight: 700, padding: '2px 8px' }} />
              <input value={editTime.reason} onChange={e => setEditTime(x => ({ ...x, reason: e.target.value }))}
                onKeyDown={e => { if (e.key === 'Enter') saveTime(); if (e.key === 'Escape') setEditTime(null) }}
                placeholder="Raison (facultatif)" style={{ width: 240, fontSize: 13, padding: '5px 8px' }} />
              <button className="btn-primary" style={{ fontSize: 12 }} disabled={parseDuration(editTime.value) === null} onClick={saveTime}>OK</button>
              <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setEditTime(null)}>Annuler</button>
              {editTime.value && parseDuration(editTime.value) === null && <span style={{ fontSize: 12, color: '#FCA5A5' }}>Format : 1:20, 1h20 ou 80 (minutes)</span>}
            </div>
          ) : (
            <span title="Cliquer pour corriger le temps du ticket"
              onClick={() => setEditTime({ value: fmtSecs(liveSecs).replace(/:\d\d$/, ''), reason: '' })}
              style={{ fontFamily: 'monospace', fontSize: 26, fontWeight: 700, letterSpacing: 2, cursor: 'pointer', borderBottom: '1px dashed #64748B',
                       color: ticket.open_periods ? '#4ADE80' : '#CBD5E1' }}>
              {fmtSecs(liveSecs)}
            </span>
          )}
          {!editTime && !closed && (ticket.my_running
            ? <button onClick={pauseTimer} style={{ ...btn, background: 'transparent', border: '1px solid #CBD5E1', color: '#CBD5E1' }}>⏸ Pause</button>
            : <button onClick={() => { typingStartDeclinedRef.current = false; askNotificationPermission(); startTimer(false) }} style={{ ...btn, background: '#059669', border: 'none', color: '#fff' }}>▶ Démarrer</button>)}
          {!editTime && !closed && <button onClick={() => setKeepActive(k => !k)}
            title={keepActive ? 'Le chrono continue même si tu quittes ce ticket ou ne touches plus à la souris. Cliquer pour éteindre.'
              : 'Éteint : le chrono se met en pause quand tu quittes ce ticket ou après 2 minutes sans bouger la souris. Allumer pour qu\'il continue sans toi devant l\'écran.'}
            style={{ ...btn, background: keepActive ? '#F59E0B' : 'transparent', color: keepActive ? '#1F2937' : '#CBD5E1',
              border: keepActive ? '1px solid #FCD34D' : '1px solid #64748B',
              boxShadow: keepActive ? '0 0 0 3px rgba(245,158,11,.35), 0 0 14px 4px rgba(245,158,11,.55)' : 'none' }}>
            📌 Garder actif{keepActive ? ' — allumé' : ''}</button>}
          {!editTime && othersRunning > 0 && <span style={{ fontSize: 12, color: '#4ADE80' }}>{othersRunning === 1 ? 'Le chrono d’un autre technicien tourne' : `${othersRunning} autres chronos tournent`}</span>}
          {!editTime && (
            <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', fontSize: 13 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="checkbox" checked={ticket.is_billable} onChange={e => update({ is_billable: e.target.checked })} style={{ accentColor: '#4ADE80' }} />
                Facturable
              </label>
              {ticket.is_billable && (
                <select value={ticket.catalogue_item_id || ''} onChange={e => update({ catalogue_item_id: e.target.value || null })}
                  style={{ fontSize: 13, padding: '4px 8px', borderRadius: 6, minWidth: 180 }}>
                  <option value="">Main d'œuvre (taux horaire)</option>
                  {catalogue.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              )}
              {ticket.support_minutes && (
                <span style={{ color: ticket.support_minutes.remaining_minutes > 0 ? '#86EFAC' : '#FCA5A5' }}
                  title={`Minutes de support incluses avec les services de la facture récurrente, du ${ticket.support_minutes.cycle_start} au ${ticket.support_minutes.last_day}. Prises quand le ticket facturable est facturé.${ticket.support_minutes.shared_with.length > 1 ? ' Partagées avec : ' + ticket.support_minutes.shared_with.map(x => x.name).join(', ') + '.' : ''}`}>
                  Inclus : {ticket.support_minutes.remaining_minutes} min restantes sur {ticket.support_minutes.allowance_minutes}
                </span>)}
              {offers.length > 0 && <span style={{ color: '#86EFAC' }}>Offert : {fmtHM(ticket.offered_seconds)}</span>}
              {ticket.invoiced_seconds > 0 && <span style={{ color: '#94A3B8' }}>Déjà facturé : {fmtHM(ticket.invoiced_seconds)}</span>}
              {ticket.pr_mode && <span style={{ fontWeight: 800, color: '#E9D5FF' }}>RP en cours — ce temps n'est pas facturé</span>}
              {ticket.pr_seconds > 0 && <span onClick={closed ? undefined : editRp} style={{ color: '#D8B4FE', cursor: closed ? 'default' : 'pointer', textDecoration: closed ? 'none' : 'underline dotted' }}
                title={closed ? 'Relations publiques : jamais facturé, montré à 0 $ sur la facture' : 'Relations publiques (jamais facturé, montré à 0 $ sur la facture) — cliquer pour modifier'}>RP : {fmtHM(ticket.pr_seconds)}</span>}
              {!closed && <button onClick={togglePr} title="RP — relations publiques : questions du client, prévente, informations sur les appareils (temps jamais facturé, montré à 0 $ sur la facture, compté pour les statistiques)"
                style={{ ...btn, fontSize: 12, padding: '5px 12px', background: ticket.pr_mode ? '#A855F7' : 'transparent', border: '1px solid #C084FC', color: ticket.pr_mode ? '#fff' : '#D8B4FE', fontWeight: 800 }}>
                {ticket.pr_mode ? 'RP ✓ (arrêter)' : 'RP'}
              </button>}
              {rpMinutes !== null && (
                <div className="modal-overlay">
                  <div className="modal-box" style={{ maxWidth: 440 }}>
                    <div className="modal-title">{rpSet ? 'Modifier le temps RP' : 'Mettre des minutes en RP'}</div>
                    <div style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 10 }}>
                      {rpSet ? `Temps RP total du ticket (actuellement ${fmtHM(ticket.pr_seconds)}). Les minutes retirées du RP redeviennent du temps facturable.`
                        : 'Ces minutes du temps déjà fait ne seront pas facturées : elles paraîtront à 0 $ sur la facture, avec l\'article « Relations publiques (RP) ».'}
                    </div>
                    <div className="form-group">
                      <label>Minutes</label>
                      <input autoFocus type="number" min={rpSet ? 0 : 1} value={rpMinutes} onChange={e => setRpMinutes(e.target.value)}
                        onKeyDown={e => { if (e.key === 'Enter') saveRpMinutes() }} placeholder="18" style={{ width: 120 }} />
                    </div>
                    <div className="modal-actions">
                      <button className="btn-secondary" onClick={() => setRpMinutes(null)}>Annuler</button>
                      <button className="btn-primary" disabled={!(parseInt(rpMinutes, 10) > 0 || (rpSet && parseInt(rpMinutes, 10) === 0))} onClick={saveRpMinutes}>{rpSet ? 'Enregistrer' : 'Mettre en RP'}</button>
                    </div>
                  </div>
                </div>
              )}
              {!closed && <button onClick={() => setShowDonner(true)} style={{ ...btn, fontSize: 12, padding: '5px 12px', background: 'transparent', border: '1px solid #86EFAC', color: '#86EFAC' }}>🎁 Donner du temps</button>}
              <button onClick={() => setShowTimeLog(v => !v)} style={{ ...btn, fontSize: 12, padding: '5px 10px', background: 'transparent', border: '1px solid #475569', color: '#CBD5E1' }}>
                Historique du temps
              </button>
              {/* TASK-006.56 : l'historique de la fiche (qui a fait quoi), à côté de celui du temps */}
              <HistoryButton objectType="tickets" objectId={id} title={ticket.title} compact />
            </div>
          )}
        </div>
        {/* TASK-006.43 : la bande des contacts reste aussi en haut, avec le titre, les boutons et le chrono */}
        {/* Bande compacte (Philippe 2026-11-20 : « la nouvelle boîte prend beaucoup de place ») : qui et quoi à gauche,
            réglages à droite ; numéros du contact en ligne, modifiables (écrits dans SA fiche, jamais copiés) */}
        <div className="tkt-section" style={{ padding: '10px 16px', marginBottom: 10 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px 20px', fontSize: 14 }}>
            <span><EntityLink kind="company" id={ticket.company_id} title={fullTitle(ticket.company_name)}>{shortName(ticket.company_name)}</EntityLink></span>
            <TicketContacts ticket={ticket} onChanged={applyTicket} />
            <span style={{ flex: 1 }} />
            {/* TASK-006.77 (Philippe 2026-12-16) : ici, avec Assigné / Priorité, plus accessible que dans l'en-tête */}
            <button className="btn-secondary" onClick={() => setDocsOpen(true)} style={{ fontSize: 12, padding: '4px 12px' }}
              title="Documents du ticket, puis ceux de la compagnie">📎 Documents{docs.ticket.length ? ` (${docs.ticket.length})` : ''}</button>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--c-muted)', fontSize: 13 }}>Assigné
              <select className="tkt-select-inline" value={ticket.assigned_to_id || ''} onChange={e => update({ assigned_to_id: e.target.value || null })}>
                <option value="">— Personne —</option>
                {ticket.assigned_to_id && !users.some(u => u.id === ticket.assigned_to_id) && <option value={ticket.assigned_to_id}>{ticket.assigned_name}</option>}
                {users.map(u => <option key={u.id} value={u.id}>{u.full_name}</option>)}
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--c-muted)', fontSize: 13 }}>Priorité
              <select className="tkt-select-inline" value={ticket.priority} onChange={e => update({ priority: e.target.value })}>
                <option value="faible">Faible</option>
                <option value="normal">Normal</option>
                <option value="urgent">Urgent</option>
                <option value="critique">Critique</option>
              </select>
            </label>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '6px 20px', fontSize: 13, marginTop: 8 }}>
            <PhoneLine ticket={ticket} onSaved={reloadTicket} />
            <span style={{ flex: 1 }} />
            <span style={{ color: 'var(--c-muted)' }}>Créé le <strong style={{ color: 'var(--c-text)' }}>{new Date(ticket.created_at).toLocaleDateString('fr-CA')}</strong></span>
            {ticket.closed_at && <span style={{ color: 'var(--c-muted)' }}>Fermé le <strong style={{ color: 'var(--c-text)' }}>{new Date(ticket.closed_at).toLocaleDateString('fr-CA')}</strong></span>}
            {ticket.invoice_id && <a href={`/invoices/${ticket.invoice_id}`} style={{ color: '#0891B2', fontWeight: 600 }}>Voir la facture →</a>}
            <span style={{ color: 'var(--c-muted)' }}>Résumé ouvert{' '}
              {ticket.last_opened_at
                ? <span style={{ cursor: 'pointer', color: 'var(--c-text-2)' }} onClick={toggleOpens} title="Cliquer pour voir l'historique complet">
                    👁 {fmtWhen(ticket.last_opened_at)}{ticket.open_count > 1 ? ` (×${ticket.open_count})` : ''}
                  </span>
                : <span style={{ color: 'var(--c-faint)' }}>jamais</span>}
            </span>
          </div>
            {showOpens && (
            <div style={{ marginTop: 4, marginBottom: 8, fontSize: 12, color: 'var(--c-muted)', background: 'var(--c-surface-2)', borderRadius: 6, padding: '8px 12px' }}>
              {opensLoading ? 'Chargement...' : opens.length === 0 ? 'Aucune ouverture enregistrée.' : (
                <ul style={{ margin: 0, paddingLeft: 16 }}>{opens.map((o, i) => <li key={i}>{fmtWhen(o.opened_at)}</li>)}</ul>
              )}
            </div>
          )}
            {!ticket.contact_email && ticket.contact_name && (
              <div style={{ marginTop: 12, fontSize: 12 }}>
                {editingContactEmail ? (
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    <input type="email" autoFocus value={contactEmailDraft} onChange={e => setContactEmailDraft(e.target.value)}
                      onKeyDown={e => { if (e.key === 'Enter') saveContactEmail(); if (e.key === 'Escape') setEditingContactEmail(false) }}
                      placeholder="courriel@exemple.com" style={{ fontSize: 12, padding: '4px 8px', flex: 1 }} />
                    <button className="ifield-ok" onClick={saveContactEmail} disabled={savingContactEmail}>✓</button>
                    <button className="ifield-x" onClick={() => setEditingContactEmail(false)}>✕</button>
                  </div>
                ) : (
                  <span style={{ color: 'var(--c-faint)', cursor: 'pointer' }} onClick={() => { setContactEmailDraft(''); setEditingContactEmail(true) }}>
                    Contact sans courriel — notifications désactivées (cliquer pour ajouter)
                  </span>
                )}
              </div>
            )}
        </div>
      </div>

      {showTimeLog && (
        <div className="tkt-section" style={{ marginBottom: 16, fontSize: 13 }}>
          {ticket.periods.length === 0 && corrections.length === 0 && offers.length === 0 && rpAdjs.length === 0 && <div style={{ color: 'var(--c-faint)' }}>Aucun temps encore.</div>}
          {[...ticket.periods.map(x => ({ at: x.started_at, type: 'p', x })), ...ticket.adjustments.map(x => ({ at: x.created_at, type: 'a', x }))]
            .sort((a, b) => a.at.localeCompare(b.at)).map(({ type, x }) => (
              <div key={x.id} style={{ display: 'flex', gap: 12, padding: '4px 0', borderBottom: '1px solid var(--c-surface-3)', alignItems: 'center' }}>
                <span style={{ color: 'var(--c-muted)', minWidth: 130 }}>{fmtWhen(type === 'p' ? x.started_at : x.created_at)}</span>
                {type === 'p'
                  ? <span>{x.kind === 'pr' && <strong style={{ color: '#A855F7' }}>RP · </strong>}Chrono {x.user_name ? `de ${x.user_name}` : ''} : {x.ended_at
                      ? <>jusqu'à {new Date(x.ended_at).toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit' })} ({fmtHM((new Date(x.ended_at) - new Date(x.started_at)) / 1000)}, {STOP_LABELS[x.stop_source] || x.stop_source})</>
                      : <strong style={{ color: '#059669' }}>en cours</strong>}</span>
                  : x.kind === 'correction'
                    ? <span>Temps corrigé par {x.user_name || '—'} : {fmtHM(x.before_seconds)} → <strong>{fmtHM(x.after_seconds)}</strong>{x.reason ? ` — ${x.reason}` : ''}</span>
                    : x.kind === 'pr'
                    ? <span><strong style={{ color: '#A855F7' }}>RP · </strong>{x.reason === 'temps RP modifié' ? <>Temps RP modifié par {x.user_name || '—'} : {fmtHM(x.before_seconds)} → <strong>{fmtHM(x.after_seconds)}</strong></> : <>Mis en RP par {x.user_name || '—'} : <strong>{fmtHM(x.delta_seconds)}</strong></>}
                        {!closed && <button className="inv-del-btn" style={{ marginLeft: 8 }} title="Retirer ces minutes RP (elles redeviennent facturables)" onClick={() => cancelOffer(x.id, 'Retirer ces minutes RP ? Elles redeviennent facturables.')}>✕</button>}</span>
                    : <span>Temps offert par {x.user_name || '—'} : <strong>{fmtHM(x.delta_seconds)}</strong>{x.reason ? ` — ${x.reason}` : ''}
                        {!closed && <button className="inv-del-btn" style={{ marginLeft: 8 }} title="Retirer ce temps offert" onClick={() => cancelOffer(x.id)}>✕</button>}</span>}
              </div>
            ))}
        </div>
      )}


      {/* Philippe 2026-12-16 : une seule bande horizontale -- Rendez-vous, Enregistrements et l'option des documents */}
      <div className="tkt-section" style={{ padding: '10px 16px', display: 'flex', flexWrap: 'wrap', alignItems: 'flex-start', gap: '10px 32px' }}>
        <div style={{ flex: '1 1 420px', minWidth: 0 }}><TicketRdvs ticket={ticket} onChanged={reloadTicket} bare /></div>
        <div style={{ flex: '1 1 360px', minWidth: 0 }}><ConversationsSection ticketId={id} compact /></div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13, color: 'var(--c-muted)', cursor: 'pointer', whiteSpace: 'nowrap', paddingTop: 3 }}
          title="Décoché : seulement le nom des documents, toujours cliquable">
          <input type="checkbox" checked={docsInline} onChange={e => setDocsInline(e.target.checked)} /> Voir les documents dans les messages
        </label>
      </div>

      <TicketTachesSection ticketId={id} onNewTask={() => setShowTaskModal(true)} refreshKey={taskRefreshKey} />

      {/* ── La conversation ── */}
      <div className="tkt-entries-section" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {ticket.description && withAside('desc', <MessageBubble m={{ id: 'desc', author_kind: 'demande', body: ticket.description, created_at: ticket.created_at, attachments: [] }} readOnly />)}
        <MailFiles ticketId={id} show={docsInline} files={docs.ticket.filter(f => f.kind === 'mail' && !f.message_id)} />
        {ticket.messages.map(m => <Fragment key={m.id}>{withAside(m.id,
          <MessageBubble key={m.id} m={m} readOnly={closed}
            onDeleteAttachment={deleteAttachment} onSplit={m.author_kind === 'client' ? () => splitToNewTicket(m.id) : null}
            onAskZeko={!closed && !zekoLive && m.author_kind === 'tech' && m.id === ticket.messages[ticket.messages.length - 1]?.id ? askZeko : null} />
        )}<MailFiles ticketId={id} show={docsInline} files={docs.ticket.filter(f => f.kind === 'mail' && f.message_id === m.id)} /></Fragment>)}
        {!ticket.description && ticket.messages.length === 0 && <div style={{ color: 'var(--c-faint)', fontSize: 13 }}>Aucun message.</div>}
        {zekoLive && withAside('live',
          <div style={{ alignSelf: 'stretch', marginLeft: '4ch', minWidth: 260, background: 'var(--c-surface)', border: '1px solid var(--brand)', borderRadius: 10, padding: '8px 12px' }}>
            {zekoLive.steps.map((st, i) => <div key={i} style={{ fontSize: 11, color: 'var(--c-faint)' }}>Zéko {st}…</div>)}
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, color: 'var(--c-muted)', marginBottom: 4 }}>
              <strong style={{ color: 'var(--brand)' }}>Zéko</strong>
              {!zekoLive.error && <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 6px', marginLeft: 'auto' }} onClick={() => zekoAbortRef.current?.abort()}>Arrêter</button>}
              {zekoLive.error && <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 6px', marginLeft: 'auto' }} onClick={() => setZekoLive(null)}>OK</button>}
            </div>
            {zekoLive.error ? <div style={{ color: '#DC2626', fontSize: 13 }}>{zekoLive.error}</div>
              : zekoLive.text ? <div style={{ fontSize: 14, lineHeight: 1.5 }}><ZekoText text={zekoLive.text} /></div>
              : <ZekoThinking live={zekoLive} />}
          </div>
        )}

        {asideAt === null && (
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end', marginTop: 6 }}>
            {sumMsg && <span style={{ fontSize: 13, color: sumMsg.includes('✓') ? '#059669' : '#DC2626' }}>{sumMsg}</span>}
            {actionButtons}
          </div>
        )}
        {pendingBanner}
        {!closed && (
          <div onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); addFiles(e.dataTransfer.files) }}
            style={{ border: '1px solid var(--c-border-strong)', borderRadius: 10, padding: 10, marginTop: 6, background: 'var(--c-surface)' }}>
            {/* Philippe 2026-11-17 : les fichiers en haut de la boîte, le texte (avec leurs repères) en dessous */}
            {files.length > 0 && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', margin: '0 0 8px' }}>
                {files.map((f, i) => (
                  <div key={i} style={{ position: 'relative' }}>
                    {/* Philippe 2026-12-16 : l'image à une taille lisible, pas une miniature ; clic = pleine grandeur */}
                    {f.url ? <img src={f.url} alt="" title="Cliquer pour voir en pleine grandeur" onClick={() => window.open(f.url, '_blank', 'noopener')}
                        style={{ maxHeight: 320, maxWidth: 560, borderRadius: 6, border: '1px solid var(--c-border)', cursor: 'zoom-in', display: 'block' }} />
                           : <div style={{ height: 80, padding: '0 10px', display: 'flex', alignItems: 'center', border: '1px solid var(--c-border)', borderRadius: 6, fontSize: 12 }}>{f.file.name}</div>}
                    <button onClick={() => removeFile(i)} title="Retirer" style={{ position: 'absolute', top: -6, right: -6, width: 20, height: 20, borderRadius: 10, border: 'none', background: '#DC2626', color: '#fff', cursor: 'pointer', fontSize: 11 }}>✕</button>
                  </div>
                ))}
              </div>
            )}
            <textarea ref={draftBox} rows={8} value={draft} onSelect={e => { caretRef.current = e.target.selectionStart }} onChange={e => onDraftChange(e.target.value)} onPaste={onPaste}
              onKeyDown={e => { if (isSendKey(e, enterSends)) { e.preventDefault(); if (!zekoBusy) sendMessage() } }}
              placeholder="Écrivez librement… (photo, image, fichier ou capture collée avec Ctrl+V : placé où est le curseur). Commence par « Z » pour que Zéko réponde (ce message ne sera pas montré au client)."
              style={{ width: '100%', height: draftHeight || undefined, border: 'none', outline: 'none', fontSize: 14, resize: 'vertical', boxSizing: 'border-box', lineHeight: 1.5, background: 'transparent', color: 'var(--c-text)' }} />
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              {/* Cellulaire (Philippe, 2026-10-21) : « Photo » ouvre directement l'appareil photo ; « Image » choisit
                  dans la galerie ou les fichiers. Sur ordinateur, « Photo » ouvre simplement le choix de fichier. */}
              <label className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px', cursor: 'pointer' }}>
                📷 Photo
                <input type="file" accept="image/*" capture="environment" style={{ display: 'none' }} onChange={e => { addFiles(e.target.files); e.target.value = '' }} />
              </label>
              <label className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px', cursor: 'pointer' }}>
                📎 Image
                <input type="file" multiple accept="image/*,application/pdf,.txt,.log" style={{ display: 'none' }} onChange={e => { addFiles(e.target.files); e.target.value = '' }} />
              </label>
              <EnterToggle value={enterSends} onChange={setEnterSends} />
              <button className="btn-primary" onClick={sendMessage} disabled={sending || zekoBusy || (!draft.trim() && !files.length)}
                title={zekoBusy ? 'Zéko réfléchit — vous pourrez envoyer quand il aura fini' : undefined}
                style={{ marginLeft: 'auto', fontSize: 13, ...(zekoBusy ? BUSY_RING : {}) }}>
                {sending ? '...' : 'Envoyer'}
              </button>
            </div>
          </div>
        )}
      </div>

      {docsOpen && <DocumentsModal ticketId={id} companyId={ticket.company_id} docs={docs} onClose={() => setDocsOpen(false)} />}
      {idlePause && (
        <div className="modal-overlay" style={{ zIndex: 3000 }}>
          <div className="modal-box" style={{ maxWidth: 520 }}>
            {(() => {
              const idleS = Math.max(0, (Date.now() - idlePause.getTime()) / 1000), d = fmtHM(idleS)
              return (<>
                <h3 className="modal-title">⏸ Aucune activité depuis {d}</h3>
                <p style={{ marginTop: 0 }}>Le chrono était à <b>{fmtHM(liveSecs - idleS)}</b> quand tu as arrêté.<br />Garder ces {d} dans le chrono ?</p>
                <p style={{ fontSize: 13, color: 'var(--c-muted)' }}>Pour qu'il ne demande pas quand tu n'es pas devant l'écran (travail chez le client, appel…), allume « 📌 Garder actif » à côté du chrono.</p>
                <div className="modal-actions">
                  <button className="btn-secondary" onClick={() => idleAnswer(true)}>Non, enlever les {d}</button>
                  <button className="btn-primary" onClick={() => idleAnswer(false)}>Oui, garder les {d}</button>
                </div>
              </>)
            })()}
          </div>
        </div>
      )}
      {startAsk && (
        <div className="modal-overlay">
          <div className="modal-box" style={{ width: 520 }}>
            <h3 className="modal-title">{startAsk.others.length === 1 ? 'Un autre ticket est déjà actif' : 'D’autres tickets sont déjà actifs'}</h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 14, margin: '4px 0 8px' }}>
              {startAsk.others.map(o => (
                <div key={o.ticket_id}><strong>{o.number}</strong> — {o.company_name} · {o.title} <span style={{ color: 'var(--c-muted)' }}>({fmtHM(o.worked_seconds)})</span></div>
              ))}
            </div>
            <div style={{ fontSize: 14, color: 'var(--c-text-2)' }}>Que voulez-vous faire ?</div>
            <div className="modal-actions" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <button className="btn-primary" onClick={() => answerStart('pause')}>{startAsk.others.length === 1 ? `Mettre ${startAsk.others[0].number} en pause` : 'Les mettre en pause'} et démarrer celui-ci</button>
              <button className="btn-secondary" onClick={() => answerStart('keep')}>{startAsk.others.length === 1 ? `Laisser ${startAsk.others[0].number} tourner` : 'Les laisser tourner'} et démarrer celui-ci</button>
              <button className="btn-secondary" onClick={() => answerStart('cancel')}>Annuler</button>
            </div>
          </div>
        </div>
      )}

      {showDonner && <DonnerDuTempsModal onClose={() => setShowDonner(false)} onSave={donnerTemps} />}
      {showInvPreview && <InvoicePreviewModal ticketId={id} closed={closed} lines={ticket.extra_lines || []} onChanged={applyTicket} onClose={() => setShowInvPreview(false)} />}
      {showPreview && <ClientPreviewModal ticketId={id} defaultKind={closed ? 'ferme' : 'suivi'} messages={ticket.messages} onChanged={applyTicket} onClose={() => setShowPreview(false)} />}
      {showAssist && <AssistModal ticketId={id} companyName={ticket.company_name} onClose={() => setShowAssist(false)} />}
      {showTaskModal && (
        <NewTaskModal
          prefillTicket={{ id: ticket.id, label: ticket.title }}
          prefillCompany={ticket.company_id ? { id: ticket.company_id, label: ticket.company_name } : null}
          prefillContact={ticket.contact_id ? { id: ticket.contact_id, label: ticket.contact_name } : null}
          onClose={() => setShowTaskModal(false)}
          onCreated={() => { setShowTaskModal(false); setTaskRefreshKey(k => k + 1) }}
        />
      )}
      {showMissingEmailModal && (
        <div className="modal-overlay">
          <div className="modal-box" onClick={e => e.stopPropagation()}>
            <h3 className="modal-title">Pas de courriel</h3>
            <p style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 12 }}>Ce contact n'a pas de courriel enregistré — impossible d'envoyer le résumé.</p>
            <div className="form-group">
              <label>Courriel du contact</label>
              <input type="email" autoFocus value={contactEmailDraft} onChange={e => setContactEmailDraft(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') saveContactEmailAndSend() }} placeholder="courriel@exemple.com" />
            </div>
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setShowMissingEmailModal(false)}>Me le rappeler plus tard</button>
              <button className="btn-primary" onClick={saveContactEmailAndSend} disabled={savingContactEmail || !contactEmailDraft.trim()}>{savingContactEmail ? '...' : 'Enregistrer et envoyer'}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

// Les fichiers demandent le jeton : lus en blob puis montrés par une adresse locale
function AttachmentView({ a, onZoom, onDelete }) {
  const [url, setUrl] = useState(null)
  useEffect(() => {
    let u
    api.get(`/v1/tickets/attachments/${a.id}/file`, { responseType: 'blob' }).then(r => { u = URL.createObjectURL(r.data); setUrl(u) }).catch(() => {})
    return () => u && URL.revokeObjectURL(u)
  }, [a.id])
  const isImg = a.media_type.startsWith('image/')
  return (
    <div style={{ position: 'relative' }}>
      {!url ? <div style={{ width: 160, height: 100, border: '1px solid var(--c-border)', borderRadius: 6 }} />
        : isImg ? <img src={url} alt={a.original_name || ''} onClick={() => onZoom(url)} style={{ maxHeight: 180, maxWidth: 320, borderRadius: 6, border: '1px solid var(--c-border)', cursor: 'zoom-in', display: 'block' }} />
        : <a href={url} target="_blank" rel="noreferrer" download={a.original_name || undefined} style={{ fontSize: 13 }}>📄 {a.original_name || 'Fichier'}</a>}
      {onDelete && <button onClick={() => onDelete(a.id)} title="Supprimer l'image" style={{ position: 'absolute', top: -6, right: -6, width: 20, height: 20, borderRadius: 10, border: 'none', background: '#DC2626', color: '#fff', cursor: 'pointer', fontSize: 11 }}>✕</button>}
    </div>
  )
}

// TASK-006.37 (2026-11-23) : aperçu du courriel au client, rendu par le serveur avec le même gabarit que l'envoi.
// Rien n'est envoyé ; seul « Fermer » ferme la fenêtre.
// TASK-006.47 (Philippe 2026-12-01 : « aperçu de la facture qui me permettrait, comme l'aperçu du client, d'ajouter du
// temps en cadeau de façon plus éclairée ») : la facture que la fermeture créerait maintenant (GET invoice-preview, rien
// n'est enregistré) ; le cadeau envisagé se voit tout de suite sur le montant, puis « Offrir ce temps » le donne.
function InvoicePreviewModal({ ticketId, closed, lines, onChanged, onClose }) {
  const [version, setVersion] = useState(0)      // TASK-006.62 : l'aperçu se refait après un article ajouté / changé
  const [gift, setGift] = useState('')
  const [reason, setReason] = useState('')
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const giftSecs = gift.trim() ? parseDuration(gift) : 0
  useEffect(() => {
    if (giftSecs === null) return
    let live = true
    const h = setTimeout(() => api.get(`/v1/tickets/${ticketId}/invoice-preview`, { params: { offer_seconds: giftSecs } })
      .then(r => { if (live) { setData(r.data); setError(null) } })
      .catch(e => { if (live) setError(e.response?.data?.detail || 'Aperçu impossible') }), 250)
    return () => { live = false; clearTimeout(h) }
  }, [ticketId, giftSecs, version])
  async function give() {
    if (!giftSecs) return
    setBusy(true)
    try {
      const r = await api.post(`/v1/tickets/${ticketId}/time/offer`, { seconds: giftSecs, reason: reason.trim() || null })
      onChanged(r.data); setGift(''); setReason('')
    } catch (e) { setError(e.response?.data?.detail || 'Erreur') } finally { setBusy(false) }
  }
  const money = v => `${Number(v || 0).toFixed(2).replace('.', ',')} $`
  const row = (label, value, opts = {}) => (
    <div style={{ display: 'flex', justifyContent: 'space-between', padding: '5px 0', borderBottom: '1px solid var(--c-surface-3)', fontSize: 13, ...opts.style }}>
      <span style={{ color: opts.muted ? 'var(--c-muted)' : 'var(--c-text)' }}>{label}</span><span style={{ fontWeight: opts.bold ? 700 : 500 }}>{value}</span>
    </div>
  )
  const inc = data?.included
  const maxGift = data ? Math.max(0, data.to_bill_seconds + (data.offer_seconds || 0) - (inc?.took_seconds || 0)) : 0
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 'min(1400px, 96vw)', maxWidth: 'none', maxHeight: '94vh', overflowY: 'auto' }} onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Aperçu de la facture</h3>
        <div style={{ fontSize: 12, color: 'var(--c-muted)', marginBottom: 12 }}>
          {closed ? 'La facture du nouveau temps, telle que le client la recevrait.' : 'La facture telle que le client la recevra avec « ✓ Fermer » — rien n\'est facturé ici.'}
        </div>
        {error && <div style={{ color: '#DC2626', fontSize: 13, marginBottom: 8 }}>{error}</div>}
        {!data ? <div className="loading">Chargement...</div> : (
          <div style={{ display: 'flex', gap: 20, alignItems: 'flex-start', flexWrap: 'wrap' }}>
            <div style={{ flex: '1 1 640px', minWidth: 0 }}>
              {data.html ? <DocumentView html={data.html} /> : (
                <div style={{ fontSize: 14, fontWeight: 600, padding: 16, background: 'var(--c-surface-2)', borderRadius: 8 }}>
                  {!data.is_billable ? 'Ticket non facturable et aucun article : la fermeture ne crée aucune facture.' : 'Aucun nouveau temps ni article : la fermeture ne crée aucune facture.'}
                </div>
              )}
            </div>
            <div style={{ flex: '0 1 400px', minWidth: 300 }}>
            <TicketArticles ticketId={ticketId} lines={lines} closed={closed} onChanged={t => { onChanged(t); setVersion(v => v + 1) }} />
            <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--c-muted)', textTransform: 'uppercase', margin: '4px 0' }}>Détail du calcul</div>
            {row('Temps du ticket', fmtHM(data.worked_seconds))}
            {data.offered_seconds > 0 && row('− Temps déjà offert', fmtHM(data.offered_seconds), { muted: true })}
            {data.invoiced_seconds > 0 && row('− Déjà facturé', fmtHM(data.invoiced_seconds), { muted: true })}
            {data.offer_seconds > 0 && row('− Cadeau envisagé', fmtHM(data.offer_seconds), { style: { color: '#059669' } })}
            {inc && row(`− Minutes incluses avec les services (${inc.remaining_minutes} min restantes sur ${inc.allowance_minutes}, jusqu'au ${inc.last_day}${inc.shared_with.length > 1 ? ', partagées' : ''})`, fmtHM(inc.took_seconds), { muted: true })}
            {row(data.is_billable ? 'Temps chargé après minutes incluses et cadeau' : 'Temps à facturer (ticket non facturable)', fmtHM(Math.max(0, data.to_bill_seconds - (inc?.took_seconds || 0))), { bold: true })}
            {data.is_billable && (
              <div style={{ marginTop: 16, padding: 12, border: '1px solid #86EFAC', borderRadius: 8 }}>
                <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 8 }}>🎁 Temps en cadeau</div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  <input value={gift} onChange={e => setGift(e.target.value)} placeholder="15 ou 0:30" style={{ width: 100 }} />
                  <input value={reason} onChange={e => setReason(e.target.value)} placeholder="Raison (facultatif)" style={{ flex: 1, minWidth: 160 }} />
                  {maxGift > 0 && <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => setGift(String(Math.ceil(maxGift / 60)))}>Tout offrir ({Math.ceil(maxGift / 60)} min)</button>}
                </div>
                {giftSecs === null && <div style={{ fontSize: 12, color: '#DC2626', marginTop: 6 }}>Format : 15, 1:20 ou 1h20</div>}
                <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 6 }}>La facture à gauche tient déjà compte du cadeau tapé ; il n'est donné qu'avec « Offrir ce temps ».</div>
              </div>
            )}
            </div>
          </div>
        )}
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Fermer</button>
          {data?.is_billable && <button className="btn-primary" disabled={busy || !giftSecs} onClick={give}>{busy ? '...' : 'Offrir ce temps'}</button>}
        </div>
      </div>
    </div>
  )
}

// TASK-006.62 (Philippe 2026-12-15 : « que je puisse aussi indiquer où inscrire d'autres affaires … des droits d'auteur de
// parole ») : articles ajoutés au ticket (catalogue ou libre) ; ils entrent sur la facture à la fermeture, avec le temps.
function TicketArticles({ ticketId, lines, closed, onChanged }) {
  const [catalogue, setCatalogue] = useState(null)
  const [form, setForm] = useState(null)        // { id?, choice, name, description, qty, unit_price }
  const [busy, setBusy] = useState(false)
  const pending = lines.filter(l => !l.invoice_id)
  const done = lines.filter(l => l.invoice_id)
  const money = v => `${Number(v || 0).toFixed(2).replace('.', ',')} $`
  function open(l) {
    if (!catalogue) api.get('/v1/catalogue').then(r => setCatalogue(r.data.filter(i => i.is_active))).catch(() => setCatalogue([]))
    setForm(l ? { id: l.id, choice: l.catalogue_item_id ? { id: l.catalogue_item_id, label: l.name } : null, name: l.name, description: l.description || '', qty: String(l.qty), unit_price: String(l.unit_price) }
              : { choice: null, name: '', description: '', qty: '1', unit_price: '0' })
  }
  function pick(c) {
    const it = c && (catalogue || []).find(i => i.id === c.id)
    setForm(f => ({ ...f, choice: c, ...(it ? { name: it.name, description: it.description || '', unit_price: String(it.price ?? 0) } : {}) }))
  }
  const num = v => parseFloat(String(v).replace(',', '.'))
  const ok = form && form.name.trim() && num(form.qty) > 0 && !isNaN(num(form.unit_price))
  async function save() {
    if (!ok) return
    setBusy(true)
    const body = { catalogue_item_id: form.choice?.id || null, name: form.name.trim(), description: form.description.trim() || null, qty: num(form.qty), unit_price: num(form.unit_price) }
    try {
      const r = form.id ? await api.put(`/v1/tickets/${ticketId}/lines/${form.id}`, body) : await api.post(`/v1/tickets/${ticketId}/lines`, body)
      onChanged(r.data); setForm(null)
    } catch (e) { showAlert(e.response?.data?.detail || 'Erreur') } finally { setBusy(false) }
  }
  async function remove(l) {
    if (!await askConfirm(`Retirer « ${l.name} » du ticket ?`)) return
    try { onChanged((await api.delete(`/v1/tickets/${ticketId}/lines/${l.id}`)).data) } catch (e) { showAlert(e.response?.data?.detail || 'Erreur') }
  }
  return (
    <div style={{ marginBottom: 16, padding: 12, border: '1px solid var(--c-border, #334155)', borderRadius: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
        <div style={{ fontWeight: 700, fontSize: 13 }}>Articles sur la facture</div>
        {!form && <button className="btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }} onClick={() => open(null)}>+ Article</button>}
      </div>
      {pending.length === 0 && !form && <div style={{ fontSize: 12, color: 'var(--c-muted)' }}>Aucun article. « + Article » : un article du catalogue (ex. enregistrement de voix) ou un article libre, ajouté à la facture avec le temps.</div>}
      {pending.map(l => (
        <div key={l.id} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '5px 0', borderBottom: '1px solid var(--c-surface-3)', fontSize: 13 }}>
          <span style={{ flex: 1, minWidth: 0 }}>{l.name}<span style={{ color: 'var(--c-muted)' }}> · {l.qty} × {money(l.unit_price)}</span></span>
          <strong style={{ whiteSpace: 'nowrap' }}>{money(l.qty * l.unit_price)}</strong>
          <button className="btn-secondary" style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => open(l)}>Modifier</button>
          <button className="inv-del-btn" title="Retirer cet article" onClick={() => remove(l)}>✕</button>
        </div>
      ))}
      {done.length > 0 && <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 6 }}>Déjà facturés : {done.map(l => l.name).join(', ')} (à changer dans la facture).</div>}
      {form && (
        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <Autocomplete items={(catalogue || []).map(i => ({ id: i.id, label: i.name }))} value={form.choice} onSelect={pick}
            placeholder={catalogue ? 'Article du catalogue (ou laisse vide pour un article libre)…' : 'Chargement…'} openOnFocus autoFocus />
          <input value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="Nom sur la facture" />
          <textarea value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} placeholder="Description (facultatif)" rows={3} />
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <label style={{ fontSize: 12 }}>Quantité <input value={form.qty} onChange={e => setForm({ ...form, qty: e.target.value })} style={{ width: 80 }} /></label>
            <label style={{ fontSize: 12 }}>Prix <input value={form.unit_price} onChange={e => setForm({ ...form, unit_price: e.target.value })} style={{ width: 90 }} /> $</label>
            <strong style={{ marginLeft: 'auto', fontSize: 13 }}>{ok ? money(num(form.qty) * num(form.unit_price)) : '—'}</strong>
          </div>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <button className="btn-secondary" onClick={() => setForm(null)}>Annuler</button>
            <button className="btn-primary" disabled={!ok || busy} onClick={save}>{busy ? '...' : form.id ? 'Enregistrer' : 'Ajouter'}</button>
          </div>
        </div>
      )}
      {closed && <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 6 }}>Ticket fermé : les articles ajoutés iront sur la prochaine facture du ticket.</div>}
    </div>
  )
}

const PREVIEW_KINDS = [['suivi', 'Suivi'], ['attente', 'En attente'], ['ferme', 'Fermé']]
function ClientPreviewModal({ ticketId, defaultKind, messages, onChanged, onClose }) {
  const [kind, setKind] = useState(defaultKind)
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [version, setVersion] = useState(0)      // TASK-006.40 : l'aperçu se refait après une correction
  // TASK-006.41 (Philippe 2026-11-25) : après une correction, le courriel revient où on était (pas au début)
  const scrollRef = useRef(0)
  useEffect(() => { setData(null); scrollRef.current = 0 }, [kind])      // autre type de courriel : depuis le haut
  useEffect(() => {
    let live = true
    setError(null)
    api.get(`/v1/tickets/${ticketId}/client-preview`, { params: { kind } })
      .then(r => { if (live) setData(r.data) })
      .catch(e => { if (live) setError(e.response?.data?.detail || 'Aperçu impossible') })
    return () => { live = false }
  }, [ticketId, kind, version])
  const mine = messages.filter(m => m.author_kind === 'tech' && m.body.trim())
  // TASK-006.41 (Philippe 2026-11-25) : clic sur un message dans le courriel -> ce message est amené et surligné à droite
  const [picked, setPicked] = useState(null)
  const cardRefs = useRef({})
  const hookFrame = e => {
    const doc = e.target.contentDocument
    if (!doc) return
    const win = e.target.contentWindow
    win.scrollTo(0, scrollRef.current)
    win.addEventListener('scroll', () => { scrollRef.current = win.scrollY })
    const st = doc.createElement('style')
    st.textContent = '[data-msg]{cursor:pointer;border-radius:3px}[data-msg]:hover{background:#FEF3C7}'
    doc.head.appendChild(st)
    doc.addEventListener('click', ev => {
      const el = ev.target.closest && ev.target.closest('[data-msg]')
      if (!el) return
      const id = el.getAttribute('data-msg')
      setPicked(id)
      cardRefs.current[id]?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
  }
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: '94vw', maxWidth: 1500, height: '88vh', display: 'flex', flexDirection: 'column', boxSizing: 'border-box' }}>
        <h3 className="modal-title" style={{ marginBottom: 6 }}>Aperçu du courriel au client</h3>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
          {PREVIEW_KINDS.map(([k, label]) => (
            <button key={k} className={k === kind ? 'btn-primary' : 'btn-secondary'} style={{ fontSize: 12 }} onClick={() => setKind(k)}>{label}</button>
          ))}
        </div>
        {data && <div style={{ fontSize: 13, color: 'var(--c-text-2)', marginBottom: 6, lineHeight: 1.5 }}>
          <div><strong>À :</strong> {data.to || <span style={{ color: '#DC2626' }}>aucun courriel pour ce contact</span>}{data.cc?.length > 0 && <> · <strong>Cc :</strong> {data.cc.join(', ')}</>}</div>
          <div><strong>Objet :</strong> {data.subject}</div>
        </div>}
        <div style={{ flex: 1, minHeight: 0, display: 'flex', gap: 12 }}>
          <div style={{ flex: 1, minWidth: 0, border: '1px solid var(--c-border)', borderRadius: 6, overflow: 'hidden', background: '#f5f7fa' }}>
            {error ? <div style={{ padding: 16, color: '#DC2626' }}>{error}</div>
              : !data ? <div style={{ padding: 16, color: 'var(--c-muted)' }}>Chargement…</div>
              : <iframe title="Aperçu du courriel" srcDoc={data.html} sandbox="allow-same-origin" onLoad={hookFrame} style={{ width: '100%', height: '100%', border: 'none', display: 'block' }} />}
          </div>
          {/* TASK-006.40 (Philippe 2026-11-24) : corriger ce que le client lit de chacun de mes messages ; ses corrections
              servent d'exemples à Zéko pour les prochains */}
          <div style={{ width: 420, flexShrink: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--c-text-2)' }}>Tes messages : ce que le client lit</div>
            {mine.length === 0 && <div style={{ fontSize: 13, color: 'var(--c-muted)' }}>Aucun message.</div>}
            {mine.map(m => <PreviewMessageEdit key={m.id} m={m} ticketId={ticketId}
              picked={picked === m.id} cardRef={el => { cardRefs.current[m.id] = el }}
              onSaved={t => { onChanged(t); setVersion(v => v + 1) }} />)}
          </div>
        </div>
        <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 6 }}>Rien n'est envoyé. C'est le courriel tel qu'il partirait maintenant ; un texte encore dans la boîte d'écriture n'y est pas.</div>
        <div className="modal-actions"><button className="btn-secondary" onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  )
}

function PreviewMessageEdit({ m, ticketId, onSaved, picked, cardRef }) {
  const shown = m.client_text_state === 'pret' ? (m.client_text || '') : ''
  const [edit, setEdit] = useState(null)
  const [err, setErr] = useState('')
  const save = (text = edit) => {
    setErr('')
    api.put(`/v1/tickets/${ticketId}/messages/${m.id}/client-text`, { text })
      .then(r => { setEdit(null); onSaved(r.data) })
      .catch(e => setErr(e.response?.data?.detail || 'Pas enregistré'))
  }
  return (
    <div ref={cardRef} style={{ border: picked ? '2px solid #F59E0B' : '1px solid var(--c-border)', background: picked ? 'var(--c-tint-amber)' : undefined, borderRadius: 6, padding: picked ? 7 : 8, fontSize: 13 }}>
      <div style={{ fontSize: 11, color: 'var(--c-muted)', marginBottom: 4 }}>{fmtWhen(m.created_at)} · ta note : <span style={{ whiteSpace: 'pre-wrap' }}>{m.body.length > 160 ? m.body.slice(0, 160) + '…' : m.body}</span></div>
      {edit === null ? (<>
        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
          <div style={{ flex: 1, whiteSpace: 'pre-wrap', color: m.client_text_state === 'pret' ? 'var(--c-text)' : 'var(--c-muted)' }}>
            {m.client_text_state === 'pret' ? shown
              : m.client_text_state === 'vide' ? 'Pas montré au client'
              : m.client_text_state === 'a_faire' ? '⏳ Zéko ne l’a pas encore réécrit'
              : '⚠ Zéko n’a pas pu le réécrire'}
          </div>
          {m.client_text_state !== 'a_faire' && <button className="btn-secondary" style={{ fontSize: 11, padding: '2px 8px', flexShrink: 0 }} onClick={() => setEdit(shown)}>✎ Corriger</button>}
          {/* TASK-006.41 (Philippe 2026-11-25) : un message à Zéko repris comme s'il était au client -> retiré en un clic
              (texte vide = pas montré au client ; « Corriger » permet de le remettre) */}
          {m.client_text_state !== 'vide' && <button className="btn-secondary" style={{ fontSize: 11, padding: '2px 8px', flexShrink: 0, color: '#DC2626' }}
            title="Ne pas montrer ce message au client" onClick={() => save('')}>🗑 Retirer</button>}
        </div>
        {err && <div style={{ color: '#DC2626', fontSize: 12 }}>{err}</div>}
      </>) : (
        <>
          <textarea autoFocus rows={Math.min(10, Math.max(3, edit.split('\n').length + 1))} value={edit} onChange={e => setEdit(e.target.value)}
            placeholder="Ce que le client lira (vide = pas montré au client)"
            style={{ width: '100%', boxSizing: 'border-box', fontSize: 13, padding: 6, borderRadius: 6, border: '1px solid var(--c-border-strong)' }} />
          {err && <div style={{ color: '#DC2626', fontSize: 12 }}>{err}</div>}
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 4 }}>
            <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => { setEdit(null); setErr('') }}>Annuler</button>
            <button className="btn-primary" style={{ fontSize: 12 }} onClick={() => save()}>Enregistrer</button>
          </div>
        </>
      )}
    </div>
  )
}

// TASK-006.25 : Zéko n'a pas pu écrire le texte du client d'un message -> le technicien l'écrit (ou fait réessayer Zéko)
function ClientTextFix({ m, onSave, onRetry }) {
  const [text, setText] = useState(m.client_text_ai || '')
  return (
    <div style={{ marginTop: 8, borderTop: '1px solid var(--c-surface-3)', paddingTop: 8 }}>
      <div style={{ fontSize: 12, color: 'var(--c-muted)', whiteSpace: 'pre-wrap' }}>Ta note : {m.body}</div>
      <textarea rows={3} value={text} onChange={e => setText(e.target.value)} placeholder="Ce que le client lira (vide = ce message n'est pas montré au client)"
        style={{ width: '100%', boxSizing: 'border-box', fontSize: 13, marginTop: 4, padding: 6, borderRadius: 6, border: '1px solid var(--c-border-strong)' }} />
      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 4 }}>
        <button className="btn-secondary" style={{ fontSize: 12 }} onClick={onRetry}>Réessayer avec Zéko</button>
        <button className="btn-primary" style={{ fontSize: 12 }} onClick={() => onSave(text)}>Enregistrer et envoyer</button>
      </div>
    </div>
  )
}

// TASK-006.31 : coupe le texte aux repères ; chaque repère dont le fichier est dans le message devient ce fichier.
// Les fichiers sans repère (anciens messages, réponses du client) restent à la fin.
function placeAttachments(body, attachments) {
  const left = [...attachments], parts = []
  let last = 0
  for (const mt of (body || '').matchAll(MARKER_RE)) {
    const k = left.findIndex(a => a.original_name === mt[1].trim())
    if (k < 0) continue
    parts.push(body.slice(last, mt.index).replace(/\n$/, ''), left[k])
    left.splice(k, 1)
    last = mt.index + mt[0].length
    if (body[last] === '\n') last++
  }
  parts.push((body || '').slice(last))
  return { parts: parts.filter(p => p !== ''), rest: left }
}

function MessageBubble({ m, readOnly, onDeleteAttachment, onSplit, onAskZeko }) {
  const [zoom, setZoom] = useState(null)
  const [hover, setHover] = useState(false)
  const zeko = m.author_kind === 'zeko'
  const client = m.author_kind === 'client' || m.author_kind === 'demande' || zeko
  const who = zeko ? 'Zéko' : m.author_kind === 'demande' ? 'Demande' : m.author_kind === 'client' ? (m.author_name || 'Client') : (m.author_name || 'Technicien')
  const placed = placeAttachments(zeko ? '' : m.body, m.attachments)
  // TASK-015.21 : événement du ticket (ex. « Victor Manata a accepté le rendez-vous… ») -- une ligne, pas une bulle
  if (m.author_kind === 'systeme') return (
    <div style={{ textAlign: 'center', fontSize: 12, color: 'var(--c-muted)', margin: '6px 0' }}>
      {m.body} <span style={{ color: 'var(--c-faint)' }}>· {new Date(m.created_at).toLocaleString('fr-CA', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</span>
    </div>
  )
  return (
    <div data-plain-copy onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}
      // TASK-006.85 (Philippe 2026-12-19) : toute la largeur ; client, demande et Zéko décalés d'environ 4 caractères
      style={{ alignSelf: 'stretch', marginLeft: client ? '4ch' : 0, minWidth: 260,
               background: zeko ? 'var(--c-surface)' : client ? 'var(--c-surface-2)' : 'var(--brand-bg)', border: `1px solid ${zeko ? 'var(--brand)' : 'var(--c-border)'}`, borderRadius: 10, padding: '8px 12px' }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, color: 'var(--c-muted)', marginBottom: 4 }}>
        <strong style={{ color: zeko ? 'var(--brand)' : 'var(--c-text-2)' }}>{who}</strong>
        {zeko && <span title="Les réponses de Zéko ne sont jamais montrées au client">· interne</span>}
        <span>{fmtWhen(m.created_at)}</span>
        {m.updated_at && m.updated_at.slice(0, 19) !== m.created_at.slice(0, 19) && <span title={`Modifié le ${fmtWhen(m.updated_at)}`}>(modifié)</span>}
        {!readOnly && hover && (onSplit || onAskZeko) && (
          <span style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
            {onSplit && <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 6px' }} title="Faire un nouveau ticket avec ce message (autre dossier) ; ce ticket reprend son état d'avant" onClick={onSplit}>↗ Nouveau ticket</button>}
            {onAskZeko && <button className="btn-secondary" style={{ fontSize: 11, padding: '1px 6px', color: 'var(--brand)', borderColor: 'var(--brand)' }} onClick={onAskZeko}>Zéko, réponds</button>}
            {/* TASK-006.34 (Philippe 2026-11-17) : un message envoyé ne se modifie ni ne se supprime -- il est déjà parti
                par courriel ; plus de « Modifier » ni de ✕ */}
          </span>
        )}
      </div>
      {m.body && (zeko
        ? <div style={{ fontSize: 14, lineHeight: 1.5, wordBreak: 'break-word', color: 'var(--c-text)' }}><ZekoText text={m.body} /></div>
        : <div style={{ fontSize: 14, lineHeight: 1.5, whiteSpace: 'pre-wrap', wordBreak: 'break-word', color: 'var(--c-text)' }}>
            {placed.parts.map((p, i) => typeof p === 'string' ? <span key={i}>{p}</span>
              : <div key={i} style={{ margin: '4px 0', whiteSpace: 'normal' }}><AttachmentView a={p} onZoom={setZoom} onDelete={!readOnly && hover ? onDeleteAttachment : null} /></div>)}
          </div>)}
      {placed.rest.length > 0 && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
          {placed.rest.map(a => <AttachmentView key={a.id} a={a} onZoom={setZoom} onDelete={!readOnly && hover ? onDeleteAttachment : null} />)}
        </div>
      )}
      {zoom && (
        <div className="modal-overlay" style={{ zIndex: 2000 }}>
          <div className="modal-box" style={{ width: 'auto', maxWidth: '96vw', maxHeight: '94vh', overflow: 'auto' }}>
            <img src={zoom} alt="" style={{ maxWidth: '90vw', maxHeight: '80vh' }} />
            <div className="modal-actions"><button className="btn-secondary" onClick={() => setZoom(null)}>Fermer</button></div>
          </div>
        </div>
      )}
    </div>
  )
}

function DonnerDuTempsModal({ onClose, onSave }) {
  const [minsInput, setMinsInput] = useState('')
  const [saving, setSaving] = useState(false)
  const mins = parseInt(minsInput) || 0
  const rounded = Math.floor(mins / 5) * 5

  async function submit() {
    if (rounded < 5) return
    setSaving(true)
    try { await onSave(rounded); onClose() } catch { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Donner du temps</h3>
        <p style={{ fontSize: 13, color: 'var(--c-muted)', marginBottom: 16 }}>
          Le temps offert est retiré de la facture (arrondi au 5 min inférieur) ; le temps travaillé du ticket ne change pas.
        </p>
        <div className="form-group">
          <label>Minutes à offrir</label>
          <input type="number" min={1} value={minsInput} onChange={e => setMinsInput(e.target.value)} autoFocus
            onKeyDown={e => { if (e.key === 'Enter') submit() }} />
        </div>
        {mins > 0 && rounded < 5 && <div style={{ color: '#DC2626', fontSize: 13, marginBottom: 12 }}>Minimum 5 minutes</div>}
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={submit} disabled={saving || rounded < 5} style={{ background: '#059669' }}>
            {saving ? '...' : `Offrir ${rounded > 0 ? rounded : '?'} min`}
          </button>
        </div>
      </div>
    </div>
  )
}

// ── Tâches liées au ticket ────────────────────────────────────────────────────
function TicketTachesSection({ ticketId, onNewTask, refreshKey }) {
  const [tasks, setTasks] = useState([])
  const [showCompleted, setShowCompleted] = useState(false)
  const [enabled, setEnabled] = useState(false)     // TASK-006.73 : Administration › Tickets › « Ajouter les tâches au ticket »

  useEffect(() => {
    api.get(`/v1/tasks?ticket_id=${ticketId}`).then(r => setTasks(r.data))
  }, [ticketId, refreshKey])
  useEffect(() => { api.get('/v1/settings').then(r => setEnabled(!!r.data.ticket_tasks_enabled)).catch(() => {}) }, [])

  async function toggleComplete(task) {
    const r = task.completed
      ? await api.put(`/v1/tasks/${task.id}`, { completed: false, status: 'en_cours' })
      : await api.post(`/v1/tasks/${task.id}/complete`)
    setTasks(prev => prev.map(t => t.id === r.data.id ? r.data : t))
  }

  const filtered = tasks.filter(t => showCompleted || !t.completed)
  if (!enabled && !tasks.length) return null

  return (
    <div className="tkt-entries-section" style={{ marginTop: 0 }}>
      <div className="tkt-section-title" style={{ marginBottom: 12, display: 'flex', alignItems: 'center', gap: 12 }}>
        Tâches liées
        {tasks.length > 0 && (
          <label style={{ fontSize: 12, fontWeight: 400, color: 'var(--c-muted)', display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input type="checkbox" checked={showCompleted} onChange={e => setShowCompleted(e.target.checked)} style={{ accentColor: 'var(--brand)' }} />
            Voir complétées
          </label>
        )}
        <button className="btn-secondary" onClick={onNewTask} style={{ fontSize: 12, padding: '4px 10px', marginLeft: 'auto' }}>+ Tâche</button>
      </div>
      {filtered.length === 0 && (
        <div style={{ color: 'var(--c-faint)', fontSize: 13, padding: '8px 0' }}>Aucune tâche liée à ce ticket.</div>
      )}
      {filtered.map(t => {
        const overdue = t.due_date && !t.completed && parseDay(t.due_date) < new Date(new Date().toDateString())
        return (
          <div key={t.id} style={{ display: 'flex', gap: 8, padding: '10px 14px', borderRadius: 8, border: '1px solid var(--c-border)', marginBottom: 6, background: t.completed ? 'var(--c-surface-2)' : 'var(--c-surface)', alignItems: 'center' }}>
            <input type="checkbox" checked={t.completed} onChange={() => toggleComplete(t)} style={{ width: 14, height: 14, accentColor: 'var(--brand)', cursor: 'pointer', flexShrink: 0 }} />
            <span style={{ flex: 1, fontSize: 13, fontWeight: 600, color: t.completed ? 'var(--c-faint)' : 'var(--c-text)', textDecoration: t.completed ? 'line-through' : 'none' }}>{t.title}</span>
            {t.subtasks?.length > 0 && (
              <span style={{ fontSize: 11, color: 'var(--c-faint)' }}>{t.subtasks.filter(s => s.completed).length}/{t.subtasks.length}</span>
            )}
            {t.due_date && <span style={{ fontSize: 12, color: overdue ? '#DC2626' : 'var(--c-faint)' }}>{overdue ? '⚠ ' : ''}{new Date(t.due_date + 'T12:00:00').toLocaleDateString('fr-CA')}</span>}
            {t.assigned_name && <span style={{ fontSize: 12, color: 'var(--c-muted)' }}>· {t.assigned_name}</span>}
          </div>
        )
      })}
    </div>
  )
}

// Numéros du ticket (Philippe 2026-11-20) : compagnie, bureau + poste, cellulaire ; petit combiné vert pour appeler
// (TASK-012.2) ; un clic sur le numéro le modifie DANS la fiche (compagnie ou contact) : lien, jamais une copie.
// Le bureau du contact est lié à un numéro de sa compagnie (TASK-003.8) : il se change dans sa fiche.
function PhoneLine({ ticket, onSaved }) {
  // TASK-015.21 (Philippe 2026-11-20) : la compagnie, puis CHAQUE contact du ticket avec son poste et son cellulaire
  // (« pad, Joanne le poste 105 avec son cellulaire et Victor son poste et son cellulaire »)
  const digits = n => String(n || '').replace(/\D/g, '').replace(/^1(?=\d{10}$)/, '')
  const people = ticket.contacts || []
  const sep = <span style={{ color: 'var(--c-border)' }}>|</span>
  return <>
    <PhoneItem item={{ key: 'co', label: 'Entreprise', num: ticket.company_phone,   // pas le nom : déjà dans la bande (Philippe 2026-12-18)
      save: v => api.put(`/v1/companies/${ticket.company_id}`, { office_phone: v || null }) }} onSaved={onSaved} />
    {people.map(p => {
      const own = p.phone && digits(p.phone) !== digits(ticket.company_phone)
      return (
        <span key={p.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          {sep}
          <strong style={{ fontWeight: 600 }}>{p.name.split(' ')[0] || p.name}</strong>
          {own && <PhoneItem item={{ key: 'bu', label: 'Bureau', num: p.phone, link: `/contacts/${p.id}` }} onSaved={onSaved} />}
          <PhoneItem item={{ key: 'po', label: 'Poste', num: p.extension, ext: true, save: v => api.put(`/v1/contacts/${p.id}`, { extension: v || null }) }} onSaved={onSaved} />
          <PhoneItem item={{ key: 'ce', label: 'Cell.', num: p.mobile, save: v => api.put(`/v1/contacts/${p.id}`, { mobile: v || null }) }} onSaved={onSaved} />
        </span>
      )
    })}
  </>
}

function PhoneItem({ item, onSaved }) {
  const [edit, setEdit] = useState(null)
  const [busy, setBusy] = useState(false)
  async function save() {
    setBusy(true)
    try { await item.save(edit.trim()); setEdit(null); onSaved() }
    catch (e) { showAlert(e.response?.data?.detail || 'Enregistrement impossible') }
    finally { setBusy(false) }
  }
  const label = <span style={{ color: 'var(--c-muted)' }}>{item.label}</span>
  if (edit !== null) return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>{label}
      <input autoFocus value={edit} onChange={e => setEdit(e.target.value)} style={{ fontSize: 13, padding: '2px 6px', width: item.ext ? 70 : 130 }}
        onKeyDown={e => { if (e.key === 'Enter') save(); if (e.key === 'Escape') setEdit(null) }} />
      <button className="ifield-ok" onClick={save} disabled={busy}>✓</button>
      <button className="ifield-x" onClick={() => setEdit(null)}>✕</button>
    </span>
  )
  const shown = item.num ? (item.ext ? item.num : fmtNumber(item.num)) : null
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, whiteSpace: 'nowrap' }}>{label}
      {item.link
        ? <a href={item.link} title="Lié à un numéro de sa compagnie : se change dans sa fiche" style={{ fontWeight: 600, color: 'var(--c-text)' }}>{shown}</a>
        : <strong style={{ cursor: 'pointer', color: shown ? 'var(--c-text)' : 'var(--c-faint)', fontWeight: shown ? 600 : 400 }}
            title="Cliquer pour modifier (dans la fiche)" onClick={() => setEdit(item.num || '')}>{shown || '+ ajouter'}</strong>}
      {item.num && !item.ext && <CallIcon number={item.num} />}
    </span>
  )
}

// Petite icône d'appel : même appel que le bouton vert « Appeler » (seulement si l'utilisateur a un poste relié au UCM)
function CallIcon({ number }) {
  return <CallButton number={number} label={<IconPhone style={{ verticalAlign: '-2px' }} />} style={{ background: 'transparent', border: '1px solid #059669', color: 'inherit', padding: '0 5px', marginLeft: 2 }} />
}

// ── TASK-015.21 (Philippe 2026-11-20) : plusieurs contacts par ticket ─────────────────────────────────────────────
// « on rajoute des contacts et chacun va pouvoir répondre et interagir » : chacun reçoit les courriels du ticket en copie
// et sa réponse entre dans le ticket. Leurs numéros sont tous dans la ligne du dessous.
function TicketContacts({ ticket, onChanged }) {
  const [adding, setAdding] = useState(false)
  const people = ticket.contacts || []
  async function act(fn) {
    try { onChanged((await fn()).data) } catch (e) { showAlert(e.response?.data?.detail || 'Modification impossible') }
  }
  const small = { background: 'none', border: 'none', cursor: 'pointer', color: 'var(--c-muted)', fontSize: 12, padding: '0 2px' }
  return (
    <span style={{ display: 'inline-flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }}>
      {people.map(c => {
        return (
          <span key={c.id}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 8px', borderRadius: 12, border: '1px solid var(--c-border)' }}>
            {c.is_primary && people.length > 1 && <span title="Contact principal" style={{ color: '#D97706' }}>★</span>}
            <EntityLink kind="contact" id={c.id}>{c.name}</EntityLink>
            {c.email && <span style={{ color: 'var(--c-muted)', fontSize: 12 }}>{c.email}</span>}
            {!c.is_primary && <button style={small} title="En faire le contact principal"
              onClick={e => { e.stopPropagation(); act(() => api.post(`/v1/tickets/${ticket.id}/contacts/${c.id}/primary`)) }}>☆</button>}
            {people.length > 1 && <button style={small} title="Retirer du ticket (ses messages et ses RDV restent)"
              onClick={async e => { e.stopPropagation(); if (await askConfirm(`Retirer ${c.name} du ticket ? Ses messages et ses rendez-vous restent.`)) act(() => api.delete(`/v1/tickets/${ticket.id}/contacts/${c.id}`)) }}>✕</button>}
          </span>
        )
      })}
      <button className="btn-secondary" style={{ padding: '1px 8px', fontSize: 12 }} onClick={() => setAdding(true)} title="Ajouter une personne qui suit le ticket">+ Contact</button>
      {adding && <AddContactModal ticket={ticket} onClose={() => setAdding(false)}
        onAdd={async c => { setAdding(false); await act(() => api.post(`/v1/tickets/${ticket.id}/contacts`, { contact_id: c.id })) }} />}
    </span>
  )
}

function AddContactModal({ ticket, onClose, onAdd }) {
  const [contacts, setContacts] = useState([])
  const [value, setValue] = useState(null)
  useEffect(() => { api.get('/v1/contacts').then(r => setContacts(r.data)).catch(() => setContacts([])) }, [])
  const inTicket = new Set((ticket.contacts || []).map(c => c.id))
  const mine = c => (c.companies || []).some(co => co.company_id === ticket.company_id)
  const items = contacts.filter(c => !inTicket.has(c.id))
    .sort((a, b) => mine(b) - mine(a))                   // ceux de la compagnie du ticket d'abord
    .map(c => ({ id: c.id, label: `${c.first_name} ${c.last_name}`.trim(), sub: (c.companies || []).map(co => co.company_name).join(', ') || c.email || '' }))
  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Ajouter un contact au ticket</h3>
        <p style={{ fontSize: 13, color: 'var(--c-muted)', marginTop: 0 }}>Il recevra les courriels du ticket en copie et pourra y répondre.</p>
        <Autocomplete label="Contact" items={items} value={value} onSelect={setValue} placeholder="Rechercher un contact..." autoFocus openOnFocus />
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" disabled={!value} onClick={() => onAdd(value)}>Ajouter</button>
        </div>
      </div>
    </div>
  )
}

// ── TASK-015.21 : les RDV du ticket (plusieurs), pris d'ici sans créer un autre ticket ; Déplacer envoie au besoin
// « Rendez-vous déplacé » à la personne du RDV ; Annuler l'enlève de l'agenda (il reste ici, barré) ──────────────
const fmtRdv = d => new Date(d).toLocaleString('fr-CA', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

function TicketRdvs({ ticket, onChanged, bare = false }) {
  const [modal, setModal] = useState(null)        // { rdv } pour déplacer, {} pour un nouveau
  const rdvs = ticket.rdvs || []
  const now = Date.now()
  async function cancel(r) {
    if (!r.event_id) return
    if (!await askConfirm(`Annuler « ${r.title || 'RDV'} » du ${fmtRdv(r.start)} ? Il est retiré de l'agenda et reste ici comme annulé.`)) return
    try { await api.delete('/v1/google-calendar/events', { data: { calendar_id: r.calendar_id || 'primary', event_id: r.event_id } }); onChanged() }
    catch (e) { showAlert(e.response?.data?.detail || 'Annulation impossible') }
  }
  const btn = { padding: '1px 8px', fontSize: 12 }
  return (
    <div className={bare ? undefined : 'tkt-section'} style={bare ? undefined : { padding: '10px 16px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <span className="tkt-section-title" style={{ margin: 0 }}>Rendez-vous{rdvs.length ? ` (${rdvs.length})` : ''}</span>
        <button className="btn-secondary" style={btn} onClick={() => setModal({})}>📅 Prendre un RDV</button>
      </div>
      {rdvs.length > 0 && (
        <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 180, overflowY: 'auto' }}>
          {rdvs.map(r => {
            const gone = r.status === 'annule', past = new Date(r.end).getTime() < now
            return (
              <div key={r.id} style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 13, flexWrap: 'wrap',
                                       color: gone || past ? 'var(--c-muted)' : 'var(--c-text)', textDecoration: gone ? 'line-through' : 'none' }}>
                <strong style={{ minWidth: 150 }}>{fmtRdv(r.start)}</strong>
                <span>{durLabel(r.minutes)}</span>
                <span>{r.kind === 'appel' ? <IconPhone style={{ verticalAlign: '-2px' }} /> : '📅'} {r.title}</span>
                {r.contact_name && <span>avec <strong>{r.contact_name}</strong></span>}
                {r.location && <span>· {r.location}</span>}
                {gone && <span style={{ textDecoration: 'none' }}>(annulé)</span>}
                {!gone && r.event_id && <>
                  <button className="btn-secondary" style={btn} onClick={() => setModal({ rdv: r })}>Déplacer</button>
                  {!past && <button className="btn-secondary" style={btn} onClick={() => cancel(r)}>Annuler</button>}
                </>}
              </div>
            )
          })}
        </div>
      )}
      {modal && <RdvModal ticket={ticket} rdv={modal.rdv} onClose={() => setModal(null)} onDone={() => { setModal(null); onChanged() }} />}
    </div>
  )
}

// Durées d'un RDV (2026-12-10 : jusqu'à 7 h, puis 1 à 5 journées complètes de 8 h ; N jours = (N-1) x 24 h + 8 h)
const DAY = 480
const DURATIONS = [15, 30, 45, 60, 90, 120, 180, 240, 300, 360, 420, ...[1, 2, 3, 4, 5].map(n => (n - 1) * 1440 + DAY)]
function durLabel(m) {
  m = Number(m)
  if (m >= DAY && (m - DAY) % 1440 === 0) { const n = (m - DAY) / 1440 + 1; return n === 1 ? '1 jour (8 h)' : `${n} jours` }
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60}` : ''}`
}

function RdvModal({ ticket, rdv, onClose, onDone }) {
  const pad = n => String(n).padStart(2, '0')
  const start0 = rdv ? new Date(rdv.start) : (() => { const d = new Date(); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 1); return d })()
  const people = ticket.contacts || []
  const [f, setF] = useState({
    date: `${start0.getFullYear()}-${pad(start0.getMonth() + 1)}-${pad(start0.getDate())}`,
    time: `${pad(start0.getHours())}:${pad(start0.getMinutes())}`,
    minutes: rdv ? rdv.minutes : 60,
    kind: rdv ? rdv.kind : 'rdv',
    contact_id: rdv ? rdv.contact_id : (people[0]?.id || ''),
    title: rdv ? (rdv.title || '') : '',
    location: rdv ? (rdv.location || '') : '',
    notify: !!rdv,           // déplacer : « Rendez-vous déplacé » coché par défaut (Philippe : « un courriel est envoyé »)
  })
  const [busy, setBusy] = useState(false)
  const set = (k, v) => setF(p => ({ ...p, [k]: v }))
  const who = people.find(c => c.id === f.contact_id)
  const defaultTitle = `${f.kind === 'appel' ? 'Appel' : 'RDV'} - ${who ? who.name : ticket.company_name}`
  async function save() {
    const start = new Date(`${f.date}T${f.time}`)
    if (isNaN(start)) return showAlert('Date ou heure invalide')
    const end = new Date(start.getTime() + Number(f.minutes) * 60000)
    const title = f.title.trim() || defaultTitle
    setBusy(true)
    try {
      let r
      if (rdv) {
        r = await api.put('/v1/google-calendar/events', { calendar_id: rdv.calendar_id || 'primary', event_id: rdv.event_id, title,
          description: rdv.description, location: f.location || null, start: start.toISOString(), end: end.toISOString(),
          send_update: f.notify, old_start: rdv.start })
      } else {
        r = await api.post('/v1/google-calendar/events', { ticket_id: ticket.id, contact_id: f.contact_id || null, kind: f.kind, title,
          location: f.location || null, start: start.toISOString(), end: end.toISOString(), send_confirmation: f.notify })
      }
      if (f.notify && r.data?.sent === false) await showAlert("Le RDV est à l'agenda, mais le courriel n'a pas pu partir (la personne a-t-elle un courriel ?)")
      onDone()
    } catch (e) { showAlert(e.response?.data?.detail || 'Enregistrement impossible') }
    finally { setBusy(false) }
  }
  const row = { display: 'flex', gap: 10 }
  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">{rdv ? 'Déplacer le rendez-vous' : `Nouveau rendez-vous — ${ticket.number}`}</h3>
        <div style={row}>
          <div className="form-group" style={{ flex: 1 }}><label>Genre</label>
            <select value={f.kind} disabled={!!rdv} onChange={e => set('kind', e.target.value)}>
              <option value="rdv">Rendez-vous</option><option value="appel">Appel</option><option value="distance">Assistance à distance</option>
            </select></div>
          <div className="form-group" style={{ flex: 2 }}><label>Avec</label>
            <select value={f.contact_id || ''} disabled={!!rdv} onChange={e => set('contact_id', e.target.value)}>
              {people.length === 0 && <option value="">— Aucun contact —</option>}
              {people.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select></div>
        </div>
        <div style={row}>
          <div className="form-group" style={{ flex: 2 }}><label>Date</label><input type="date" value={f.date} onChange={e => set('date', e.target.value)} /></div>
          <div className="form-group" style={{ flex: 1 }}><label>Heure</label><input type="time" value={f.time} onChange={e => set('time', e.target.value)} /></div>
          <div className="form-group" style={{ flex: 1 }}><label>Durée</label>
            <select value={f.minutes} onChange={e => { set('minutes', e.target.value); if (Number(e.target.value) >= 480 && !rdv) set('time', '08:00') }}>
              {DURATIONS.concat(rdv && !DURATIONS.includes(rdv.minutes) ? [rdv.minutes] : [])
                .map(m => <option key={m} value={m}>{durLabel(m)}</option>)}
            </select></div>
        </div>
        {Number(f.minutes) >= 480 && <div style={{ fontSize: 12, color: 'var(--c-muted)', margin: '-6px 0 10px' }}>
          {Number(f.minutes) === 480 ? 'Toute la journée' : `${durLabel(f.minutes)} complets`} : 8 h par jour à partir de {f.time}, jusqu'au {(() => { const d = new Date(`${f.date}T${f.time}`); d.setMinutes(d.getMinutes() + Number(f.minutes)); return isNaN(d) ? '…' : d.toLocaleString('fr-CA', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) })()} ; ces jours sont pris dans l'agenda.</div>}
        <div className="form-group"><label>Titre</label><input value={f.title} placeholder={defaultTitle} onChange={e => set('title', e.target.value)} /></div>
        <div className="form-group"><label>Lieu</label><input value={f.location} placeholder="(facultatif)" onChange={e => set('location', e.target.value)} /></div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
          <input type="checkbox" checked={f.notify} onChange={e => set('notify', e.target.checked)} />
          {rdv ? `Envoyer « Rendez-vous déplacé » à ${rdv.contact_name || 'la personne'}` : `Envoyer la confirmation à ${who ? who.name : 'la personne'}`}
        </label>
        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose} disabled={busy}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={busy}>{busy ? '…' : rdv ? 'Déplacer' : "Mettre à l'agenda"}</button>
        </div>
      </div>
    </div>
  )
}


// TASK-006.71 (Philippe 2026-12-15) : billet ouvert pour ce ticket dans le système de billets d'un autre (ScopServ
// « Billet #12403 ») -- leurs réponses entrent ici, nos courriels du ticket portent leur numéro et leur sont envoyés
function ExternalRefs({ ticket, closed, onChange }) {
  // TASK-006.71 : seulement la pastille quand le ticket est lié au billet d'un fournisseur (lien fait tout seul par leur
  // accusé) ; le bouton « Lier un billet d'un autre système » est retiré (Philippe 2026-12-16 : pas clair, presque jamais utile)
  const refs = ticket.external_refs || []
  if (!refs.length) return null
  async function remove(r) {
    if (!await askConfirm(`Retirer le lien avec le ${r.label} de ${r.domain} ? Leurs prochains courriels n'entreront plus dans ce ticket.`)) return
    onChange((await api.delete(`/v1/tickets/${ticket.id}/external-refs/${r.id}`)).data)
  }
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, marginBottom: 8 }}>
      {refs.map(r => (
        <span key={r.id} title={`Leurs réponses à ce billet entrent dans ce ticket ; nos courriels leur sont aussi envoyés (${r.address || r.domain})`}
          style={{ border: '1px solid var(--c-border)', borderRadius: 12, padding: '2px 10px', color: 'var(--c-text-2)' }}>
          🔗 Lié au {r.label} de {r.domain}
          {!closed && <button className="inv-del-btn" style={{ marginLeft: 6 }} title="Retirer ce lien" onClick={() => remove(r)}>✕</button>}
        </span>
      ))}
    </div>
  )
}


// TASK-006.56 : l'état du ticket est un menu (une seule pastille au lieu de 3-4 boutons dans l'en-tête).
// Petit menu d'actions sans saisie : se ferme au clic à côté (exception admise).
function StatusMenu({ label, color, closed, busy, transitions, onOpen, onSummary }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  useEffect(() => {
    if (!open) return
    const close = e => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const item = (text, run, strong) => (
    <button key={text} disabled={busy} onClick={() => { setOpen(false); run() }}
      style={{ display: 'block', width: '100%', textAlign: 'left', padding: '8px 14px', background: 'none', border: 'none', cursor: 'pointer',
               fontSize: 13, fontWeight: strong ? 700 : 400, color: 'var(--c-text)', whiteSpace: 'nowrap' }}
      onMouseEnter={e => { e.currentTarget.style.background = 'var(--c-surface-2)' }} onMouseLeave={e => { e.currentTarget.style.background = 'none' }}>{text}</button>
  )
  return (
    <span ref={ref} style={{ position: 'relative' }}>
      <button className="tkt-badge" onClick={() => setOpen(v => !v)} title="Changer l'état du ticket"
        style={{ background: color, border: 'none', cursor: 'pointer' }}>{label} ▾</button>
      {open && (
        <div style={{ position: 'absolute', top: 'calc(100% + 6px)', left: 0, zIndex: 50, minWidth: 230, background: 'var(--c-surface)',
                      border: '1px solid var(--c-border)', borderRadius: 8, boxShadow: '0 8px 24px rgba(0,0,0,.35)', padding: '4px 0' }}>
          {closed ? item('↩ Ouvrir', onOpen) : <>
            {transitions.map(t => item(t.label, t.run))}
            {item("📧 En attente d'une réponse", () => onSummary('attente'))}
            {item('📨 Envoyer le résumé', () => onSummary('suivi'))}
            {item('Fermer', () => onSummary('ferme'))}
          </>}
        </div>
      )}
    </span>
  )
}


// ── TASK-006.77 : documents du ticket et de la compagnie (lus là où ils sont, jamais copiés) ──────────────────────
const docUrl = (ticketId, f) => f.kind === 'mail' ? `/v1/tickets/${ticketId}/mail-files/${f.mail_id}/${f.index}`
  : f.kind === 'ticket' ? `/v1/tickets/attachments/${f.id}/file` : f.kind === 'drop' ? `/v1/zeko/drops/${f.id}/file` : null
async function openDoc(ticketId, f) {
  if (f.kind === 'photo') { window.open(f.url, '_blank', 'noopener'); return }
  try {
    const r = await api.get(docUrl(ticketId, f), { responseType: 'blob' })
    const u = URL.createObjectURL(r.data)
    const type = r.data.type || f.ctype || ''
    if (type.startsWith('image/') || type === 'application/pdf') window.open(u, '_blank', 'noopener')
    else { const a = document.createElement('a'); a.href = u; a.download = f.filename || 'fichier'; document.body.appendChild(a); a.click(); a.remove() }
    setTimeout(() => URL.revokeObjectURL(u), 60000)
  } catch (e) { alert(e.response?.status === 409 ? 'Fichier bloqué : courriel jugé dangereux' : 'Fichier introuvable') }
}
const kb = n => n >= 1048576 ? `${(n / 1048576).toFixed(1)} Mo` : `${Math.max(1, Math.round((n || 0) / 1024))} Ko`

function DocThumb({ ticketId, f }) {
  const [url, setUrl] = useState(null)
  useEffect(() => {
    let u
    api.get(docUrl(ticketId, f), { responseType: 'blob' }).then(r => { u = URL.createObjectURL(r.data); setUrl(u) }).catch(() => {})
    return () => u && URL.revokeObjectURL(u)
  }, [ticketId, f.mail_id, f.index, f.id])
  return url ? <img src={url} alt={f.filename} title={f.filename} onClick={() => openDoc(ticketId, f)}
    style={{ maxHeight: 180, maxWidth: 320, borderRadius: 6, border: '1px solid var(--c-border)', cursor: 'zoom-in', display: 'block' }} />
    : <div style={{ width: 160, height: 100, border: '1px solid var(--c-border)', borderRadius: 6 }} />
}

function DocChip({ ticketId, f }) {
  return (
    <button onClick={() => openDoc(ticketId, f)} title={`Ouvrir ${f.filename}`}
      style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, padding: '3px 10px', borderRadius: 12, cursor: 'pointer',
               border: '1px solid var(--c-border)', background: 'var(--c-surface-2)', color: 'var(--brand)', maxWidth: 360 }}>
      📎 <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{f.filename}</span>
      <span style={{ color: 'var(--c-faint)' }}>{kb(f.size)}</span>
    </button>
  )
}

// Fichiers du courriel sous le message qu'il a créé : images montrées (case cochée), sinon leur nom (lien)
function MailFiles({ ticketId, files, show }) {
  if (!files?.length) return null
  return (
    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'flex-end', margin: '-2px 0 6px 14px', alignSelf: 'flex-start' }}>
      {files.map(f => show && f.ctype?.startsWith('image/')
        ? <DocThumb key={`${f.mail_id}-${f.index}`} ticketId={ticketId} f={f} />
        : <DocChip key={`${f.mail_id}-${f.index}`} ticketId={ticketId} f={f} />)}
    </div>
  )
}

function DocumentsModal({ ticketId, companyId, docs, onClose }) {
  const [extra, setExtra] = useState(null)
  useEffect(() => {
    Promise.all([api.get(`/v1/zeko/drops/company/${companyId}`).catch(() => ({ data: [] })), api.get(`/v1/companies/${companyId}/photos`).catch(() => ({ data: [] }))])
      .then(([d, p]) => setExtra([
        ...d.data.map(x => ({ kind: 'drop', id: x.id, filename: x.titre || x.filename, ctype: '', date: x.created_at, sender: 'Classé par Zéko' })),
        ...p.data.map(x => ({ kind: 'photo', id: x.id, url: x.url, filename: x.caption || 'Photo d’installation', ctype: 'image/', date: x.created_at, sender: 'Photo d’installation', ticket_number: x.ticket_number })),
      ]))
  }, [companyId])
  const row = (f, i, withTicket) => (
    <div key={`${f.kind}-${f.id || f.mail_id}-${f.index ?? ''}`} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 10px', borderTop: i ? '1px solid var(--c-border)' : 'none' }}>
      <span>{f.ctype?.startsWith('image/') ? '🖼' : '📄'}</span>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div onClick={() => openDoc(ticketId, f)} style={{ fontWeight: 600, fontSize: 14, cursor: 'pointer', color: 'var(--brand)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{f.filename}</div>
        <div style={{ fontSize: 12, color: 'var(--c-faint)' }}>
          {[withTicket && f.ticket_number, f.sender, f.subject && `« ${f.subject} »`, f.date && new Date(f.date).toLocaleDateString('fr-CA'), f.size ? kb(f.size) : null].filter(Boolean).join(' · ')}
        </div>
      </div>
      <button className="btn-secondary" style={{ fontSize: 12 }} onClick={() => openDoc(ticketId, f)}>Ouvrir</button>
    </div>
  )
  const company = [...docs.company, ...(extra || [])]
  const box = { border: '1px solid var(--c-border)', borderRadius: 8, maxHeight: '32vh', overflowY: 'auto' }
  return (
    <div className="modal-overlay">
      <div className="modal-box" style={{ width: 'min(760px, 92vw)' }}>
        <h3 className="modal-title">📎 Documents</h3>
        <div className="ifield-section-title" style={{ marginBottom: 6 }}>Ce ticket</div>
        {docs.ticket.length ? <div style={box}>{docs.ticket.map((f, i) => row(f, i, false))}</div>
          : <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Aucun document dans ce ticket.</div>}
        <hr style={{ border: 'none', borderTop: '2px solid var(--c-border-strong)', margin: '16px 0 12px' }} />
        <div className="ifield-section-title" style={{ marginBottom: 6 }}>La compagnie</div>
        {extra === null ? <div className="loading">Chargement...</div>
          : company.length ? <div style={box}>{company.map((f, i) => row(f, i, true))}</div>
          : <div style={{ fontSize: 13, color: 'var(--c-faint)' }}>Aucun autre document pour cette compagnie.</div>}
        <div className="modal-actions"><button className="btn-secondary" onClick={onClose}>Fermer</button></div>
      </div>
    </div>
  )
}
