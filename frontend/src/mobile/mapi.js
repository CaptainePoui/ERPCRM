// Client API de l'app mobile (TASK-064). Jetons à part de l'ERP web (clés m_*) : jeton d'accès court + jeton de
// renouvellement (90 jours, changé à chaque usage). Un 401 renouvelle une fois puis réessaie ; sans réseau, rien n'est effacé.
import axios from 'axios'

const K_ACCESS = 'm_access', K_REFRESH = 'm_refresh', K_USER = 'm_user'
const mapi = axios.create({ baseURL: '/api/v1/mobile', timeout: 30000 })

const ls = {
  get: k => { try { return localStorage.getItem(k) } catch { return null } },
  set: (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v) } catch { /* stockage bloqué */ } },
}

export function getUser() { try { return JSON.parse(ls.get(K_USER) || 'null') } catch { return null } }
export function isLoggedIn() { return !!ls.get(K_REFRESH) }
export function accessToken() { return ls.get(K_ACCESS) }

export function saveSession(data) {
  ls.set(K_ACCESS, data.access_token)
  ls.set(K_REFRESH, data.refresh_token)
  if (data.user) ls.set(K_USER, JSON.stringify(data.user))
}

export function clearSession() { [K_ACCESS, K_REFRESH, K_USER].forEach(k => ls.set(k, null)) }

export async function login(email, password) {
  const { data } = await axios.post('/api/v1/mobile/auth/login', { email, password, device: navigator.userAgent.slice(0, 200) })
  saveSession(data)
  return data.user
}

export async function logout() {
  const rt = ls.get(K_REFRESH)
  clearSession()
  if (rt) { try { await axios.post('/api/v1/mobile/auth/logout', { refresh_token: rt }) } catch { /* hors ligne */ } }
}

let refreshing = null
async function refresh() {
  const rt = ls.get(K_REFRESH)
  if (!rt) throw new Error('no-session')
  if (!refreshing) {
    refreshing = axios.post('/api/v1/mobile/auth/refresh', { refresh_token: rt })
      .then(({ data }) => { saveSession(data); return data.access_token })
      .finally(() => { refreshing = null })
  }
  return refreshing
}

mapi.interceptors.request.use(cfg => {
  const t = ls.get(K_ACCESS)
  if (t) cfg.headers.Authorization = `Bearer ${t}`
  return cfg
})

mapi.interceptors.response.use(r => r, async err => {
  const cfg = err.config || {}
  if (err.response?.status === 401 && !cfg._retried && ls.get(K_REFRESH)) {
    cfg._retried = true
    try {
      const t = await refresh()
      cfg.headers.Authorization = `Bearer ${t}`
      return mapi(cfg)
    } catch (e) {
      if (e.response?.status === 401) {
        clearSession()
        window.dispatchEvent(new Event('m-logged-out'))
      }
    }
  }
  return Promise.reject(err)
})

export function errMsg(e, fallback = 'Erreur') {
  if (!e?.response) return 'Pas de réseau'
  const d = e.response.data?.detail
  return typeof d === 'string' ? d : (d?.message || fallback)
}

// URL d'un fichier protégé (photo du reçu, export) : le jeton passe en paramètre (balises <img>, liens de téléchargement)
export function fileUrl(path) {
  return `/api/v1/mobile${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(ls.get(K_ACCESS) || '')}`
}

export async function freshAccess() {
  // avant d'ouvrir un lien de fichier : un jeton d'accès valide (renouvelé si besoin)
  try { await mapi.get('/me') } catch { /* hors ligne */ }
}

export default mapi
