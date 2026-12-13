// Petit stockage IndexedDB de l'app mobile (TASK-064) : file d'attente hors-ligne (déplacements, points GPS, reçus).
// Si IndexedDB est indisponible (navigation privée), tout reste en mémoire pour la session.
const DB = 'simpleip-mobile', VER = 1
let dbp = null
const mem = { kv: new Map(), queue: new Map(), points: new Map() }
let memSeq = 1

function open() {
  if (dbp) return dbp
  dbp = new Promise((resolve) => {
    let req
    try { req = indexedDB.open(DB, VER) } catch { resolve(null); return }
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains('kv')) db.createObjectStore('kv')
      if (!db.objectStoreNames.contains('queue')) db.createObjectStore('queue', { keyPath: 'id', autoIncrement: true })
      if (!db.objectStoreNames.contains('points')) {
        const s = db.createObjectStore('points', { keyPath: 'id', autoIncrement: true })
        s.createIndex('trip', 'trip_ref')
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => resolve(null)
  })
  return dbp
}

function tx(db, store, mode, fn) {
  return new Promise((resolve, reject) => {
    const t = db.transaction(store, mode)
    const s = t.objectStore(store)
    let out
    Promise.resolve(fn(s)).then(v => { out = v })
    t.oncomplete = () => resolve(out)
    t.onerror = () => reject(t.error)
  })
}

const reqP = r => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error) })

export async function kvGet(k) {
  const db = await open()
  if (!db) return mem.kv.get(k)
  return tx(db, 'kv', 'readonly', s => reqP(s.get(k)))
}
export async function kvSet(k, v) {
  const db = await open()
  if (!db) { v === undefined ? mem.kv.delete(k) : mem.kv.set(k, v); return }
  return tx(db, 'kv', 'readwrite', s => v === undefined ? s.delete(k) : s.put(v, k))
}

export async function qAdd(item) {
  const db = await open()
  if (!db) { const id = memSeq++; mem.queue.set(id, { ...item, id }); return id }
  return tx(db, 'queue', 'readwrite', s => reqP(s.add(item)))
}
export async function qAll() {
  const db = await open()
  if (!db) return [...mem.queue.values()].sort((a, b) => a.id - b.id)
  return tx(db, 'queue', 'readonly', s => reqP(s.getAll()))
}
export async function qDel(id) {
  const db = await open()
  if (!db) { mem.queue.delete(id); return }
  return tx(db, 'queue', 'readwrite', s => s.delete(id))
}
export async function qPut(item) {
  const db = await open()
  if (!db) { mem.queue.set(item.id, item); return }
  return tx(db, 'queue', 'readwrite', s => s.put(item))
}

export async function pAdd(p) {
  const db = await open()
  if (!db) { const id = memSeq++; mem.points.set(id, { ...p, id }); return id }
  return tx(db, 'points', 'readwrite', s => reqP(s.add(p)))
}
export async function pForTrip(ref, limit = 500) {
  const db = await open()
  if (!db) return [...mem.points.values()].filter(p => p.trip_ref === ref).slice(0, limit)
  return tx(db, 'points', 'readonly', s => reqP(s.index('trip').getAll(IDBKeyRange.only(ref), limit)))
}
export async function pCount() {
  const db = await open()
  if (!db) return mem.points.size
  return tx(db, 'points', 'readonly', s => reqP(s.count()))
}
export async function pDel(ids) {
  const db = await open()
  if (!db) { ids.forEach(i => mem.points.delete(i)); return }
  return tx(db, 'points', 'readwrite', s => { ids.forEach(i => s.delete(i)) })
}
