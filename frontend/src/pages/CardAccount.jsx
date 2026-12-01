// TASK-044.10 : compte de la carte de credit (Philippe 2026-11-11 : « payés par ma carte mais pas remboursés… un
// concept qui nous permettrait de comprendre que c'est payé par ma carte »). A rembourser = achats payes par la carte,
// pas encore couverts par un remboursement (retrait de banque), plus vieux d'abord.
import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../services/api'
import { useLiveRefresh, BANK_TABLES } from '../services/live'
import { C, EMPTY, fmtMoney, Dropdown, MenuItem } from './Bank'

const card = { background: 'var(--c-card, rgba(255,255,255,.03))', border: `1px solid ${C.border}`, borderRadius: 12, padding: 20 }
const th = { padding: '8px', fontWeight: 600, fontSize: 11, textTransform: 'uppercase', letterSpacing: '.04em', color: C.muted, textAlign: 'left', borderBottom: `1px solid ${C.border}` }
const td = { padding: '8px', borderBottom: `1px solid ${C.border}`, fontSize: 13 }
const r = { textAlign: 'right' }

function Stat({ label, value, color, hint }) {
  return (
    <div style={{ ...card, padding: 16, flex: 1, minWidth: 180 }} title={hint}>
      <div style={{ fontSize: 12, color: C.muted }}>{label}</div>
      <div style={{ fontSize: 22, fontWeight: 700, color, marginTop: 4 }}>{value}</div>
    </div>
  )
}

export default function CardAccount({ account, accounts, onEdit, top }) {
  const navigate = useNavigate()
  const [data, setData] = useState(null)
  const [open, setOpen] = useState({})          // remboursement deplie -> achats couverts
  const load = () => api.get(`/v1/bank/cards/${account.id}`).then(x => setData(x.data))
  useEffect(() => { load() }, [account.id])
  useLiveRefresh(BANK_TABLES, load)          // TASK-058 : remboursement associe, achat ajoute

  async function toggle(t) {
    if (open[t.id]) { setOpen(o => ({ ...o, [t.id]: undefined })); return }
    const x = await api.get(`/v1/bank/cards/${account.id}/repayments/${t.id}`)
    setOpen(o => ({ ...o, [t.id]: x.data }))
  }
  const goCharge = c => c.kind === 'expense' ? navigate(`/purchases/expenses?open=${c.id}`) : c.bill_id && navigate(`/purchases/bills/${c.bill_id}`)

  return (
    <div className="page">
      {top}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap', marginBottom: 20 }}>
        <div>
          <Dropdown label={account.name} buttonStyle={{ fontSize: 22, fontWeight: 700 }}>
            {accounts.map(a => <MenuItem key={a.id} active={a.id === account.id} onClick={() => navigate(`/bank/${a.id}`)}>{a.name}</MenuItem>)}
          </Dropdown>
          <div style={{ fontSize: 13, color: C.muted, marginTop: 4 }}>
            Carte de crédit{account.account_last4 ? ` · xxxx${account.account_last4}` : ''} · remboursée par les retraits « {account.repayment_payee || EMPTY} »
          </div>
        </div>
        <button className="btn-secondary" onClick={onEdit}>Modifier</button>
      </div>

      {!data ? <div className="loading">Chargement...</div> : <>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
          <Stat label="À te rembourser" value={fmtMoney(data.to_repay)} color={data.to_repay > 0 ? C.red : C.green}
            hint="Achats payés par la carte qui ne sont pas encore couverts par un remboursement" />
          <Stat label="Achats pas encore remboursés" value={data.open_count} />
          <Stat label="Déjà remboursé (total)" value={fmtMoney(data.repaid_total)} />
          {data.unassigned > 0 && <Stat label="Remboursé sans achat connu" value={fmtMoney(data.unassigned)} color="#D97706"
            hint="Remboursements plus gros que les achats entrés avant eux : ils seront répartis dès que les factures manquantes seront ajoutées" />}
        </div>

        <div style={{ ...card, marginBottom: 16 }}>
          <div style={{ fontWeight: 700, marginBottom: 8 }}>À rembourser — achats payés par la carte, du plus vieux au plus récent</div>
          {data.open.length === 0 ? <div style={{ color: C.muted, fontSize: 13 }}>Tout est remboursé.</div> :
            <table style={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead><tr><th style={th}>Date</th><th style={th}>Fournisseur</th><th style={th}>Achat</th><th style={{ ...th, ...r }}>Montant</th><th style={{ ...th, ...r }}>Déjà remboursé</th><th style={{ ...th, ...r }}>À rembourser</th></tr></thead>
              <tbody>
                {data.open.map(c => (
                  <tr key={c.id} onClick={() => goCharge(c)} style={{ cursor: 'pointer' }}>
                    <td style={td}>{c.date}</td><td style={td}>{c.vendor || EMPTY}</td>
                    <td style={{ ...td, color: C.link }}>{c.kind === 'expense' ? 'Dépense — ' : ''}{c.label}</td>
                    <td style={{ ...td, ...r }}>{fmtMoney(c.amount)}</td>
                    <td style={{ ...td, ...r, color: C.muted }}>{c.reimbursed ? fmtMoney(c.reimbursed) : EMPTY}</td>
                    <td style={{ ...td, ...r, fontWeight: 600 }}>{fmtMoney(c.remaining)}</td>
                  </tr>
                ))}
                <tr><td style={{ ...td, fontWeight: 700 }} colSpan={5}>Total à te rembourser</td><td style={{ ...td, ...r, fontWeight: 700 }}>{fmtMoney(data.to_repay)}</td></tr>
              </tbody>
            </table>}
        </div>

        <div style={card}>
          <div style={{ fontWeight: 700, marginBottom: 8 }}>Remboursements (retraits du compte de banque)</div>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr><th style={th}>Date</th><th style={th}>Retrait</th><th style={{ ...th, ...r }}>Montant</th><th style={{ ...th, ...r }}>Réparti sur des achats</th><th style={{ ...th, ...r }}>Sans achat connu</th></tr></thead>
            <tbody>
              {data.repayments.map(t => (
                <FragmentRow key={t.id} t={t} detail={open[t.id]} onToggle={() => toggle(t)} onCharge={goCharge} />
              ))}
            </tbody>
          </table>
        </div>
      </>}
    </div>
  )
}

function FragmentRow({ t, detail, onToggle, onCharge }) {
  return <>
    <tr onClick={onToggle} style={{ cursor: 'pointer' }} title="Voir les achats couverts par ce remboursement">
      <td style={td}>{detail ? '▾ ' : '▸ '}{t.date}</td><td style={{ ...td, color: C.muted }}>{t.description}</td>
      <td style={{ ...td, ...r, fontWeight: 600 }}>{fmtMoney(t.amount)}</td>
      <td style={{ ...td, ...r }}>{fmtMoney(t.assigned)}</td>
      <td style={{ ...td, ...r, color: t.unassigned > 0 ? '#D97706' : C.faint }}>{t.unassigned > 0 ? fmtMoney(t.unassigned) : EMPTY}</td>
    </tr>
    {detail && detail.map(c => (
      <tr key={c.id} onClick={() => onCharge(c)} style={{ cursor: 'pointer', background: 'rgba(255,255,255,.02)' }}>
        <td style={{ ...td, paddingLeft: 28, color: C.muted }}>{c.date}</td>
        <td style={{ ...td, color: C.link }}>{c.vendor ? `${c.vendor} — ` : ''}{c.kind === 'expense' ? 'Dépense — ' : ''}{c.label}</td>
        <td style={{ ...td, ...r, color: C.muted }}>{fmtMoney(c.amount)}</td>
        <td style={{ ...td, ...r }}>{fmtMoney(c.part)}</td><td style={td}></td>
      </tr>
    ))}
  </>
}
