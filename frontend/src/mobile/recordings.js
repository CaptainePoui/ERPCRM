// Enregistrements d'appels gardés SUR LE CELLULAIRE (Philippe 2026-12-13 : « faudrait que ça s'enregistre sur mon
// cellulaire puisque dans le serveur les appels sont déjà enregistrés ») : IndexedDB de l'app, rien n'est envoyé au
// serveur. Pour les garder ailleurs : « Enregistrer dans Fichiers » (menu de partage de l'iPhone).
const DB = 'm_recordings', STORE = 'recs'

function open() {
  return new Promise((ok, ko) => {
    const r = indexedDB.open(DB, 1)
    r.onupgradeneeded = () => r.result.createObjectStore(STORE, { keyPath: 'id' })
    r.onsuccess = () => ok(r.result)
    r.onerror = () => ko(r.error)
  })
}
async function tx(mode, fn) {
  const db = await open()
  return new Promise((ok, ko) => {
    const t = db.transaction(STORE, mode), st = t.objectStore(STORE)
    const req = fn(st)
    t.oncomplete = () => { db.close(); ok(req?.result) }
    t.onerror = () => { db.close(); ko(t.error) }
  })
}
const changed = () => window.dispatchEvent(new CustomEvent('m-recs'))

export async function saveRec(rec) { await tx('readwrite', st => st.put(rec)); changed() }
export async function listRecs() {
  try { return ((await tx('readonly', st => st.getAll())) || []).sort((a, b) => b.at - a.at) } catch { return [] }
}
export async function delRec(id) { await tx('readwrite', st => st.delete(id)); changed() }

export function recFileName(r) {
  const d = new Date(r.at), p = n => String(n).padStart(2, '0')
  const who = (r.name || r.number || 'appel').replace(/[\\/:*?"<>|]+/g, ' ').trim()
  return `Appel ${who} ${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}h${p(d.getMinutes())}.${r.mime.includes('mp4') ? 'm4a' : 'webm'}`
}
// Menu de partage de l'iPhone (Fichiers, AirDrop, courriel…) ; sinon téléchargement
export async function shareRec(r) {
  const file = new File([r.blob], recFileName(r), { type: r.mime })
  if (navigator.canShare?.({ files: [file] })) {
    try { await navigator.share({ files: [file] }); return } catch (e) { if (e?.name === 'AbortError') return }
  }
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(file), download: file.name })
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 30000)
}
