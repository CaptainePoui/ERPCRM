// Reçu : photo (caméra) ou fichier → redressée et compressée sur le téléphone → lue par Zéko → vérifiée par l'employé.
// Hors ligne : la photo est gardée sur le téléphone et envoyée (puis lue) au retour du réseau.
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import mapi, { errMsg, fileUrl } from '../mapi'
import { BackTitle, Loading, expenseStatus, money } from '../common'
import { queueReceipt, receiptServerId, sync } from '../tracker'
import LinkPicker from './LinkPicker'

const MAX_EDGE = 2000

// Redresse (orientation EXIF appliquée par le navigateur au dessin) et compresse en JPEG lisible (~300-700 Ko)
async function prepareImage(file) {
  if (!file.type.startsWith('image/') || file.type === 'image/gif') return file
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' })
    const scale = Math.min(1, MAX_EDGE / Math.max(bmp.width, bmp.height))
    const w = Math.round(bmp.width * scale), h = Math.round(bmp.height * scale)
    const cv = document.createElement('canvas')
    cv.width = w; cv.height = h
    cv.getContext('2d').drawImage(bmp, 0, 0, w, h)
    const blob = await new Promise(res => cv.toBlob(res, 'image/jpeg', 0.82))
    return blob && blob.size < file.size ? blob : file
  } catch {
    return file              // format que le navigateur ne sait pas dessiner (HEIC sur Android…) : envoyé tel quel
  }
}

function Capture() {
  const nav = useNavigate()
  const cam = useRef(null), pick = useRef(null)
  const [state, setState] = useState(null)   // { ref, preview }
  const [err, setErr] = useState(null)
  useEffect(() => {
    if (!state?.ref) return
    let live = true
    const check = async () => {
      const id = await receiptServerId(state.ref)
      if (id && live) nav(`/m/recu/${id}`, { replace: true })
    }
    const f = e => { if (e.detail.ref === state.ref) nav(`/m/recu/${e.detail.id}`, { replace: true }) }
    window.addEventListener('m-receipt-synced', f)
    check()
    const i = setInterval(check, 2000)
    return () => { live = false; clearInterval(i); window.removeEventListener('m-receipt-synced', f) }
  }, [state?.ref, nav])
  async function onFile(e) {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    setErr(null)
    if (f.size > 25 * 1024 * 1024) { setErr('Fichier trop gros (25 Mo au plus)'); return }
    const blob = await prepareImage(f)
    if (blob.size > 15 * 1024 * 1024) { setErr('Fichier trop gros après compression (15 Mo au plus)'); return }
    const name = (f.name || 'recu').replace(/\.(heic|png|webp|jpeg|jpg)$/i, '') + (blob.type === 'image/jpeg' ? '.jpg' : '')
    const ref = await queueReceipt(blob, name)
    setState({ ref, preview: blob.type.startsWith('image/') ? URL.createObjectURL(blob) : null })
    sync()
  }
  if (state) return (
    <div className="m-card m-center">
      {state.preview && <img className="m-photo" src={state.preview} alt="Reçu" />}
      {navigator.onLine
        ? <p className="m-pulse">Envoi du reçu…</p>
        : <div className="m-warn">Hors ligne : le reçu est gardé sur le téléphone. Il sera envoyé et lu par Zéko au retour du réseau
          (tu le retrouveras dans « Mes dépenses », à vérifier).</div>}
      <button className="m-btn sec" onClick={() => setState(null)}>Prendre un autre reçu</button>
    </div>
  )
  return (
    <div>
      <input ref={cam} type="file" accept="image/*" capture="environment" hidden onChange={onFile} />
      <input ref={pick} type="file" accept="image/*,application/pdf" hidden onChange={onFile} />
      <button className="m-bigbtn" style={{ width: '100%', minHeight: 120, justifyContent: 'center', fontSize: 22 }} onClick={() => cam.current.click()}>
        <span className="ic">📷</span>Prendre une photo du reçu</button>
      <button className="m-btn sec" style={{ marginTop: 12 }} onClick={() => pick.current.click()}>Choisir une image ou un PDF</button>
      {err && <div className="m-err">{err}</div>}
      <p className="m-muted" style={{ marginTop: 16 }}>Zéko lit le fournisseur, la date, le sous-total, la TPS, la TVQ et le total. Tu vérifies avant d'enregistrer.
        Les dépenses de Simple IP ne sont jamais refacturées au client.</p>
    </div>
  )
}

function Edit({ id }) {
  const nav = useNavigate()
  const [e, setE] = useState(null)
  const [cats, setCats] = useState([])
  const [f, setF] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const load = () => mapi.get(`/expenses/${id}`).then(r => { setE(r.data); return r.data }).catch(x => setErr(errMsg(x)))
  // D34 : « Essence » seulement pour un employé qui a un véhicule de compagnie (le taux au km couvre l'essence de l'auto perso)
  useEffect(() => { load(); Promise.all([mapi.get('/settings'), mapi.get('/me')]).then(([r, m]) => setCats(r.data.categories.filter(c => c.is_active && (!c.company_vehicle_only || m.data.vehicle)))).catch(() => {}) }, [id])
  // tant que Zéko lit, on relit la dépense ; les champs se remplissent à la fin de la lecture
  useEffect(() => {
    if (!e || !['a_lire', 'lecture'].includes(e.read_status) || e.confirmed) return
    const i = setInterval(load, 3000)
    return () => clearInterval(i)
  }, [e?.read_status, e?.confirmed])
  useEffect(() => {
    if (!e) return
    if (f && !(f._auto && !['a_lire', 'lecture'].includes(e.read_status))) return
    setF({ vendor: e.vendor || '', expense_date: e.date, subtotal: e.subtotal ?? '', tps: e.tps ?? '', tvq: e.tvq ?? '', amount: e.amount || '',
      category_id: e.category_id || '', company_id: e.company_id, company_name: e.company, ticket_id: e.ticket_id, note: e.note || '',
      reimbursable: e.reimbursable, _auto: ['a_lire', 'lecture'].includes(e.read_status) })
  }, [e])
  if (!e || !f) return <Loading error={err} />
  const reading = ['a_lire', 'lecture'].includes(e.read_status) && !e.confirmed
  const unread = new Set(e.read_result?.non_lus || [])
  const failedChecks = (e.read_result?.verifications || []).filter(c => !c.ok)
  const set = (k, v) => setF(x => ({ ...x, [k]: v, _auto: false }))
  const editable = e.status === 'active'
  const num = v => (v === '' || v == null ? null : Number(String(v).replace(',', '.')))
  async function save() {
    setBusy(true); setErr(null)
    try {
      await mapi.put(`/expenses/${id}`, {
        vendor: f.vendor, expense_date: f.expense_date, subtotal: num(f.subtotal), tps: num(f.tps), tvq: num(f.tvq), amount: num(f.amount),
        category_id: f.category_id || null, company_id: f.company_id || null, ticket_id: f.ticket_id || null, note: f.note,
        reimbursable: f.reimbursable, confirmed: true })
      nav('/m/depenses')
    } catch (x) { setErr(errMsg(x)) } finally { setBusy(false) }
  }
  const fld = (k, label, key, type = 'text') => (
    <label className={`m-field ${unread.has(key) && e.read_status === 'lu' ? 'unread' : ''}`}><span>{label}</span>
      <input type={type} inputMode={type === 'text' ? undefined : 'decimal'} value={f[k] ?? ''} disabled={!editable} onChange={ev => set(k, ev.target.value)} /></label>
  )
  const sum = (num(f.subtotal) || 0) + (num(f.tps) || 0) + (num(f.tvq) || 0)
  return (
    <div>
      <BackTitle>Reçu {expenseStatus(e)}</BackTitle>
      {e.status === 'retiree' && <div className="m-err">Retirée par l'administrateur : {e.removed_reason}</div>}
      {e.has_file && (e.read_result?.methode === 'pdf' || /pdf/.test(e.receipt_mime || '')
        ? <a className="m-btn sec" href={fileUrl(`/expenses/${id}/file`)} target="_blank" rel="noreferrer">Voir le PDF</a>
        : <img className="m-photo" src={fileUrl(`/expenses/${id}/file`)} alt="Reçu" />)}
      {reading && <div className="m-ok m-pulse">Zéko lit le reçu… Tu peux déjà remplir les champs à la main.</div>}
      {e.read_status === 'echec' && <div className="m-warn">Zéko n'a pas pu lire ce reçu ({e.read_error}). Entre les champs à la main, ou relance la lecture.</div>}
      {e.read_status === 'lu' && failedChecks.length > 0 && !e.confirmed && (
        <div className="m-warn">À vérifier : {failedChecks.map(c => c.label).join(' ; ')}</div>)}
      <div className="m-card">
        {fld('vendor', 'Fournisseur', 'fournisseur')}
        {fld('expense_date', 'Date', 'date', 'date')}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          {fld('subtotal', 'Sous-total', 'sous_total', 'number')}
          {fld('amount', 'Total', 'total', 'number')}
          {fld('tps', 'TPS', 'tps', 'number')}
          {fld('tvq', 'TVQ', 'tvq', 'number')}
        </div>
        {num(f.amount) != null && sum > 0 && Math.abs(sum - num(f.amount)) > 0.02 && (
          <div className="m-warn">Sous-total + TPS + TVQ = {money(sum)}, mais le total est {money(num(f.amount))}.</div>)}
        <label className="m-field"><span>Catégorie</span>
          <select value={f.category_id} disabled={!editable} onChange={ev => set('category_id', ev.target.value)}>
            <option value="">— Choisir —</option>{cats.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <div className="m-field"><span>Payé par</span>
          <div className="m-tabs" style={{ margin: 0 }}>
            <button type="button" disabled={!editable} className={`m-tab ${f.reimbursable ? 'on' : ''}`} onClick={() => set('reimbursable', true)}>Moi (à rembourser)</button>
            <button type="button" disabled={!editable} className={`m-tab ${!f.reimbursable ? 'on' : ''}`} onClick={() => set('reimbursable', false)}>Carte de l'entreprise</button>
          </div></div>
        {editable && <LinkPicker companyId={f.company_id} companyName={f.company_name} ticketId={f.ticket_id}
          onChange={v => setF(x => ({ ...x, ...v, _auto: false }))} />}
        <label className="m-field"><span>Note (ex. : avec qui était le repas)</span>
          <textarea value={f.note} disabled={!editable} onChange={ev => set('note', ev.target.value)} /></label>
        <div className="m-muted" style={{ fontSize: 13, marginBottom: 10 }}>Dépense de Simple IP : jamais refacturée au client, même si un client ou un ticket est lié.</div>
        {err && <div className="m-err">{err}</div>}
        {editable && <button className="m-btn green" disabled={busy} onClick={save}>{e.confirmed ? 'Enregistrer les changements' : 'Vérifié — enregistrer'}</button>}
        {editable && e.has_file && !reading && <button className="m-btn sec" style={{ marginTop: 8 }} disabled={busy}
          onClick={async () => { await mapi.post(`/receipts/${id}/reread`); load() }}>Relancer la lecture par Zéko</button>}
      </div>
    </div>
  )
}

export default function Receipt() {
  const { id } = useParams()
  return id ? <Edit id={id} /> : <Capture />
}
