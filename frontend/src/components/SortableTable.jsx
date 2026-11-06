// TASK-057.1 : en-tete de colonne triable (clic = croissant, 2e clic = decroissant, 3e = ordre de la page).
// A utiliser avec hooks/useTableSort.js.

export function SortTh({ t, k, children, style, ...rest }) {
  const on = t.sort === k
  return (
    <th {...rest} onClick={() => t.toggle(k)} title="Trier"
      style={{ cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap', ...style }}>
      {children}<span style={{ marginLeft: 4, fontSize: 10, opacity: on ? 1 : 0.25 }}>{on ? (t.dir === 'asc' ? '▲' : '▼') : '▲▼'}</span>
    </th>
  )
}
