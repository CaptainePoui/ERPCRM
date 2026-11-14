"""2026-11-14 (Philippe : « si tu copies Zoho on se retrouve avec les mêmes problèmes… jongle » ; GO pour SST, Talentech,
Garage du Coin) : reequilibrage d'un client d'apres la banque. Les vrais depots du client (lies a la banque, ou parts d'un
depot groupe) sont repris dans l'ordre et chacun paie la facture de sa periode (regle de la periode, TASK-042.21 : facture
la plus recente emise au plus tard le jour du depot, ou celle d'avant si le depot arrive dans ses 14 premiers jours et
qu'elle est ouverte ; le surplus aux plus vieilles ouvertes) ; ce qui reste d'un depot paie ensuite les plus vieilles
factures ouvertes (meme emises apres lui) ; le reste demeure en credit. Les paiements sans depot (facture perdue, troc,
credit) et les avoirs ne bougent pas. Rien n'est credite ; le total du par le client ne change pas.
Sauvegarde : /home/simpleip/backups/erpcrm_avant_reequilibrage_clients_20261114.sql
Usage : venv/bin/python rebalance_clients_by_period_20261114.py "Client 1" "Client 2" ... [--apply]"""
import asyncio, sys
from collections import defaultdict
from decimal import Decimal as D
from sqlalchemy import select, text
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.client_payment import ClientPayment, PaymentAllocation
APPLY = "--apply" in sys.argv
NAMES = [a for a in sys.argv[1:] if a != "--apply"]
async def plan_for(db, cid):
    invs = [list(r) for r in (await db.execute(text("""select i.id, i.number, i.issue_date, i.total from invoices i where i.company_id=:c
           and i.credit_of_id is null and i.status not in ('brouillon','annulee') order by i.issue_date, i.number"""), {"c": cid})).all()]
    bal = {i[0]: D(i[3]) for i in invs}
    # avoirs appliques et paiements sans depot : gardes tels quels
    # avoirs : seulement leur application (credit_allocations) -- le lien « avoir de la facture » n'est pas un reglement
    # (les compter deux fois laissait INV-111810 de Garage du Coin pour payee, 2026-11-14)
    for iid, v in (await db.execute(text("""select ca.invoice_id, sum(ca.amount) from credit_allocations ca join invoices i on i.id=ca.invoice_id
           where i.company_id=:c group by ca.invoice_id"""), {"c": cid})).all():
        if iid in bal: bal[iid] -= D(v)
    real = set((await db.execute(text("""select p.id from client_payments p where p.company_id=:c and p.status='confirmed' and p.method_code<>'troc'
           and (exists(select 1 from bank_transactions t where t.client_payment_id=p.id) or exists(select 1 from bank_deposit_splits s where s.client_payment_id=p.id))
           and not exists(select 1 from payment_allocations a where a.payment_id=p.id and a.from_credit)
           and not p.lost_invoice"""), {"c": cid})).scalars().all())   # « Facture perdue » : paie une facture de l'ancien logiciel, ne bouge pas
    for iid, v in (await db.execute(text("""select a.invoice_id, sum(a.amount_allocated) from payment_allocations a join client_payments p on p.id=a.payment_id
           where p.status='confirmed' and a.payment_id <> all(:r) and a.invoice_id = any(:i) group by a.invoice_id"""), {"r": list(real) or [None], "i": list(bal)})).all():
        bal[iid] -= D(v)
    pays = (await db.execute(text("select id, received_at, amount from client_payments where id = any(:r) order by received_at, created_at"), {"r": list(real) or [None]})).all()
    new = defaultdict(lambda: defaultdict(D)); left = {}
    for pid, d, a in pays:
        a = D(a); past = [i for i in invs if i[2] <= d]
        if past:
            L = past[-1]; P = past[-2] if len(past) > 1 else None
            t = P if (bal[L[0]] > 0 and P and bal[P[0]] > 0 and (d - L[2]).days <= 14) else (L if bal[L[0]] > 0 else next((i for i in reversed(past) if bal[i[0]] > 0), None))
            if t is not None:
                x = min(a, bal[t[0]]); bal[t[0]] -= x; a -= x; new[pid][t[0]] += x
            for i in past:
                if a <= 0: break
                if bal[i[0]] > 0:
                    x = min(a, bal[i[0]]); bal[i[0]] -= x; a -= x; new[pid][i[0]] += x
        left[pid] = a
    for pid, d, _ in pays:                      # surplus : plus vieilles factures ouvertes (credit applique)
        a = left[pid]
        for i in invs:
            if a <= 0: break
            if bal[i[0]] > 0:
                x = min(a, bal[i[0]]); bal[i[0]] -= x; a -= x; new[pid][i[0]] += x
        left[pid] = a
    num = {i[0]: i[1] for i in invs}
    return invs, real, new, bal, left, num
async def main():
    from app.api.v1.endpoints.payments import _recalculate_invoice_status
    async with AsyncSessionLocal() as db:
        for name in NAMES:
            cid = (await db.execute(text("select id from companies where name=:n"), {"n": name})).scalar_one()
            invs, real, new, bal, left, num = await plan_for(db, cid)
            unpaid = [(num[i], str(d), float(bal[i])) for i, _, d, _ in invs if bal[i] > D("0.004")]
            print(f"{name}: {len(real)} dépôts réels ; impayées après : {len(unpaid)} = {round(sum(u[2] for u in unpaid), 2)} $ ; crédit restant : {sum(left.values())} $")
            for u in unpaid: print("   ", *u)
            if not APPLY:
                continue
            for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id.in_(list(real))))).scalars().all():
                await db.delete(a)
            await db.flush()
            for pid, al in new.items():
                for iid, v in al.items():
                    if v > 0:
                        db.add(PaymentAllocation(payment_id=pid, invoice_id=iid, amount_allocated=v))
            for pid in real:
                cp = await db.get(ClientPayment, pid)
                if "rééquilibré selon la banque" not in (cp.notes or ""):
                    cp.notes = ((cp.notes or "") + " — rééquilibré selon la banque, règle de la période (2026-11-14)").strip(" —")
            await db.flush()
            for i in invs:
                await _recalculate_invoice_status(i[0], db)
            await db.commit()
            print("   appliqué")
asyncio.run(main())
