import { useState } from 'react'

const fmt = v => new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(v)

// Une ligne de devis ou de facture toujours modifiable (TASK-005.38 ; factures 2026-12-04) : image de l'article, nom, description (celle de l'article du
// catalogue tant qu'on ne la change pas : seule une description changée est gardée sur la ligne, « Nom — description »,
// comme la lit le PDF), quantité, prix ; chaque champ est enregistré en le quittant.
function splitDesc(line, item) {
  const text = line.description || ''
  const at = text.indexOf(' — ')
  const name = at >= 0 ? text.slice(0, at) : text
  const own = at >= 0 ? text.slice(at + 3) : ''
  return { name, desc: own.trim() ? own : (item?.description || '') }
}

export default function DocLineEditor({ line, item, editable, onSave, onDelete }) {
  const init = splitDesc(line, item)
  const [name, setName] = useState(init.name)
  const [desc, setDesc] = useState(init.desc)
  const [qty, setQty] = useState(String(line.qty))
  const [price, setPrice] = useState(String(line.unit_price))
  const [busy, setBusy] = useState(false)
  // pas de resynchronisation depuis la ligne recue : elle effacerait ce qu'on tape dans un autre champ pendant qu'un
  // champ quitte s'enregistre (la ligne ne change que par cette ligne-ci)

  function composed(n, dsc) {
    const own = dsc.trim() && dsc.trim() !== (item?.description || '').trim() ? dsc.trim() : ''
    return own ? `${n.trim()} — ${own}` : n.trim()
  }
  async function save(data, revert) {
    setBusy(true)
    try { if (await onSave(data) === false) revert() } catch { revert() } finally { setBusy(false) }
  }
  function saveText() {
    if (!name.trim()) { setName(splitDesc(line, item).name); return }
    const v = composed(name, desc)
    if (v !== (line.description || '')) save({ description: v }, () => { const o = splitDesc(line, item); setName(o.name); setDesc(o.desc) })
  }
  function saveQty() {
    const q = parseFloat(String(qty).replace(',', '.'))
    if (isNaN(q)) { setQty(String(line.qty)); return }
    if (q !== Number(line.qty)) save({ qty: q }, () => setQty(String(line.qty)))
  }
  function savePrice() {
    const p = parseFloat(String(price).replace(',', '.'))
    if (isNaN(p)) { setPrice(String(line.unit_price)); return }
    if (p !== Number(line.unit_price)) save({ unit_price: p }, () => setPrice(String(line.unit_price)))
  }
  const q = parseFloat(String(qty).replace(',', '.')) || 0
  const pr = parseFloat(String(price).replace(',', '.')) || 0
  const img = item?.image_url ? `/api${item.image_url}` : null
  const rows = Math.min(14, Math.max(2, desc.split('\n').length))
  return (
    <tr style={{ verticalAlign: 'top', opacity: busy ? 0.6 : 1 }}>
      <td>{img
        ? <img src={img} alt="" style={{ width: 60, height: 60, objectFit: 'contain', borderRadius: 6, background: '#fff' }} />
        : <div style={{ width: 60, height: 60, borderRadius: 6, background: 'var(--c-surface-2)' }} />}</td>
      <td>
        {editable ? <>
          <input value={name} onChange={e => setName(e.target.value)} onBlur={saveText} className="inv-inline-input" style={{ fontWeight: 600, width: '100%', marginBottom: 6 }} />
          <textarea value={desc} onChange={e => setDesc(e.target.value)} onBlur={saveText} rows={rows} placeholder="Description"
            className="inv-inline-input" style={{ width: '100%', fontSize: 12, resize: 'vertical', fontFamily: 'inherit' }} />
        </> : <>
          <div style={{ fontWeight: 600 }}>{name}</div>
          <div style={{ fontSize: 12, color: 'var(--c-muted)', whiteSpace: 'pre-line' }}>{desc}</div>
        </>}
        {line.is_taxable === false && <em style={{ color: 'var(--c-faint)', fontSize: 12 }}>(non taxable)</em>}
      </td>
      <td style={{ textAlign: 'right' }}>{editable
        ? <input value={qty} onChange={e => setQty(e.target.value)} onBlur={saveQty} className="inv-inline-input" style={{ textAlign: 'right', width: 70 }} />
        : line.qty}</td>
      <td style={{ textAlign: 'right' }}>{editable
        ? <input value={price} onChange={e => setPrice(e.target.value)} onBlur={savePrice} className="inv-inline-input" style={{ textAlign: 'right', width: 100 }} />
        : fmt(line.unit_price)}</td>
      <td style={{ textAlign: 'right', fontWeight: 600 }}>{fmt(q * pr)}</td>
      {editable && <td style={{ textAlign: 'center' }}><button className="inv-del-btn" title="Retirer cette ligne" onClick={onDelete}>✕</button></td>}
    </tr>
  )
}
