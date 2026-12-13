/* Service worker de l'app mobile Simple IP (TASK-064). Portée : /m/ seulement — l'ERP web n'est jamais mis en cache.
   - Pages (/m/...) : réseau d'abord (toujours la dernière version en ligne) mais 4 s au plus, sinon la copie en cache.
   - Fichiers de l'app (/assets/*, noms avec empreinte, donc immuables) : cache d'abord.
   - API (/api/...) : jamais en cache ; le hors-ligne est géré par l'app (IndexedDB) qui renvoie à la reconnexion.
   Mise à jour : une nouvelle version du serveur arrive par la page (réseau d'abord) ; ce fichier change de VERSION
   quand sa logique change, et la nouvelle version s'active tout de suite (skipWaiting + clients.claim). */
const VERSION = 'm-2026-12-13-10'
const PAGES = 'pages-' + VERSION
const ASSETS = 'assets-v1'
const MAX_ASSETS = 80

self.addEventListener('install', e => {
  e.waitUntil(caches.open(PAGES).then(c => c.addAll(['/m/', '/m/manifest.webmanifest', '/m/icon-192.png'])).catch(() => {}))
  self.skipWaiting()
})

self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith('pages-') && k !== PAGES) await caches.delete(k)
    await self.clients.claim()
  })())
})

async function trimAssets() {
  const c = await caches.open(ASSETS)
  const keys = await c.keys()
  for (let i = 0; i < keys.length - MAX_ASSETS; i++) await c.delete(keys[i])
}

self.addEventListener('message', e => {
  // L'app envoie la liste des fichiers qu'elle a chargés au premier lancement (avant que le service worker la contrôle)
  if (e.data && e.data.type === 'cache-urls') {
    e.waitUntil(caches.open(ASSETS).then(c => Promise.all(
      e.data.urls.filter(u => new URL(u, self.location).pathname.startsWith('/assets/'))
        .map(u => c.match(u).then(hit => hit || c.add(u).catch(() => {}))))).then(trimAssets))
  }
})

self.addEventListener('fetch', e => {
  const req = e.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api/')) return
  if (req.mode === 'navigate' && url.pathname.startsWith('/m')) {
    e.respondWith((async () => {
      // 2026-12-11 (Philippe, signal LTE faible : « l'application reste noire ») : le réseau a 4 s ; sinon la copie
      // gardée s'ouvre tout de suite, et la réponse du réseau, si elle finit par arriver, met la copie à jour.
      const net = fetch(req, { cache: 'no-store' }).then(async res => {
        if (res.ok) await (await caches.open(PAGES)).put('/m/', res.clone())
        return res
      })
      e.waitUntil(net.catch(() => {}))
      const cached = await caches.match('/m/')
      if (!cached) {
        try { return await net } catch { return new Response('Hors ligne', { status: 503 }) }
      }
      const slow = new Promise(ok => setTimeout(() => ok(null), 4000))
      try { return (await Promise.race([net, slow])) || cached } catch { return cached }
    })())
    return
  }
  if (url.pathname.startsWith('/assets/')) {
    e.respondWith((async () => {
      const c = await caches.open(ASSETS)
      const hit = await c.match(req)
      if (hit) return hit
      const res = await fetch(req)
      if (res.ok) { c.put(req, res.clone()); trimAssets() }
      return res
    })())
    return
  }
  if (url.pathname.startsWith('/m/')) {
    e.respondWith(fetch(req).then(res => { if (res.ok) caches.open(PAGES).then(c => c.put(req, res.clone())); return res })
      .catch(() => caches.match(req)))
  }
})
