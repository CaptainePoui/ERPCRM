// Mise à jour en direct de l'écran (TASK-058, 2026-11-13) : une seule connexion ouverte vers GET /api/v1/events,
// qui reçoit les noms des tables changées sur le serveur (par n'importe qui : Zéko, courriels, banque, un autre poste).
// Chaque page dit quelles tables elle affiche (useLiveRefresh) et recharge ses données quand l'une d'elles change.
// Aucune donnée ne passe par ce canal : la page relit par l'API, avec ses privilèges.
import { useEffect, useRef } from 'react'
import { getToken } from './api'

// Tables de la Banque (comptes, transactions, carte, ce qui y est associé)
export const BANK_TABLES = ['bank_accounts', 'bank_transactions', 'bank_statement_imports', 'card_repayment_allocations', 'expenses',
  'vendor_payments', 'client_payments', 'bills', 'tax_payments', 'interac_notices', 'zeko_proposals', 'bank_payee_rules']

const subs = new Set()          // { tables: Set, fn }
let started = false

function emit(tables) {
  const all = tables.includes('*')            // reconnecté : ce qui a pu être manqué -> tout recharger
  for (const s of subs) if (s.tables.size && (all || tables.some(t => s.tables.has(t)))) s.fn()
}

async function run() {
  let delay = 2000
  let first = true
  for (;;) {
    const token = getToken()
    if (!token) { await new Promise(r => setTimeout(r, 5000)); continue }
    try {
      const res = await fetch('/api/v1/events', { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' })
      if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`)
      if (!first) emit(['*'])
      first = false
      delay = 2000
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let i
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, i)
          buf = buf.slice(i + 2)
          for (const line of block.split('\n')) {
            if (!line.startsWith('data:')) continue
            try { emit(JSON.parse(line.slice(5)).tables || []) } catch { /* ligne illisible : ignorée */ }
          }
        }
      }
    } catch { /* serveur redémarré, réseau coupé : on se rebranche */ }
    await new Promise(r => setTimeout(r, delay))
    delay = Math.min(delay * 2, 30000)
  }
}

export function subscribeLive(tables, fn) {
  if (!started) { started = true; run() }
  const s = { tables: new Set(tables), fn }
  subs.add(s)
  return () => subs.delete(s)
}

// Recharge la page quand une de ses tables change (regroupé sur 0,5 s). Onglet caché : rechargé quand on y revient.
// Ne recharge que les données de la page : une fenêtre ouverte garde sa saisie (son état est à elle).
export function useLiveRefresh(tables, reload) {
  const fn = useRef(reload)
  fn.current = reload
  const key = tables.join(',')
  useEffect(() => {
    let timer = null
    let missed = false
    const fire = () => {
      if (document.hidden) { missed = true; return }
      clearTimeout(timer)
      timer = setTimeout(() => { try { fn.current?.() } catch { /* la page gère ses erreurs */ } }, 500)
    }
    const onVisible = () => { if (!document.hidden && missed) { missed = false; fire() } }
    document.addEventListener('visibilitychange', onVisible)
    const off = subscribeLive(tables, fire)
    return () => { off(); clearTimeout(timer); document.removeEventListener('visibilitychange', onVisible) }
  }, [key])
}
