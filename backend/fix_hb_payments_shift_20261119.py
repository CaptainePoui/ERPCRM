"""HB Architectes (Philippe 2026-11-19) : les paiements etaient places un mois trop tot (2 factures au debut du
service = mois en cours + mois suivant, normal). Chaque paiement passe sur la facture du mois d'avant ; le 16 novembre
paie octobre ; il reste seulement la facture du 14 novembre. L'avoir CN-00342 (mis par erreur sur INV-111900) est
annule ; CN-00343 (reste de septembre) est annule et refait sur la facture que paie maintenant le depot de 2,23 $.
  venv/bin/python fix_hb_payments_shift_20261119.py            # apercu (rien ecrit)
  venv/bin/python fix_hb_payments_shift_20261119.py --apply
"""
import asyncio, json, sys
from datetime import date
from decimal import Decimal as D
sys.path.insert(0, '.')
HB = 'ef068be7-ba0d-4201-8ffe-ee31d7842256'
BACKUP = '/tmp/claude-1000/-home-simpleip-erpcrm/18347b00-755b-4544-bdac-282bc9a30bdf/scratchpad/hb_backup_20261119.json'


async def main(apply):
    from sqlalchemy import select, delete
    import app.models  # noqa
    from app.core.database import AsyncSessionLocal
    from app.models.invoice import Invoice
    from app.models.client_payment import ClientPayment, PaymentAllocation, CreditAllocation
    from app.api.v1.endpoints.payments import _recalculate_invoice_status
    from app.api.v1.endpoints.invoices import credit_remainder, _get_inv
    async with AsyncSessionLocal() as db:
        invs = (await db.execute(select(Invoice).where(Invoice.company_id == HB, Invoice.credit_of_id.is_(None),
                Invoice.issue_date >= date(2026, 1, 14), Invoice.number != 'INV-111924').order_by(Invoice.issue_date, Invoice.number))).scalars().all()
        pays = (await db.execute(select(ClientPayment).where(ClientPayment.company_id == HB,
                ClientPayment.received_at >= date(2026, 1, 20)).order_by(ClientPayment.received_at))).scalars().all()
        allocs = (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id.in_([p.id for p in pays])))).scalars().all()
        cns = (await db.execute(select(Invoice).where(Invoice.number.in_(('CN-00342', 'CN-00343'))))).scalars().all()
        callocs = (await db.execute(select(CreditAllocation).where(CreditAllocation.credit_invoice_id.in_([c.id for c in cns])))).scalars().all()
        num = {i.id: i.number for i in invs}
        json.dump({'invoices': [[i.number, str(i.id), i.status] for i in invs],
                   'allocations': [[str(a.id), str(a.payment_id), str(a.invoice_id), str(a.amount_allocated)] for a in allocs],
                   'credits': [[c.number, str(c.id), c.status, c.notes] for c in cns],
                   'credit_allocations': [[str(a.id), str(a.credit_invoice_id), str(a.invoice_id), str(a.amount)] for a in callocs]},
                  open(BACKUP, 'w'), indent=1)
        print('invoices', [i.number for i in invs])
        print('payments', [(str(p.received_at), str(p.amount)) for p in pays])
        assert len(invs) == 12 and len(pays) == 11 and len(allocs) == 11 and len(cns) == 2, 'etat inattendu'
        # avoirs annules
        await db.execute(delete(CreditAllocation).where(CreditAllocation.credit_invoice_id.in_([c.id for c in cns])))
        for c in cns:
            c.status = 'annulee'
            c.notes = (c.notes or '') + ' — Annulé 2026-11-19 : paiements de HB décalés d\'un mois (pas de doublon).'
        # paiement k -> facture k (le plus ancien d'abord) ; la 12e (14 novembre) reste a payer
        by_pay = {a.payment_id: a for a in allocs}
        for p, inv in zip(pays, invs):
            a = by_pay[p.id]
            print(f'  {p.received_at} {p.amount} : {num[a.invoice_id]} -> {inv.number}')
            a.invoice_id = inv.id
            a.amount_allocated = min(D(p.amount), D(inv.total))
            assert a.amount_allocated == D(p.amount), 'paiement plus grand que la facture'
        await db.flush()
        for i in invs:
            await _recalculate_invoice_status(i.id, db)
        await db.flush()
        # le depot de 2,23 $ : son reste est credite (erreur de Philippe, pas du client)
        p223 = next(p for p in pays if D(p.amount) == D('2.23'))
        target = next(i for p, i in zip(pays, invs) if p.id == p223.id)
        inv = await _get_inv(target.id, db)
        rest = D(inv.total) - D('2.23')
        cn = await credit_remainder(db, inv, rest)
        print('  nouvel avoir', cn.number, cn.total, 'sur', inv.number)
        await db.flush()
        for i in invs:
            await db.refresh(i)
        print('etat :', [(i.number, i.status) for i in invs])
        if apply:
            await db.commit(); print('fait')
        else:
            await db.rollback(); print('apercu seulement')

asyncio.run(main('--apply' in sys.argv))
