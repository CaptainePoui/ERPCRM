// Poste SIP de l'app (TASK-064 point 2) : JsSIP + WebRTC. Un seul poste pour toute l'app (il survit aux changements de
// page). Signalisation par le relais d'ERPCRM (/api/v1/mobile/sip-ws, vrai certificat) ; la voix va directement au UCM
// (WebRTC essaie l'adresse privée et la publique, garde celle qui répond).
// Limite (décision de Philippe) : le poste ne fonctionne que l'app ouverte ; le téléphone met une page web en pause
// quand elle est cachée. Au retour à l'écran, le poste se réenregistre tout seul.
import JsSIP from 'jssip'
import mapi, { accessToken } from './mapi'
import { saveRec } from './recordings'

let ua = null
let cfg = null
let session = null
let wanted = false             // l'employé veut le poste (configuré) : on se reconnecte après une coupure
let restartTimer = null
let ringTimer = null
let audioCtx = null
const remoteAudio = typeof document !== 'undefined' ? Object.assign(document.createElement('audio'), { autoplay: true }) : null
if (remoteAudio) { remoteAudio.setAttribute('playsinline', ''); document.body.appendChild(remoteAudio) }

export const state = { status: 'starting', error: null, call: null, lastFail: null }   // starting : config pas encore lue   // lastFail : pourquoi le dernier appel a échoué

// Raison d'un appel échoué, en clair (2026-12-11 : « j'ai essayé d'appeler deux fois mon entreprise, ça ne marche pas »)
const CAUSES = {
  'Busy': 'occupé', 'Rejected': 'refusé', 'Redirected': 'redirigé', 'Unavailable': 'non disponible', 'Not Found': 'numéro introuvable',
  'Address Incomplete': 'numéro incomplet', 'Incompatible SDP': 'voix incompatible (codec)', 'Missing SDP': 'voix absente',
  'Authentication Error': 'mot de passe SIP refusé', 'Bad Media Description': 'voix refusée', 'Connection Error': 'connexion au serveur perdue',
  'Request Timeout': 'pas de réponse du serveur', 'SIP Failure Code': 'refusé par le serveur', 'Internal Error': 'erreur interne',
  'User Denied Media Access': 'micro refusé : autorise le micro pour ce site (Réglages › Safari › Micro)', 'RTP Timeout': 'la voix ne passe pas (réseau)',
  'Canceled': 'annulé', 'No Answer': 'pas de réponse', 'Expires': 'pas de réponse', 'No ACK': 'appel non confirmé',
  'Dialog Error': 'erreur d\'appel', 'WebRTC Error': 'WebRTC indisponible sur ce téléphone',
}    // call : { dir, number, phase, muted, held, startedAt, card }

function emit() { window.dispatchEvent(new CustomEvent('m-phone', { detail: { ...state, call: state.call && { ...state.call } } })) }
function set(p) { Object.assign(state, p); emit() }
function setCall(p) { state.call = state.call ? { ...state.call, ...p } : p; emit() }

const digits = n => String(n || '').replace(/[^\d*#+]/g, '')

// ------------------------------------------------------------------ sons de l'app (sonnerie, tonalité de retour, touches)
// 2026-12-12 (Philippe : « je n'entends pas sonner… quand j'appuie sur les boutons je n'entends pas le DTMF ») : l'audio
// n'était « déverrouillé » qu'au tout premier toucher ; l'iPhone le met en pause ensuite (appel, app en arrière-plan) et
// tout son suivant restait muet. On le relance à chaque toucher et avant chaque son. Note : le son d'une page web est
// coupé quand l'iPhone est en mode silencieux (bouton sur le côté).
function ctx() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)()
    if (audioCtx.state !== 'running') audioCtx.resume().catch(() => {})
    return audioCtx
  } catch { return null }
}
function tone(freqs, ms, vol = 0.12) {
  const c = ctx()
  if (!c) return
  // Audio en pause (app revenue d'arrière-plan) : on joue seulement s'il repart tout de suite ; sinon le son est
  // abandonné (2026-12-12 : des sons restés en file jouaient tous d'un coup au retour dans l'app)
  if (c.state !== 'running') {
    const asked = Date.now()
    c.resume().then(() => { if (Date.now() - asked < 400) play(c, freqs, ms, vol) }).catch(() => {})
    return
  }
  play(c, freqs, ms, vol)
}
function play(c, freqs, ms, vol) {
  try {
    const g = c.createGain(); g.gain.value = vol; g.connect(c.destination)
    const t = c.currentTime + 0.01
    for (const f of freqs) { const o = c.createOscillator(); o.frequency.value = f; o.connect(g); o.start(t); o.stop(t + ms / 1000) }
  } catch { /* son refusé */ }
}
function ring(on) {
  clearInterval(ringTimer); ringTimer = null
  if (!on) return
  const beep = () => {
    tone([440, 480], 800, 0.2)
    try { navigator.vibrate?.([400, 200, 400]) } catch { /* */ }
  }
  diag('sonnerie', { reason: audioCtx ? audioCtx.state : 'audio jamais touché' })
  beep(); ringTimer = setInterval(beep, 2500)
}
// Tonalité de retour (« ça sonne » chez l'autre) quand la centrale n'envoie pas la sienne : 440+480 Hz, 2 s / 4 s
let backTimer = null
function ringback(on) {
  clearInterval(backTimer); backTimer = null
  if (!on) return
  tone([440, 480], 2000, 0.08); backTimer = setInterval(() => tone([440, 480], 2000, 0.08), 6000)
}
const DTMF_HZ = { 1: [697, 1209], 2: [697, 1336], 3: [697, 1477], 4: [770, 1209], 5: [770, 1336], 6: [770, 1477], 7: [852, 1209],
  8: [852, 1336], 9: [852, 1477], '*': [941, 1209], 0: [941, 1336], '#': [941, 1477] }
if (typeof window !== 'undefined') {
  window.addEventListener('touchstart', () => ctx(), { passive: true })
}

// ------------------------------------------------------------------ rapport au serveur (2026-12-11, essai sur LTE)
// Ce que le téléphone vit de son côté (tentative, connecté, coupé + code, enregistré), envoyé par HTTP au journal du
// serveur : quand le relais ne reçoit rien, c'est la seule façon de savoir où ça bloque. Jamais de mot de passe.
let diagQ = [], diagTimer = null, t0 = 0
function diag(event, extra = {}) {
  diagQ.push({ at: new Date().toISOString().slice(11, 19), event, ms: t0 ? Date.now() - t0 : 0, online: navigator.onLine,
    net: navigator.connection?.effectiveType || '', visible: document.visibilityState, ...extra })
  if (diagQ.length > 30) diagQ = diagQ.slice(-30)
  clearTimeout(diagTimer)
  diagTimer = setTimeout(() => {
    const batch = diagQ; diagQ = []
    mapi.post('/sip/diag', { events: batch }).catch(() => { diagQ = [...batch, ...diagQ].slice(-30) })   // gardé pour le prochain envoi
  }, 1500)
}

// ------------------------------------------------------------------ enregistrement
let startSeq = 0
const STUCK_WAITS = [5000, 8000, 12000, 20000, 25000]
let stuck = 0                                // tentatives bloquées de suite (délai d'abandon grandissant)
export async function start() {
  wanted = true
  clearTimeout(restartTimer)
  // Un seul démarrage à la fois (2026-12-11 : deux démarrages presque ensemble ouvraient deux connexions ; la 2e était
  // refusée par le UCM, « Max configured contacts reached »)
  const seq = ++startSeq
  t0 = Date.now(); diag('demarrage')
  try {
    const { data } = await mapi.get('/sip/config')          // jeton rafraîchi au besoin par l'intercepteur
    if (seq !== startSeq) return
    if (!data.configured) { cfg = null; set({ status: 'off', error: null }); return }
    cfg = data
  } catch (e) {
    if (seq === startSeq) {
      diag('config_echec', { reason: e.response ? `HTTP ${e.response.status}` : 'pas de réponse' })
      // sans réponse du serveur = le cellulaire ne joint pas Internet (ou très mal) : on le dit tel quel
      set({ status: 'error', error: e.response ? 'Configuration du poste illisible' : 'Le cellulaire ne joint pas le serveur (réseau faible ?) : nouvel essai…' }); later()
    }
    return
  }
  stopUa()
  set({ status: 'connecting', error: null })
  const sock = new JsSIP.WebSocketInterface(`wss://${location.host}${cfg.ws_path}?token=${encodeURIComponent(accessToken() || '')}`)
  ua = new JsSIP.UA({
    sockets: [sock], uri: `sip:${cfg.extension}@${cfg.domain}`, password: cfg.password, display_name: cfg.display_name,
    register: true, register_expires: 90,     // minimum du UCM : une place laissée par une coupure se libère vite session_timers: false, user_agent: 'Simple IP app mobile',
  })
  ua.on('connecting', e => diag('ws_tentative', { code: e?.attempts }))
  ua.on('connected', () => { stuck = 0; diag('ws_connecte') })
  ua.on('registered', () => { diag('enregistre'); set({ status: 'registered', error: null, busy: false }) })
  ua.on('unregistered', () => { if (state.status === 'registered') set({ status: 'connecting' }) })
  ua.on('registrationFailed', e => {
    // 2026-12-11 : « 403 Max configured contacts reached » = le poste a déjà toutes ses places (téléphone du bureau +
    // une connexion de l'app pas encore expirée) : ce n'est pas le mot de passe ; la place se libère en 90 s au plus.
    const why = `${e.response?.reason_phrase || ''} ${e.response?.getHeader?.('Reason') || ''}`
    diag('enregistrement_refuse', { code: e.response?.status_code, reason: why.trim() || e.cause })
    if (/max configured contacts/i.test(why)) {
      set({ status: 'connecting', error: null, busy: true }); later(20000); return
    }
    set({ status: 'error', busy: false, error: e.cause === JsSIP.C.causes.AUTHENTICATION_ERROR ? 'Mot de passe SIP refusé par le serveur'
      : `Enregistrement refusé (${e.response?.status_code || ''} ${e.response?.reason_phrase || e.cause})` })
  })
  ua.on('disconnected', e => {
    diag('ws_coupe', { code: e?.code, reason: e?.reason || (e?.error ? 'erreur' : '') })
    if (wanted && !state.call) { set({ status: 'connecting' }); later() }
  })
  ua.on('newRTCSession', e => onSession(e.session, e.originator))
  ua.start()
  // 2026-12-11, essais sur LTE : une tentative restait pendue sans fin (rien n'arrivait au serveur, aucune erreur),
  // alors qu'une connexion neuve passe souvent tout de suite. On jette donc vite une tentative bloquée et on en ouvre
  // une neuve : 5 s d'abord, puis un délai qui grandit (8, 12, 20, 25 s) pour qu'un LTE lent mais vivant (une
  // connexion a déjà mis 20 s) finisse quand même par passer. Remis à 5 s dès qu'une connexion réussit.
  const mine = ua
  const wait = STUCK_WAITS[Math.min(stuck, STUCK_WAITS.length - 1)]
  setTimeout(() => {
    if (ua === mine && seq === startSeq && wanted && !state.call && !ua.isConnected()) {
      stuck++; diag('ws_delai_depasse', { code: wait }); later(0)
    }
  }, wait)
}

function later(ms = 4000) {                 // nouvelle tentative avec un jeton frais (le relais vérifie le jeton à la connexion)
  clearTimeout(restartTimer)
  restartTimer = setTimeout(() => { if (wanted && !state.call) start() }, ms)
}

function stopUa() {
  if (!ua) return
  try { ua.removeAllListeners(); ua.stop() } catch { /* déjà arrêté */ }
  ua = null
}

export function stop() { wanted = false; clearTimeout(restartTimer); stopUa(); set({ status: 'off' }) }
export const isReady = () => state.status === 'registered'

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && wanted && state.status !== 'registered' && !(state.status === 'connecting' && ua && !state.busy) && !state.call) start()
  })
}

// ------------------------------------------------------------------ appels
// Micro (Philippe 2026-12-12 : « je reçois un appel, j'essaie de répondre et il me demande d'accepter le micro, c'est
// impensable ») : pris une seule fois puis gardé tant que l'app est ouverte et réutilisé pour chaque appel ; l'iPhone ne
// redemande donc l'autorisation qu'à la réouverture de l'app (le point orange du micro reste affiché pendant ce temps).
let mic = null
async function getMic() {
  if (mic && mic.getAudioTracks().some(t => t.readyState === 'live')) {
    mic.getAudioTracks().forEach(t => { t.enabled = true })     // un « Muet » de l'appel précédent ne doit pas rester
    return mic
  }
  mic = await navigator.mediaDevices.getUserMedia({ audio: true, video: false })
  return mic
}
function mediaOpts(stream) {
  return { mediaConstraints: { audio: true, video: false }, mediaStream: stream, pcConfig: { iceServers: cfg?.ice_servers || [] }, rtcOfferConstraints: { offerToReceiveAudio: true } }
}

function attachAudio(s) {
  s.connection?.addEventListener('track', ev => { if (remoteAudio) { remoteAudio.srcObject = ev.streams[0]; remoteAudio.play().catch(() => {}) } })
}

// Voix (2026-12-11, 1er appel hors du bureau : signalisation correcte, mais « RTP Timeout » après 17 s) : chaque étape de la
// connexion de la voix (ICE) va au journal du serveur, avec la paire d'adresses essayée/retenue (adresse:port et type :
// host = privée, srflx = publique). Jamais le son lui-même.
function watchVoice(pc) {
  if (!pc || pc._diag) return
  pc._diag = true
  const pair = async () => {
    try {
      const st = await pc.getStats(), all = {}
      st.forEach(r => { all[r.id] = r })
      const ps = Object.values(all).filter(r => r.type === 'candidate-pair')
      const best = ps.find(r => r.nominated && r.state === 'succeeded') || ps.find(r => r.state === 'in-progress') || ps[0]
      const c = id => { const x = all[id]; return x ? `${x.address || x.ip}:${x.port} ${x.candidateType}` : '?' }
      return best ? `${c(best.localCandidateId)} -> ${c(best.remoteCandidateId)} (${best.state}, ${ps.length} paires, recu ${best.bytesReceived || 0} o)` : `aucune paire (${ps.length})`
    } catch { return 'stats illisibles' }
  }
  // Détail par paire (2026-12-13, voix jamais connectée sur LTE) : demandes envoyées / réponses reçues / demandes reçues de
  // l'autre bout, pour savoir si ça bloque à l'aller (WatchGuard/UCM) ou au retour (cellulaire). Envoyé 5 s et 10 s après le début des essais si la
  // voix n'est pas encore passée, et à l'échec.
  const pairs = async label => {
    try {
      const st = await pc.getStats(), all = {}
      st.forEach(r => { all[r.id] = r })
      const c = id => { const x = all[id]; return x ? `${x.address || x.ip}:${x.port} ${x.candidateType}/${x.protocol || ''}` : '?' }
      const ps = Object.values(all).filter(r => r.type === 'candidate-pair')
      const loc = Object.values(all).filter(r => r.type === 'local-candidate').map(x => `${x.address || x.ip}:${x.port} ${x.candidateType}`)
      const rem = Object.values(all).filter(r => r.type === 'remote-candidate').map(x => `${x.address || x.ip}:${x.port} ${x.candidateType}`)
      diag('voix_candidats', { code: label, reason: `moi: ${loc.join(', ')} | UCM: ${rem.join(', ')}` })
      ps.slice(0, 8).forEach(r => diag('voix_paire', { code: label, reason:
        `${c(r.localCandidateId)} -> ${c(r.remoteCandidateId)} ${r.state} env ${r.requestsSent ?? '?'} rep ${r.responsesReceived ?? '?'} ` +
        `recu ${r.requestsReceived ?? '?'} repondu ${r.responsesSent ?? '?'} octets ${r.bytesSent || 0}/${r.bytesReceived || 0}` }))
      if (!ps.length) diag('voix_paire', { code: label, reason: 'aucune paire' })
    } catch { diag('voix_paire', { code: label, reason: 'stats illisibles' }) }
  }
  const ok = () => ['connected', 'completed'].includes(pc.iceConnectionState)
  let timed = false                         // 2026-12-13 : compté à partir de « checking » (la réponse du UCM), pas de l'INVITE
  pc.addEventListener('iceconnectionstatechange', async () => {
    const st = pc.iceConnectionState
    if (st === 'checking' && !timed) { timed = true; [5000, 10000].forEach(ms => setTimeout(() => { if (!ok() && pc.connectionState !== 'closed') pairs(`${ms / 1000}s`) }, ms)) }
    diag(`voix_${st}`, ['connected', 'failed', 'disconnected', 'completed'].includes(st) ? { reason: await pair() } : {})
    if (st === 'failed') pairs('echec')
  })
  pc.addEventListener('icegatheringstatechange', () => { if (pc.iceGatheringState === 'complete') diag('voix_candidats_prets') })
}

// ------------------------------------------------------------------ délai avant le 1er son (2026-12-13)
// Philippe : « je rate quand même les premiers mots… j'ai mis 2 ou 3 secondes vides devant le bienvenue » : plus de 3 s
// entre la réponse et le son, alors que la voix est « connectée » dans la même seconde. Mesure, à 0,1 s près depuis la
// réponse : adresses (ICE), chiffrement (DTLS), 1er paquet de voix, 1er son audible, lecture par l'iPhone.
function measureVoice(s) {
  const pc = s.connection
  if (!pc) return
  const t0 = Date.now(), t = {}
  const mark = k => { if (t[k] == null) t[k] = Date.now() - t0 }
  const onPlay = () => mark('lecture')
  remoteAudio?.addEventListener('playing', onPlay, { once: true })
  if (remoteAudio && !remoteAudio.paused && remoteAudio.currentTime > 0) mark('lecture_deja')
  const timer = setInterval(async () => {
    const el = Date.now() - t0
    if (['connected', 'completed'].includes(pc.iceConnectionState)) mark('ice')
    if (pc.connectionState === 'connected') mark('chiffrement')
    try {
      (await pc.getStats()).forEach(r => {
        // vérifications reçues du UCM / réponses du UCM aux nôtres (le UCM a-t-il tardé à ouvrir la voix ?)
        if (r.type === 'candidate-pair') { if (r.requestsReceived > 0) mark('ucm_verif'); if (r.responsesReceived > 0) mark('ucm_reponse') }
        if (r.type !== 'inbound-rtp' || (r.kind || r.mediaType) !== 'audio') return
        if (r.packetsReceived > 0) mark('paquet')
        if (r.audioLevel > 0.02) mark('son')
      })
    } catch { /* fermé */ }
    if (el > 9000 || pc.connectionState === 'closed' || (t.son != null && t.lecture != null && t.chiffrement != null)) {
      clearInterval(timer); remoteAudio?.removeEventListener('playing', onPlay)
      const f = k => (t[k] == null ? '—' : `+${t[k]}`)
      diag('voix_timing', { reason: `ms après la réponse : adresses ${f('ice')} | 1re vérif. reçue du UCM ${f('ucm_verif')} | 1re réponse du UCM ${f('ucm_reponse')} | chiffrement ${f('chiffrement')} | 1er paquet ${f('paquet')} | 1er son ${f('son')} | lecture ${f('lecture')}${t.lecture_deja != null ? ' (déjà en lecture)' : ''}` })
    }
  }, 100)
}

// ------------------------------------------------------------------ enregistrement de l'appel, sur le cellulaire
// Les deux voix (micro + client) mélangées ; gardé dans l'app à la fin de l'appel (recordings.js), jamais envoyé.
let rec = null                      // { mr, chunks, started, number, name, mime }
export async function toggleRecord() {
  if (rec) { stopRecord(); return }
  if (!session || state.call?.phase !== 'active') return
  // 2026-12-13, 1er essai sur l'iPhone : enregistrement « vide ». Le mélange passe par l'audio de la page (AudioContext),
  // que l'iPhone peut laisser « suspended »/« interrupted » pendant un appel : on attend qu'il reparte ; sinon, plan B :
  // l'enregistreur reçoit directement les pistes (client + micro). Ce qui a servi va au journal.
  const remote = remoteAudio?.srcObject, tracks = [...(remote?.getAudioTracks() || []), ...(mic?.getAudioTracks() || [])]
  let stream = null, how = ''
  try {
    const c = ctx()
    if (c && c.state !== 'running') await Promise.race([c.resume(), new Promise(r => setTimeout(r, 800))])
    if (c && c.state === 'running') {
      const dest = c.createMediaStreamDestination()
      if (mic) c.createMediaStreamSource(mic).connect(dest)
      if (remote) c.createMediaStreamSource(remote).connect(dest)
      stream = dest.stream; how = 'mélange'
    } else how = `pistes (audio de la page : ${c?.state || 'absent'})`
  } catch (e) { how = `pistes (mélange refusé : ${e?.message || e})` }
  if (!stream) stream = new MediaStream(tracks)
  try {
    const mime = ['audio/mp4', 'audio/webm;codecs=opus', 'audio/webm'].find(m => window.MediaRecorder?.isTypeSupported?.(m)) || ''
    const mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
    const r = { mr, chunks: [], started: Date.now(), how, number: state.call.number, name: state.call.card?.contact?.name || state.call.card?.company?.name || state.call.name || null, mime: mr.mimeType || mime || 'audio/mp4' }
    let saved = false
    const finish = () => {
      if (saved) return
      saved = true
      const blob = new Blob(r.chunks, { type: r.mime })
      if (!blob.size) { diag('enregistrement', { reason: `vide (${r.how}, ${r.mime})` }); set({ lastFail: 'Enregistrement vide : rien reçu de l\'iPhone (voir avec Claude)' }); return }
      saveRec({ id: `${r.started}`, at: r.started, number: r.number, name: r.name, duration: Date.now() - r.started, mime: r.mime, blob })
        .then(() => diag('enregistrement', { reason: `gardé sur le cell (${Math.round(blob.size / 1024)} Ko, ${r.how}, ${r.mime})` }))
        .catch(e => { set({ lastFail: `Enregistrement pas gardé : ${e?.message || e}` }) })
    }
    // le dernier morceau arrive parfois APRÈS « stop » sur l'iPhone : on garde au dernier morceau, ou 1 s après l'arrêt
    mr.ondataavailable = e => { if (e.data?.size) r.chunks.push(e.data); if (mr.state === 'inactive') finish() }
    mr.onstop = () => setTimeout(finish, 1000)
    mr.start()
    rec = r
    setCall({ recAt: r.started })
    diag('enregistrement', { reason: `démarré (${how}, ${r.mime}, ${tracks.length} pistes)` })
  } catch (e) {
    set({ lastFail: `Enregistrement impossible sur ce téléphone : ${e?.message || e}` })
    diag('enregistrement', { reason: `impossible : ${e?.message || e} (${how})` })
  }
}
function stopRecord() {
  if (!rec) return
  try { rec.mr.stop() } catch { /* */ }
  rec = null
  if (state.call) setCall({ recAt: null })
}

async function onSession(s, originator) {
  if (session && s !== session) { try { s.terminate({ status_code: 486 }) } catch { /* */ } return }   // déjà en appel : occupé
  session = s
  const incoming = originator === 'remote'
  const number = incoming ? (s.remote_identity?.uri?.user || '') : (s.remote_identity?.uri?.user || '')
  setCall({ dir: incoming ? 'in' : 'out', number, name: s.remote_identity?.display_name || null, phase: incoming ? 'ringing' : 'connecting',
    muted: false, held: false, startedAt: null, card: null })
  if (incoming) {
    ring(true)
    mapi.get('/caller', { params: { number } }).then(r => { if (session === s) setCall({ card: r.data }) }).catch(() => {})
  }
  if (s.connection) { attachAudio(s); watchVoice(s.connection) }
  s.on('peerconnection', ev => {
    ev.peerconnection.addEventListener('track', t => { if (remoteAudio) { remoteAudio.srcObject = t.streams[0]; remoteAudio.play().catch(() => {}) } })
    watchVoice(ev.peerconnection)
  })
  // 2026-12-13 (1er appel par le relais : 43 s entre « Appeler » et l'envoi) : JsSIP attend TOUTES les adresses avant
  // d'envoyer l'appel, et les routes TCP/TLS du relais traînent en LTE. On part dès qu'une adresse du relais (UDP) est
  // trouvée, ou 3 s après la 1re adresse si aucun relais n'est réglé / ne répond.
  let gathered = false, gatherTimer = null
  s.on('icecandidate', e => {
    if (gathered) return
    const go = why => { if (gathered) return; gathered = true; clearTimeout(gatherTimer); diag('voix_depart', { reason: why }); e.ready() }
    if (/ typ relay /.test(e.candidate?.candidate || '')) { setTimeout(() => go('relais trouvé'), 150); return }
    if (!gatherTimer) gatherTimer = setTimeout(() => go('3 s sans relais'), 3000)
  })
  s.on('progress', e => {
    if (incoming) return
    setCall({ phase: 'ringing' })
    // 180 sans voix = à nous de faire « ça sonne » ; 183 avec voix = la centrale envoie déjà la sienne
    ringback(!e?.response?.body)
  })
  s.on('accepted', () => { ring(false); ringback(false); setCall({ phase: 'active', startedAt: Date.now() }); measureVoice(s) })
  s.on('confirmed', () => { ring(false); if (state.call?.phase !== 'active') setCall({ phase: 'active', startedAt: Date.now() }) })
  s.on('hold', () => setCall({ held: true }))
  s.on('unhold', () => setCall({ held: false }))
  const end = cause => () => {
    ring(false); ringback(false); stopRecord()
    try { if (navigator.audioSession && navigator.audioSession.type !== 'auto') navigator.audioSession.type = 'auto' } catch { /* */ }
    if (session === s) { session = null; state.call = null; emit(); window.dispatchEvent(new CustomEvent('m-phone-ended', { detail: { cause } })) }
    if (wanted && state.status !== 'registered') later(500)
  }
  s.on('ended', end('fin'))
  s.on('ended', e => diag('appel_fin', { code: e?.originator, reason: e?.cause }))
  s.on('failed', e => {
    diag('appel_echec', { code: e?.message?.status_code || e?.originator, reason: e?.cause })
    const code = e?.message?.status_code, why = e?.message?.reason_phrase
    if (e?.cause !== 'Canceled' || e?.originator !== 'local')
      set({ lastFail: `Appel ${incoming ? 'entrant' : 'vers ' + (number || '?')} échoué : ${CAUSES[e?.cause] || e?.cause || 'inconnu'}${code ? ` (${code}${why ? ' ' + why : ''})` : ''}` })
    end(e?.cause || 'échec')()
  })
}

export async function call(number, source = '?') {
  if (!ua || !isReady()) throw new Error('Le poste n\'est pas connecté')
  const n = digits(number).replace(/^\+?1(?=\d{10}$)/, '')
  // 2026-12-13 (le 514 803-9411 composé deux fois alors que Philippe tapait le bureau) : d'où vient le numéro
  // (clavier, case tapée/remplie par iOS, liste, rappel, lien) — au journal avec ce qui est composé
  diag('appel_demande', { code: source, reason: `${n} (case : ${number})` })
  if (n.length < 3) throw new Error('Numéro invalide')
  set({ lastFail: null })
  let stream
  try { stream = await getMic() } catch { throw new Error(CAUSES['User Denied Media Access']) }
  ua.call(`sip:${n}@${cfg.domain}`, mediaOpts(stream))
  // Recomposition (Philippe 2026-12-12) : on garde le numéro composé seulement (11 chiffres s'il commence par 1, sinon
  // 10), jamais les touches faites pendant l'appel
  const d = String(number || '').replace(/[^\d*#]/g, '')
  const keep = d.startsWith('1') && d.length >= 11 ? d.slice(0, 11) : d.length >= 10 ? d.slice(0, 10) : d
  try { localStorage.setItem('m_last_dialed', keep) } catch { /* privé */ }
}
export function lastDialed() { try { return localStorage.getItem('m_last_dialed') || '' } catch { return '' } }
export async function answer() {
  if (!session || state.call?.phase !== 'ringing' || state.call.dir !== 'in') return
  ring(false)
  const s = session
  let stream
  try { stream = await getMic() } catch { set({ lastFail: `Appel entrant : ${CAUSES['User Denied Media Access']}` }); try { s.terminate() } catch { /* */ } return }
  if (session === s) s.answer(mediaOpts(stream))
}
export function clearFail() { set({ lastFail: null }) }
export function hangup() { try { session?.terminate() } catch { /* déjà fini */ } }
// Muet : le micro n'envoie plus rien au client (Philippe : « je vais devoir dicter… je ne veux pas que le client m'entende »)
export function toggleMute() {
  if (!session) return
  if (state.call.muted) session.unmute({ audio: true }); else session.mute({ audio: true })
  setCall({ muted: !state.call.muted })
}
export function toggleHold() { if (!session) return; if (state.call.held) session.unhold(); else session.hold() }
export function dtmf(d) { keyTone(d); try { session?.sendDTMF(d) } catch { /* */ } }
// Bip de la touche, aussi quand on compose avant l'appel (Philippe 2026-12-12 : « quand j'ai appuyé sur les boutons pour
// composer mon numéro, je n'ai pas entendu les DTMF »)
export function keyTone(d) { if (DTMF_HZ[d]) tone(DTMF_HZ[d], 150) }

// Haut-parleur / oreille (Philippe 2026-12-12 : « si je dois être plus discret… le mettre sur l'oreille ») : Safari ne
// laisse pas choisir la sortie ; seule piste : navigator.audioSession (Safari 16.4+). « play-and-record » = mode appel
// (écouteur du haut), « auto » = choix de l'iPhone. À l'essai : le résultat va au journal.
export const canChooseOutput = () => typeof navigator !== 'undefined' && !!navigator.audioSession
export function setEarpiece(ear) {
  try {
    navigator.audioSession.type = ear ? 'play-and-record' : 'auto'
    setCall({ ear })
    diag('sortie_son', { reason: `${ear ? 'oreille' : 'haut-parleur'} -> ${navigator.audioSession.type}` })
  } catch (e) { diag('sortie_son', { reason: `refusé : ${e?.message || e}` }) }
}
