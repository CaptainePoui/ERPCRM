import { useState, useEffect, useRef } from 'react'
import { useBack } from '../components/navTrail'
import { useParams, useNavigate } from 'react-router-dom'
import api from '../services/api'
import './CatalogueDetail.css'
import HistoryButton from '../components/HistoryButton'

// connaissance etait affichee « Matériel » (Philippe 2026-12-04, Travaux d'interconnexions)
// Philippe 2026-12-04 : « toutes les connaissances sont des services » (service au taux horaire)
const TYPE_LABELS = { service: 'Service', materiel: 'Matériel', connaissance: 'Service · Connaissance' }

const API_BASE = '/api'   // photos servies sous /api/uploads : visibles au bureau comme a l'exterieur

function InlineField({ label, value, onSave, type = 'text', multiline, options }) {
  const [active, setActive] = useState(false)
  const [val, setVal] = useState(value ?? '')
  const [saving, setSaving] = useState(false)
  const inputRef = useRef()

  useEffect(() => { setVal(value ?? '') }, [value])
  useEffect(() => { if (active && inputRef.current) inputRef.current.focus() }, [active])

  async function confirm() {
    setSaving(true)
    try { await onSave(val === '' ? null : val) } finally { setSaving(false); setActive(false) }
  }
  function cancel() { setVal(value ?? ''); setActive(false) }

  return (
    <div className={`ifield${active ? ' ifield-active' : ''}`}>
      <div className="ifield-label">{label}</div>
      {active ? (
        <div className="ifield-edit">
          {options ? (
            <select ref={inputRef} value={val ?? ''} onChange={e => setVal(e.target.value)}>
              {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          ) : multiline ? (
            <textarea ref={inputRef} value={val ?? ''} onChange={e => setVal(e.target.value)} rows={4} />
          ) : (
            <input ref={inputRef} type={type} value={val ?? ''} onChange={e => setVal(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') confirm(); if (e.key === 'Escape') cancel() }} />
          )}
          <button className="ifield-ok" onClick={confirm} disabled={saving}>✓</button>
          <button className="ifield-x" onClick={cancel}>✕</button>
        </div>
      ) : (
        <div className="ifield-view" onClick={() => setActive(true)}>
          {value != null && value !== ''
            ? <span className="ifield-value">{value}</span>
            : <span className="ifield-empty">Non indiqué</span>}
          <span className="ifield-pencil">✎</span>
        </div>
      )}
    </div>
  )
}

export default function CatalogueDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const goBack = useBack('/catalogue')
  const [item, setItem] = useState(null)
  const [loading, setLoading] = useState(true)
  const [drag, setDrag] = useState(false)
  const fileRef = useRef(null)

  useEffect(() => {
    api.get(`/v1/catalogue/${id}`).then(r => setItem(r.data)).finally(() => setLoading(false))
  }, [id])

  async function save(field, value) {
    const r = await api.put(`/v1/catalogue/${id}`, { [field]: value })
    setItem(r.data)
  }

  async function uploadImage(file) {
    const fd = new FormData()
    fd.append('file', file)
    const r = await api.post(`/v1/catalogue/${id}/image`, fd, { headers: { 'Content-Type': 'multipart/form-data' } })
    setItem(r.data)
  }

  function onDrop(e) {
    e.preventDefault(); setDrag(false)
    const file = e.dataTransfer.files[0]
    if (file) uploadImage(file)
  }

  if (loading) return <div className="page"><div className="loading">Chargement...</div></div>
  if (!item) return null

  const imgSrc = item.image_url ? `${API_BASE}${item.image_url}` : null

  return (
    <div className="page">
      <div className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button className="btn-secondary" onClick={goBack} style={{ padding: '6px 12px' }}>← Retour</button>
          <div>
            <h1 className="page-title" style={{ marginBottom: 2 }}>{item.name}</h1>
            <p className="page-sub">
              <span className={`cat-type-badge ${item.type}`}>{TYPE_LABELS[item.type] || item.type}</span>
              {' '}{item.price.toFixed(2)} $ CAD
            </p>
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <HistoryButton objectType="catalogue_items" objectId={id} title={item.name} />
          <button
            className={item.is_active ? 'btn-secondary' : 'btn-primary'}
            onClick={() => save('is_active', !item.is_active)}
          >
            {item.is_active ? 'Désactiver' : 'Activer'}
          </button>
        </div>
      </div>

      <div className="catd-grid">
        <div className="catd-left">
          <div className={`catd-img${drag ? ' drag-over' : ''}`}
            onClick={() => fileRef.current?.click()}
            onDragOver={e => { e.preventDefault(); setDrag(true) }}
            onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget)) setDrag(false) }}
            onDrop={onDrop}
          >
            {imgSrc
              ? <img src={imgSrc} alt={item.name} draggable={false} />
              : <span className="catd-img-placeholder">Cliquer ou glisser une image</span>}
            <div className="catd-img-overlay">Changer l'image</div>
          </div>
          <input ref={fileRef} type="file" accept="image/*" style={{ display: 'none' }}
            onChange={e => { if (e.target.files[0]) { uploadImage(e.target.files[0]); e.target.value = '' } }} />

          <div className="catd-section">
            <div className="catd-section-title">Informations</div>
            <InlineField label="Nom" value={item.name} onSave={v => save('name', v)} />
            <InlineField label="Type" value={item.type} onSave={v => save('type', v)}
              options={[{ value: 'service', label: 'Service' }, { value: 'materiel', label: 'Matériel' }, { value: 'connaissance', label: 'Connaissance' }]} />
            <InlineField label="Prix (CAD)" value={String(item.price)} onSave={v => save('price', parseFloat(v) || 0)} type="number" />
            {item.type === 'service' && (
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, padding: '8px 0', cursor: 'pointer' }}
                title="Sur la facture récurrente d'un client, chaque unité de ce service donne des minutes de support chaque mois (Admin › Configuration › Tickets) ; les tickets facturables les prennent en premier">
                <input type="checkbox" checked={!!item.gives_support_minutes} onChange={e => save('gives_support_minutes', e.target.checked)} />
                Donne des minutes de support par mois (facture récurrente)
              </label>
            )}
            {item.type === 'connaissance' && (
              <>
                <InlineField label="Multiplicateur taux horaire" value={item.rate_multiplier != null ? String(item.rate_multiplier) : ''}
                  onSave={v => save('rate_multiplier', v === '' ? null : parseFloat(v))} type="number" />
                <div style={{ fontSize: 12, color: 'var(--c-muted)', padding: '4px 0 8px' }}>
                  Prix synchronisé automatiquement sur le taux horaire (Réglages){item.rate_multiplier ? ` × ${item.rate_multiplier}` : ''}
                </div>
              </>
            )}
          </div>
        </div>

        <div className="catd-right">
          <div className="catd-section">
            <div className="catd-section-title">Description</div>
            <InlineField label="Description" value={item.description} onSave={v => save('description', v)} multiline />
          </div>

          <div className="catd-section">
            <div className="catd-section-title">Notes internes</div>
            <InlineField label="Notes" value={item.notes} onSave={v => save('notes', v)} multiline />
          </div>
        </div>
      </div>
    </div>
  )
}
