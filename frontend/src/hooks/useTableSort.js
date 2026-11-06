import { useEffect, useMemo, useState } from 'react'

// TASK-057.1 (Philippe 2026-11-05) : classer les listes par date, numero, compagnie, statut, echeance, total... en
// cliquant sur le titre de la colonne. Tri sur TOUTE la liste (pas seulement les 40 premieres lignes), garde par page.
// (Pas de champ de recherche par colonne : Philippe 2026-11-06, « je veux juste les filtres ».)
//
// columns : { cle: { value: row => valeur, type: 'text' | 'number' | 'date', sort: row => nombre (facultatif : ordre propre,
//   ex. la priorite Faible < Normal < Urgent < Critique, au lieu de l'ordre alphabetique) } }
const norm = v => String(v ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

function toComparable(v, type) {
  if (v === null || v === undefined || v === '') return null
  if (type === 'number') { const n = Number(v); return Number.isNaN(n) ? null : n }
  if (type === 'date') return String(v).slice(0, 10)
  return norm(v)
}

export default function useTableSort(rows, columns, storageKey) {
  const key = `table-sort:${storageKey}`
  const [state, setState] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(key) || '{}')
      return { sort: saved.sort || null, dir: saved.dir || 'asc' }   // seulement le tri (d'anciens filtres sont ignores)
    } catch { return { sort: null, dir: 'asc' } }
  })
  useEffect(() => { localStorage.setItem(key, JSON.stringify(state)) }, [key, state])

  const out = useMemo(() => {
    const col = state.sort && columns[state.sort]
    if (!col) return rows
    const sign = state.dir === 'desc' ? -1 : 1
    const type = col.sort ? 'number' : (col.type || 'text')
    const get = col.sort || col.value
    // tri stable : a valeur egale, l'ordre de la page (le plus recent d'abord) reste ; les vides toujours a la fin
    return rows.map((r, i) => [r, i, toComparable(get(r), type)]).sort((a, b) => {
      if (a[2] === null && b[2] === null) return a[1] - b[1]
      if (a[2] === null) return 1
      if (b[2] === null) return -1
      if (a[2] < b[2]) return -sign
      if (a[2] > b[2]) return sign
      return a[1] - b[1]
    }).map(x => x[0])
  }, [rows, columns, state])

  function toggle(k) {
    setState(s => s.sort !== k ? { sort: k, dir: 'asc' } : s.dir === 'asc' ? { sort: k, dir: 'desc' } : { sort: null, dir: 'asc' })
  }
  // cle a passer a useReveal : l'affichage au defilement repart du haut quand le tri change
  const resetKey = `${state.sort}|${state.dir}`

  return { rows: out, sort: state.sort, dir: state.dir, toggle, resetKey }
}
