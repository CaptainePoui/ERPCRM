// Réponse du client à un devis, depuis le lien du courriel, sans connexion (TASK-005.40, 2026-12-04).
// Le clic sur « Accepter » / « Refuser » du courriel ouvre cette page : rien n'est fait avant la confirmation (un antivirus
// de courriel qui ouvre les liens n'accepte jamais rien tout seul).
import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import axios from 'axios'
import DocumentView from '../components/DocumentView'

const pub = axios.create({ baseURL: '/api' })
const money = v => `${Number(v || 0).toFixed(2).replace('.', ',')} $`

export default function DevisReponse() {
  const { token } = useParams()
  const [params] = useSearchParams()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [choice, setChoice] = useState(params.get('choix') === 'refuser' ? 'refuser' : 'accepter')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(null)

  useEffect(() => {
    pub.get(`/v1/public/devis/${token}`).then(r => setData(r.data))
      .catch(e => setError(e.response?.data?.detail || 'Ce lien ne fonctionne pas.'))
  }, [token])

  async function send() {
    setBusy(true); setError(null)
    try {
      if (choice === 'accepter') {
        const r = await pub.post(`/v1/public/devis/${token}/accept`)
        setDone({ kind: 'accepte', ...r.data })
      } else {
        await pub.post(`/v1/public/devis/${token}/refuse`, { reason: reason.trim() || null })
        setDone({ kind: 'refuse' })
      }
    } catch (e) {
      setError(e.response?.data?.detail || 'La réponse n\'a pas pu être enregistrée. Réessayez ou répondez au courriel.')
    } finally { setBusy(false) }
  }

  const page = { minHeight: '100vh', background: '#f1f5f9', color: '#0f172a', fontFamily: 'Inter, Arial, sans-serif', padding: '24px 16px' }
  const card = { maxWidth: 880, margin: '0 auto', background: '#fff', borderRadius: 10, boxShadow: '0 2px 12px rgba(0,0,0,.08)', padding: 24 }
  const btn = (bg, fg, border) => ({ background: bg, color: fg, border: border || 'none', borderRadius: 6, padding: '12px 26px', fontSize: 15, fontWeight: 700, cursor: 'pointer' })

  if (error && !data) return <div style={page}><div style={card}><h2 style={{ marginTop: 0 }}>Devis</h2><p>{error}</p></div></div>
  if (!data) return <div style={page}><div style={card}>Chargement…</div></div>

  return (
    <div style={page}>
      <div style={card}>
        <h2 style={{ marginTop: 0, marginBottom: 4 }}>Devis {data.number}</h2>
        <div style={{ color: '#475569', marginBottom: 18 }}>{data.company} · Total {money(data.total)} · valide jusqu'au {data.valid_until}</div>

        {done ? (
          done.kind === 'accepte' ? (
            <div style={{ background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 8, padding: 16 }}>
              <strong>Merci ! Le devis est accepté.</strong>
              <div style={{ marginTop: 6 }}>
                {done.invoice_sent ? `La facture ${done.invoice_number} vous a été envoyée à ${data.email}.` : `La facture ${done.invoice_number} est préparée ; nous vous l'enverrons sous peu.`}
                {' '}Nous communiquerons avec vous pour la suite.
              </div>
            </div>
          ) : (
            <div style={{ background: '#f8fafc', border: '1px solid #cbd5e1', borderRadius: 8, padding: 16 }}>
              <strong>Votre réponse est enregistrée.</strong>
              <div style={{ marginTop: 6 }}>Merci d'avoir pris le temps de répondre. Pour un devis différent, répondez simplement au courriel.</div>
            </div>
          )
        ) : data.closed ? (
          <div style={{ background: '#f8fafc', border: '1px solid #cbd5e1', borderRadius: 8, padding: 16 }}>{data.closed}</div>
        ) : (
          <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 16 }}>
            <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
              <button onClick={() => setChoice('accepter')} style={choice === 'accepter' ? btn('#059669', '#fff') : btn('#fff', '#059669', '1px solid #059669')}>✓ Accepter</button>
              <button onClick={() => setChoice('refuser')} style={choice === 'refuser' ? btn('#b91c1c', '#fff') : btn('#fff', '#b91c1c', '1px solid #b91c1c')}>✕ Refuser</button>
            </div>
            {choice === 'accepter' ? (
              <p style={{ margin: '0 0 14px' }}>En confirmant, vous acceptez le devis {data.number} ({money(data.total)}). La facture vous sera envoyée à <strong>{data.email}</strong>.</p>
            ) : (
              <>
                <p style={{ margin: '0 0 8px' }}>Pouvez-vous nous dire pourquoi ? (facultatif)</p>
                <textarea value={reason} onChange={e => setReason(e.target.value)} rows={3} maxLength={2000}
                  style={{ width: '100%', boxSizing: 'border-box', padding: 8, borderRadius: 6, border: '1px solid #cbd5e1', fontFamily: 'inherit', marginBottom: 14 }} />
              </>
            )}
            {error && <div style={{ color: '#b91c1c', marginBottom: 10 }}>{error}</div>}
            <button disabled={busy} onClick={send} style={choice === 'accepter' ? btn('#059669', '#fff') : btn('#b91c1c', '#fff')}>
              {busy ? '…' : choice === 'accepter' ? 'Confirmer l\'acceptation' : 'Confirmer le refus'}
            </button>
            <p style={{ fontSize: 13, color: '#64748b', marginBottom: 0 }}>Une question, ou un devis à ajuster ? Répondez simplement au courriel du devis.</p>
          </div>
        )}

        <div style={{ marginTop: 22 }}><DocumentView html={data.html} /></div>
      </div>
    </div>
  )
}
