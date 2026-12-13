import { useState, useEffect } from 'react'
import { useBack } from '../components/navTrail'
import EntityLink from '../components/EntityLink'
import { useParams, useNavigate } from 'react-router-dom'
import api from '../services/api'
import './Invoices.css'
import { downloadFile } from '../utils/download'
import HistoryButton from '../components/HistoryButton'
import { askConfirm, askChoice, showAlert } from '../components/Dialog'
import DocumentView from '../components/DocumentView'
import DocLineEditor from '../components/DocLineEditor'

const STATUS_LABELS = {
  brouillon: { label: 'Brouillon', color: '#6B7280' },
  envoye:    { label: 'Envoyé',    color: 'var(--brand)' },
  accepte:   { label: 'Accepté',   color: '#059669' },
  refuse:    { label: 'Refusé',    color: '#DC2626' },
  expire:    { label: 'Expiré',    color: '#9CA3AF' },
}

const STATUS_TRANSITIONS = {
  brouillon: ['envoye'],
  envoye:    ['accepte', 'refuse', 'expire'],
  accepte:   [],
  refuse:    [],
  expire:    [],
}

function fmt(val) {
  return new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(val)
}

function fmtOpened(iso) {
  if (!iso) return null
  const d = new Date(iso)
  return d.toLocaleDateString('fr-CA') + ' ' + d.toLocaleTimeString('fr-CA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export default function DevisDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const goBack = useBack('/devis')
  const [d, setD] = useState(null)
  const [loading, setLoading] = useState(true)
  const [catalogue, setCatalogue] = useState([])
  const [catAll, setCatAll] = useState({})   // TASK-005.38 : image et description de l'article de chaque ligne (inactifs compris)
  const [addingLine, setAddingLine] = useState(false)
  const [editingLines, setEditingLines] = useState(false)   // TASK-005.36 : le devis lui-meme, les lignes pour modifier
  const [showSendModal, setShowSendModal] = useState(false)
  const [showOpens, setShowOpens] = useState(false)
  const [opens, setOpens] = useState([])
  const [opensLoading, setOpensLoading] = useState(false)

  useEffect(() => {
    Promise.all([
      api.get(`/v1/devis/${id}`),
      api.get('/v1/catalogue'),
    ]).then(([r, c]) => {
      setD(r.data)
      setCatalogue(c.data.filter(i => i.is_active))
      setCatAll(Object.fromEntries(c.data.map(i => [i.id, i])))
      setLoading(false)
    })
  }, [id])

  async function saveField(field, value) {
    const r = await api.put(`/v1/devis/${id}`, { [field]: value })
    setD(r.data)
  }

  async function changeStatus(s) {
    const r = await api.put(`/v1/devis/${id}`, { status: s })
    setD(r.data)
  }

  // TASK-005.37 (Philippe : « si je change le prix, demande si je veux le changer pour l'article ou juste pour le
  // devis ») : prix d'un article du catalogue changé sur le devis -> seulement ce devis (par défaut) ou aussi le catalogue.
  // Retourne false si annulé.
  async function askCataloguePrice(catalogueItemId, price) {
    const item = catalogue.find(i => i.id === catalogueItemId)
    if (!item || Number(item.price) === Number(price)) return true
    const choice = await askChoice(
      `Prix de « ${item.name} » : ${fmt(Number(item.price))} au catalogue, ${fmt(Number(price))} sur ce devis.`,
      [['cancel', 'Annuler'], ['both', 'Aussi changer le catalogue'], ['devis', 'Seulement ce devis']])
    if (choice === 'cancel') return false
    if (choice === 'both') {
      const r = await api.put(`/v1/catalogue/${item.id}`, { price: Number(price) })
      setCatalogue(c => c.map(i => i.id === item.id ? { ...i, price: r.data.price } : i))
    }
    return true
  }

  async function deleteLine(lineId) {
    const r = await api.delete(`/v1/devis/${id}/lines/${lineId}`)
    setD(r.data)
  }

  // TASK-005.39 : facture brouillon avec les lignes du devis ; le devis devient « accepté »
  async function createInvoice() {
    if (!await askConfirm(`Créer la facture du devis ${d.number} ? Le devis passera à « Accepté » et la facture sera en brouillon, à vérifier avant l'envoi.`)) return
    try {
      const r = await api.post(`/v1/devis/${id}/invoice`)
      navigate(`/invoices/${r.data.invoice_id}`)
    } catch (e) { showAlert(e.response?.data?.detail || 'Facture impossible') }
  }

  async function deleteDevis() {
    if (!await askConfirm('Supprimer ce devis ?')) return
    await api.delete(`/v1/devis/${id}`)
    navigate('/devis')
  }

  async function toggleOpens() {
    if (showOpens) { setShowOpens(false); return }
    setShowOpens(true)
    setOpensLoading(true)
    try {
      const r = await api.get(`/v1/track/devis/${id}/opens`)
      setOpens(r.data)
    } finally {
      setOpensLoading(false)
    }
  }

  if (loading) return <div className="page"><div className="loading">Chargement...</div></div>
  if (!d) return null

  const s = STATUS_LABELS[d.status] || STATUS_LABELS.brouillon
  const transitions = STATUS_TRANSITIONS[d.status] || []
  const editable = d.status === 'brouillon'

  return (
    <div className="page">
      <div className="page-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button className="btn-secondary" onClick={goBack} style={{ padding: '6px 12px' }}>← Retour</button>
          <div>
            <h1 className="page-title" style={{ marginBottom: 2 }}>Devis {d.number}</h1>
            <p className="page-sub"><EntityLink kind="company" id={d.company_id}>{d.company_name}</EntityLink></p>
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span className="inv-badge" style={{ background: s.color, fontSize: 13, padding: '5px 12px' }}>{s.label}</span>
          {transitions.map(t => (
            <button key={t} className="btn-secondary" onClick={() => changeStatus(t)} style={{ fontSize: 12 }}>
              → {STATUS_LABELS[t]?.label}
            </button>
          ))}
          <button className="btn-secondary" onClick={() => downloadFile(`/v1/devis/${id}/pdf`, `devis-${d.number}.pdf`).catch(() => showAlert('PDF non disponible'))} style={{ fontSize: 12 }}>⬇ PDF</button>
          <button className="btn-secondary" onClick={() => setShowSendModal(true)} style={{ fontSize: 12 }}>📧 Envoyer</button>
          {!d.invoice_id && !['refuse', 'expire'].includes(d.status) && d.lines.length > 0 && (
            <button className="btn-primary" onClick={createInvoice} style={{ fontSize: 12 }}>🧾 Créer la facture</button>)}
          <HistoryButton objectType="devis" objectId={id} title={`Devis ${d.number}`} />
          {editable && <button className="btn-danger" onClick={deleteDevis}>Supprimer</button>}
        </div>
      </div>

      <div className="inv-detail-grid">

        <div className="inv-section">
          <div className="inv-section-title">Informations</div>
          {d.responded_at && (
            <div className="inv-info-row">
              <span>Réponse du client</span>
              <strong style={{ color: d.status === 'refuse' ? '#DC2626' : '#059669' }}>
                {d.status === 'refuse' ? 'Refusé' : 'Accepté'} par {d.response_by} le {fmtOpened(d.responded_at)}
                {d.refusal_reason && <span style={{ display: 'block', fontWeight: 400, color: 'var(--c-muted)' }}>« {d.refusal_reason} »</span>}
              </strong>
            </div>
          )}
          {d.invoice_id && (
            <div className="inv-info-row">
              <span>Converti en facture</span>
              <strong style={{ color: 'var(--brand)', cursor: 'pointer' }} onClick={() => navigate(`/invoices/${d.invoice_id}`)}>Voir la facture</strong>
            </div>
          )}
          <div className="inv-info-row">
            <span>Courriel ouvert</span>
            {d.last_opened_at ? (
              <span
                style={{ fontSize: 13, cursor: 'pointer' }}
                onClick={toggleOpens}
                title="Cliquer pour voir l'historique complet"
              >
                👁 {fmtOpened(d.last_opened_at)}{d.open_count > 1 ? ` (×${d.open_count})` : ''}
              </span>
            ) : <span style={{ color: 'var(--c-faint)', fontSize: 13 }}>Jamais</span>}
          </div>
          {showOpens && (
            <div style={{ marginTop: -8, marginBottom: 8, fontSize: 12, color: 'var(--c-muted)', background: 'var(--c-surface-2)', borderRadius: 6, padding: '8px 12px' }}>
              {opensLoading ? 'Chargement...' : opens.length === 0 ? 'Aucune ouverture enregistrée.' : (
                <ul style={{ margin: 0, paddingLeft: 16 }}>
                  {opens.map((o, i) => <li key={i}>{fmtOpened(o.opened_at)}</li>)}
                </ul>
              )}
            </div>
          )}
          <div className="inv-info-row">
            <span>Date d'émission</span>
            {editable
              ? <input type="date" value={d.issue_date} onChange={e => saveField('issue_date', e.target.value)} className="inv-date-input" />
              : <strong>{new Date(d.issue_date + 'T00:00:00').toLocaleDateString('fr-CA')}</strong>}
          </div>
          <div className="inv-info-row">
            <span>Valide jusqu'au</span>
            {editable
              ? <input type="date" value={d.valid_until} onChange={e => saveField('valid_until', e.target.value)} className="inv-date-input" />
              : <strong>{new Date(d.valid_until + 'T00:00:00').toLocaleDateString('fr-CA')}</strong>}
          </div>
          <div className="inv-info-row">
            <span>Taxes</span>
            <div style={{ display: 'flex', gap: 12 }}>
              <label className="tax-check">
                <input type="checkbox" checked={d.apply_tps} disabled={!editable} onChange={e => saveField('apply_tps', e.target.checked)} />
                <span>TPS</span>
              </label>
              <label className="tax-check">
                <input type="checkbox" checked={d.apply_tvq} disabled={!editable} onChange={e => saveField('apply_tvq', e.target.checked)} />
                <span>TVQ</span>
              </label>
            </div>
          </div>
        </div>

        <div className="inv-section">
          <div className="inv-section-title">Notes</div>
          <textarea
            className="inv-notes"
            value={d.notes || ''}
            disabled={!editable}
            placeholder="Notes internes ou message client..."
            onChange={e => saveField('notes', e.target.value)}
            rows={5}
          />
        </div>
      </div>

      {/* Le devis lui-meme (TASK-005.36, Philippe : « que ça apparaisse un devis, pas une liste ») : le document que
          recoit le client ; les lignes ne s'affichent que pour modifier un brouillon */}
      {!editingLines && (
        <div className="inv-lines-section">
          <div className="inv-section-title" style={{ marginBottom: 12 }}>
            Devis
            {editable && <button className="btn-primary" style={{ marginLeft: 12, padding: '5px 12px', fontSize: 12 }} onClick={() => setEditingLines(true)}>Modifier</button>}
          </div>
          <DevisDocument id={id} version={`${d.status}|${d.total}|${d.lines.map(l => l.id + l.description + l.qty + l.unit_price).join(',')}|${d.notes || ''}|${d.issue_date}|${d.valid_until}`} />
        </div>
      )}

      {editingLines && (
      <div className="inv-lines-section">
        <div className="inv-section-title" style={{ marginBottom: 12 }}>
          Lignes
          {editable && <button className="btn-primary" style={{ marginLeft: 12, padding: '5px 12px', fontSize: 12 }} onClick={() => setAddingLine(true)}>+ Ajouter</button>}
          <button className="btn-secondary" style={{ marginLeft: 8, padding: '5px 12px', fontSize: 12 }} onClick={() => setEditingLines(false)}>✓ Terminé</button>
        </div>

        {/* TASK-005.38 (Philippe : « voir l'image et avoir la description, déjà en mode édition pour pouvoir tout modifier
            de suite ») : chaque ligne est déjà modifiable -- enregistrée en quittant le champ */}
        <table className="inv-lines-table">
          <thead>
            <tr>
              <th style={{ width: 72 }}></th>
              <th>Article &amp; description</th>
              <th style={{ textAlign: 'right', width: 90 }}>Qté</th>
              <th style={{ textAlign: 'right', width: 120 }}>Prix unit.</th>
              <th style={{ textAlign: 'right', width: 120 }}>Total</th>
              {editable && <th style={{ width: 44 }}></th>}
            </tr>
          </thead>
          <tbody>
            {d.lines.map(line => (
              <DocLineEditor key={line.id} line={line} item={catAll[line.catalogue_item_id]} editable={editable}
                onDelete={() => deleteLine(line.id)}
                onSave={async (data) => {
                  if (data.unit_price !== undefined && line.catalogue_item_id && !await askCataloguePrice(line.catalogue_item_id, data.unit_price)) return false
                  const r = await api.put(`/v1/devis/${id}/lines/${line.id}`, data)
                  setD(r.data)
                  return true
                }} />
            ))}
            {d.lines.length === 0 && (
              <tr><td colSpan={editable ? 6 : 5} style={{ textAlign: 'center', color: 'var(--c-faint)', padding: 16 }}>Aucune ligne</td></tr>
            )}
          </tbody>
        </table>

        <div className="inv-totals">
          <div className="inv-total-row"><span>Sous-total</span><span>{fmt(d.subtotal)}</span></div>
          {d.apply_tps && <div className="inv-total-row"><span>TPS ({d.tps_rate}%)</span><span>{fmt(d.tps_amount)}</span></div>}
          {d.apply_tvq && <div className="inv-total-row"><span>TVQ ({d.tvq_rate}%)</span><span>{fmt(d.tvq_amount)}</span></div>}
          <div className="inv-total-row inv-grand-total"><span>Total</span><span>{fmt(d.total)}</span></div>
        </div>
      </div>
      )}

      {addingLine && (
        <AddLineModal
          catalogue={catalogue}
          onClose={() => setAddingLine(false)}
          onSave={async (data) => {
            if (data.catalogue_item_id && !await askCataloguePrice(data.catalogue_item_id, data.unit_price)) return
            const r = await api.post(`/v1/devis/${id}/lines`, data)
            setD(r.data); setAddingLine(false)
          }}
        />
      )}

      {showSendModal && (
        <SendDevisModal
          devisId={d.id}
          companyId={d.company_id}
          onClose={() => setShowSendModal(false)}
          onSent={data => { setD(data); setShowSendModal(false) }}
        />
      )}
    </div>
  )
}

function SendDevisModal({ devisId, companyId, onClose, onSent }) {
  // TASK-002.23 : adresse proposée = le contact qui décide des devis (pastille qui donne « devis » au portail : achats,
  // direction, propriétaire…) ; s'il n'en porte aucune, on propose de lui mettre « Achats » (comme « Comptes payables »
  // pour une facture)
  const [email, setEmail] = useState('')
  const [who, setWho] = useState(null)
  const [loadingEmail, setLoadingEmail] = useState(true)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [ask, setAsk] = useState(null)

  useEffect(() => {
    api.get(`/v1/devis/${devisId}/recipient`).then(r => {
      const d = r.data.defaut
      if (d?.courriel) { setEmail(d.courriel); setWho(d) }
    }).finally(() => setLoadingEmail(false))
  }, [devisId])

  async function doSend(pastille) {
    setSending(true)
    setError('')
    try {
      const r = await api.post(`/v1/devis/${devisId}/send`, { to_email: email.trim(), pastille })
      onSent(r.data)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur envoi courriel')
      setSending(false)
    }
  }

  async function send() {
    if (!email.trim()) return
    setSending(true)
    setError('')
    try {
      const r = await api.get(`/v1/devis/${devisId}/recipient`, { params: { email: email.trim() } })
      const a = r.data.adresse
      if (!a || a.etat === 'deja') return doSend(false)
      setAsk({ ...a, on: true })
      setSending(false)
    } catch (e) {
      setError(e.response?.data?.detail || 'Erreur')
      setSending(false)
    }
  }

  function label(x) {
    if (x.etat === 'aucun_contact') return <>Aucun contact n'a l'adresse <b>{x.courriel}</b> : créer un contact « Achats » avec cette adresse</>
    if (x.etat === 'autre_fiche') return <><b>{x.nom || x.courriel}</b> ({x.courriel}) n'est pas un contact de ce client : le relier avec la pastille <b>Achats</b></>
    return <>Le contact <b>{x.nom || x.courriel}</b> ({x.courriel}) n'a aucune pastille qui décide des devis : lui mettre <b>Achats</b></>
  }

  const same = who && email.trim().toLowerCase() === who.courriel.toLowerCase()
  return (
    <div className="modal-overlay">
      <div className="modal-box" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Envoyer le devis</h3>
        {error && <div style={{ color: '#DC2626', marginBottom: 12, fontSize: 13 }}>{error}</div>}
        {!ask && <>
          <div className="form-group">
            <label>Courriel du destinataire</label>
            <input
              type="email"
              autoFocus
              value={email}
              onChange={e => setEmail(e.target.value)}
              placeholder={loadingEmail ? 'Chargement...' : 'courriel@exemple.com'}
            />
            {same && <div style={{ fontSize: 12, color: 'var(--c-muted)', marginTop: 4 }}>
              {who.decide ? `${who.nom || who.courriel} : celui qui décide des devis` : `${who.nom || who.courriel} : aucun contact de ce client n'a de pastille qui décide des devis (Achats, Direction…)`}</div>}
          </div>
          <div className="modal-actions">
            <button className="btn-secondary" onClick={onClose}>Annuler</button>
            <button className="btn-primary" onClick={send} disabled={sending || !email.trim()}>{sending ? '...' : 'Envoyer'}</button>
          </div>
        </>}
        {ask && <>
          <div style={{ fontSize: 14, marginBottom: 6 }}>Avant d'envoyer, voulez-vous que ce contact reçoive les devis de ce client ?</div>
          <label style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 14, lineHeight: 1.45, cursor: 'pointer' }}>
            <input type="checkbox" checked={ask.on} style={{ marginTop: 3 }} onChange={e => setAsk({ ...ask, on: e.target.checked })} />
            <span>{label(ask)}</span>
          </label>
          <div className="modal-actions">
            <button className="btn-secondary" onClick={() => setAsk(null)}>Retour</button>
            <button className="btn-primary" onClick={() => doSend(ask.on)} disabled={sending}>{sending ? '...' : 'Envoyer'}</button>
          </div>
        </>}
      </div>
    </div>
  )
}

function AddLineModal({ catalogue, onClose, onSave }) {
  const [mode, setMode] = useState('catalogue')
  const [selectedItem, setSelectedItem] = useState(null)
  const [form, setForm] = useState({ description: '', qty: 1, unit_price: 0, is_taxable: true })
  const [saving, setSaving] = useState(false)
  const f = (k, v) => setForm(p => ({ ...p, [k]: v }))

  function pickItem(item) {
    setSelectedItem(item)
    setForm(p => ({ ...p, description: item.name, qty: 1, unit_price: item.price }))
  }

  async function save() {
    if (!form.description.trim()) return
    setSaving(true)
    try {
      await onSave({
        catalogue_item_id: selectedItem?.id || null,
        description: form.description,
        qty: form.qty,
        unit_price: form.unit_price,
        is_taxable: form.is_taxable,
      })
    } finally { setSaving(false) }
  }

  return (
    <div className="modal-overlay">
      <div className="modal-box modal-wide" onClick={e => e.stopPropagation()}>
        <h3 className="modal-title">Ajouter une ligne</h3>
        <div className="inv-mode-tabs">
          <button className={`inv-mode-tab${mode === 'catalogue' ? ' active' : ''}`} onClick={() => setMode('catalogue')}>Catalogue</button>
          <button className={`inv-mode-tab${mode === 'custom' ? ' active' : ''}`} onClick={() => setMode('custom')}>Personnalisé</button>
        </div>

        {mode === 'catalogue' && (
          <div className="inv-cat-list">
            {catalogue.map(item => (
              <div
                key={item.id}
                className={`inv-cat-item${selectedItem?.id === item.id ? ' selected' : ''}`}
                onClick={() => pickItem(item)}
              >
                <span className="inv-cat-name">{item.name}</span>
                <span className={`cat-type ${item.type}`}>{item.type === 'service' ? 'Service' : 'Matériel'}</span>
                <span className="inv-cat-price">{new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(item.price)}</span>
              </div>
            ))}
          </div>
        )}

        {(mode === 'custom' || selectedItem) && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>
            <div className="form-group" style={{ marginBottom: 0 }}>
              <label>Description</label>
              <input value={form.description} onChange={e => f('description', e.target.value)} autoFocus={mode === 'custom'} />
            </div>
            <div style={{ display: 'flex', gap: 10 }}>
              <div className="form-group" style={{ flex: 1, marginBottom: 0 }}>
                <label>Quantité</label>
                <input type="number" step="0.01" value={form.qty} onChange={e => f('qty', parseFloat(e.target.value) || 0)} />
              </div>
              <div className="form-group" style={{ flex: 1, marginBottom: 0 }}>
                <label>Prix unitaire</label>
                <input type="number" step="0.01" value={form.unit_price} onChange={e => f('unit_price', parseFloat(e.target.value) || 0)} />
              </div>
            </div>
            <div style={{ textAlign: 'right', fontWeight: 600, color: 'var(--c-text)' }}>
              Total : {new Intl.NumberFormat('fr-CA', { style: 'currency', currency: 'CAD' }).format(form.qty * form.unit_price)}
            </div>
          </div>
        )}

        <div className="modal-actions">
          <button className="btn-secondary" onClick={onClose}>Annuler</button>
          <button className="btn-primary" onClick={save} disabled={saving || !form.description.trim()}>{saving ? '...' : 'Ajouter'}</button>
        </div>
      </div>
    </div>
  )
}


// Le devis tel que le recoit le client (meme presentation que la facture) ; recharge quand le devis change (version)
function DevisDocument({ id, version }) {
  const [doc, setDoc] = useState(null)
  const [err, setErr] = useState(false)
  useEffect(() => {
    let alive = true
    setErr(false)
    api.get(`/v1/devis/${id}/preview`).then(r => alive && setDoc(r.data)).catch(() => alive && setErr(true))
    return () => { alive = false }
  }, [id, version])
  if (err) return <div style={{ color: 'var(--c-faint)', padding: 16 }}>Document non disponible.</div>
  if (!doc) return <div className="loading">Chargement du document...</div>
  return <DocumentView html={doc.html} />
}
