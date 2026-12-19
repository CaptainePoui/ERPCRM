/* Service worker de l'app mobile Simple IP (TASK-064). Portée : /m/ seulement — l'ERP web n'est jamais mis en cache.
   - Pages (/m/...) : la copie gardée s'ouvre tout de suite ; le réseau la met à jour en arrière-plan, la nouvelle version
     sert à l'ouverture suivante (2026-12-17, Philippe : « l'application prend 10 secondes à s'ouvrir » en cellulaire).
   - Carte (hôtes donnés par l'app, OpenFreeMap par défaut) : chaque bout de carte vu est gardé dans le cellulaire
     (2026-12-17, Philippe : « mettre la carte dans mon cellulaire ») -- tuiles, polices, icônes : cache d'abord, 30 jours,
     2500 tuiles au plus ; styles : la copie tout de suite, mise à jour en arrière-plan.
   - Fichiers de l'app (/assets/*, noms avec empreinte, donc immuables) : cache d'abord.
   - API (/api/...) : jamais en cache ; le hors-ligne est géré par l'app (IndexedDB) qui renvoie à la reconnexion.
   Mise à jour : une nouvelle version du serveur arrive par la page (mise à jour en arrière-plan) ; ce fichier change de VERSION
   quand sa logique change, et la nouvelle version s'active tout de suite (skipWaiting + clients.claim). */
const VERSION = 'm-2026-12-17-4'
const PAGES = 'pages-' + VERSION
const ASSETS = 'assets-v1'
const MAX_ASSETS = 80
const MAP = 'map-v2'
const MAX_TILES = 2500
const TILE_DAYS = 30
const DEFAULT_MAP_HOSTS = ['tiles.openfreemap.org']
let mapHosts = null
let stats = { cell: 0, net: 0 }

self.addEventListener('install', e => {
  e.waitUntil(caches.open(PAGES).then(c => c.addAll(['/m/', '/m/manifest.webmanifest', '/m/icon-192.png'])).catch(() => {}))
  self.skipWaiting()
})

self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if ((k.startsWith('pages-') && k !== PAGES) || (k.startsWith('map-') && k !== MAP)) await caches.delete(k)
    await self.clients.claim()
  })())
})

async function trimAssets() {
  const c = await caches.open(ASSETS)
  const keys = await c.keys()
  for (let i = 0; i < keys.length - MAX_ASSETS; i++) await c.delete(keys[i])
}

// Hôtes de la carte : envoyés par l'app (styles donnés par le serveur), gardés pour les redémarrages du service worker
async function getMapHosts() {
  if (mapHosts) return mapHosts
  try { const r = await (await caches.open(MAP)).match('/__map-hosts'); mapHosts = r ? await r.json() : DEFAULT_MAP_HOSTS }
  catch { mapHosts = DEFAULT_MAP_HOSTS }
  return mapHosts
}

// Clé sans le numéro de version des tuiles (OpenFreeMap : /planet/20261214_190122_pt/z/x/y.pbf change chaque semaine) :
// une tuile gardée reste bonne même après leur mise à jour
function mapKey(url) {
  const u = new URL(url)
  u.pathname = u.pathname.split('/').filter(seg => !/^\d{8}_\d+(_\w+)?$/.test(seg)).join('/')
  return u.href
}

getMapHosts()

let puts = 0
async function trimMap(c) {
  if (++puts % 50) return
  const keys = (await c.keys()).filter(k => !k.url.endsWith('/__map-hosts'))
  for (let i = 0; i < keys.length - MAX_TILES; i++) await c.delete(keys[i])
}

async function mapFetch(req) {
  const c = await caches.open(MAP)
  const key = mapKey(req.url)
  const hit = await c.match(key)
  const isStyle = !(new URL(req.url).pathname.split('/').pop() || '').includes('.')     // /styles/dark, /planet
  const fresh = hit && Date.now() - (+hit.headers.get('x-saved') || 0) < TILE_DAYS * 86400000
  const save = async res => {
    if (!res.ok) return res
    const body = await res.clone().arrayBuffer()
    // seulement le type : le corps lu est déjà décompressé ; garder « content-encoding: gzip » et l'ancienne longueur
    // faisait relire la tuile comme compressée sur l'iPhone (2026-12-17 : « Unable to parse the tile… varint »)
    const h = new Headers({ 'content-type': res.headers.get('content-type') || 'application/octet-stream', 'x-saved': String(Date.now()) })
    await c.put(key, new Response(body, { status: 200, headers: h }))
    trimMap(c)
    return res
  }
  if (isStyle) {
    // style / description des tuiles : la copie tout de suite, la nouvelle pour la prochaine fois
    const net = fetch(req).then(save)
    if (hit) { net.catch(() => {}); stats.cell++; return hit }
    stats.net++
    return net
  }
  if (fresh) { stats.cell++; return hit }
  try { const res = await save(await fetch(req)); stats.net++; return res }
  catch (err) { if (hit) { stats.cell++; return hit } throw err }
}

self.addEventListener('message', e => {
  if (e.data && e.data.type === 'map-hosts' && Array.isArray(e.data.hosts) && e.data.hosts.length) {
    mapHosts = [...new Set([...DEFAULT_MAP_HOSTS, ...e.data.hosts])]
    e.waitUntil(caches.open(MAP).then(c => c.put('/__map-hosts', new Response(JSON.stringify(mapHosts)))))
  }
  if (e.data && e.data.type === 'map-stats' && e.ports[0]) { e.ports[0].postMessage(stats); stats = { cell: 0, net: 0 } }
  // L'app envoie la liste des fichiers qu'elle a chargés au premier lancement (avant que le service worker la contrôle)
  if (e.data && e.data.type === 'cache-urls') {
    e.waitUntil(caches.open(ASSETS).then(c => Promise.all(
      e.data.urls.filter(u => new URL(u, self.location).pathname.startsWith('/assets/'))
        .map(u => c.match(u, { ignoreVary: true }).then(hit => hit || c.add(u).catch(() => {}))))).then(trimAssets))
  }
})

// TASK-064.4 (2026-12-17, 2e écran blanc) : TOUS les fichiers que la page charge (script, modulepreload, css) doivent être
// dans le cellulaire, et cherchés avec ignoreVary : le serveur répond « Vary: Origin » ; le fichier gardé sans Origin
// n'était pas retrouvé pour le script de la page (qui envoie Origin) alors que cette vérification, sans Origin, le trouvait.
async function entryCached(page) {
  try {
    const html = await page.clone().text()
    const urls = [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map(x => x[1])
    if (!urls.length) return false
    const c = await caches.open(ASSETS)
    for (const u of urls) if (!await c.match(u, { ignoreVary: true })) return false
    return true
  } catch { return false }
}

self.addEventListener('fetch', e => {
  const req = e.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== self.location.origin) {
    if (mapHosts ? mapHosts.includes(url.host) : DEFAULT_MAP_HOSTS.includes(url.host)) e.respondWith(mapFetch(req))
    return
  }
  if (url.pathname.startsWith('/api/')) return
  if (req.mode === 'navigate' && url.pathname.startsWith('/m')) {
    e.respondWith((async () => {
      // 2026-12-17 : la copie gardée s'ouvre tout de suite (avant : le réseau avait 4 s, trop long en cellulaire) ; la
      // réponse du réseau met la copie à jour pour la prochaine ouverture. Un fichier d'une ancienne version disparu du
      // serveur : la page se recharge une fois (main.jsx, reloadForNewVersion) et prend la copie à jour.
      const net = fetch(req, { cache: 'no-store' }).then(async res => {
        if (res.ok) await (await caches.open(PAGES)).put('/m/', res.clone())
        return res
      })
      e.waitUntil(net.catch(() => {}))
      // 2026-12-17 (TASK-064.2, Philippe : « 20 secondes que j'attends que l'application s'ouvre ») : la copie gardée
      // pointait vers le fichier principal d'une version effacée du serveur -> page blanche, et main.jsx (qui recharge)
      // n'est jamais lu. La copie sert seulement si son fichier principal est dans le cellulaire ; sinon, le réseau.
      const cached = await caches.match('/m/')
      if (cached && await entryCached(cached)) return cached
      try { return await net } catch { return cached || new Response('Hors ligne', { status: 503 }) }
    })())
    return
  }
  if (url.pathname.startsWith('/assets/')) {
    e.respondWith((async () => {
      const c = await caches.open(ASSETS)
      const hit = await c.match(req, { ignoreVary: true })
      if (hit) return hit
      const res = await fetch(req)
      // fichier disparu : le serveur renvoie la page HTML (200) à sa place ; ne jamais la garder ni la donner comme script
      if ((res.headers.get('content-type') || '').includes('text/html')) return new Response('Fichier d\'une ancienne version', { status: 404 })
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
