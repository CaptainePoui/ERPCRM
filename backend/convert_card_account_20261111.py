"""TASK-044.10 (GO de Philippe 2026-11-11 « construis le compte Mastercard ») -- conversion ponctuelle.

Avant : chaque remboursement de carte (retrait BNC « MASTERCARD WORLD ELI », ou paiement groupe « Mastercard World Elite
****3364 ») = UN paiement fournisseur date du retrait, reparti sur les factures.
Apres : chaque facture est payee PAR LA CARTE a sa date (un paiement par facture, compte = la carte), et le retrait est un
REMBOURSEMENT de la carte, reparti sur ces achats exactement comme avant (memes montants, memes factures).
Puis : fournisseurs de ces factures = payes par la carte ; leurs factures encore ouvertes = payees par la carte (a rembourser).
Rien d'autre ne change : totaux payes par facture identiques (verifie), taxes intactes.
Usage : venv/bin/python convert_card_account_20261111.py [--apply]
"""
import sys, asyncio, csv
from decimal import Decimal
from sqlalchemy import select, or_
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankAccount, BankTransaction, CardRepaymentAllocation
from app.models.purchases import VendorPayment, VendorPaymentAllocation, Bill, Vendor
from app.core import card_account
from app.api.v1.endpoints.purchases import recalc_bill_status, _bill_balances

APPLY = "--apply" in sys.argv
CARD_NAME = "Mastercard World Elite ****3364"


async def main():
    async with AsyncSessionLocal() as db:
        card = (await db.execute(select(BankAccount).where(BankAccount.account_type == "credit_card"))).scalars().all()
        if len(card) != 1:
            print("Il faut exactement une carte de credit (creee par l'ecran ou l'API) :", [c.name for c in card]); return
        card = card[0]
        rows = (await db.execute(select(BankTransaction, VendorPayment).join(VendorPayment, VendorPayment.id == BankTransaction.vendor_payment_id)
                                 .where(or_(BankTransaction.payee.ilike("MASTERCARD%"), VendorPayment.payee_label.like("Mastercard%")))
                                 .order_by(BankTransaction.posted_date))).all()
        bills_before = {}
        per_bill = {}          # bill_id -> montant total paye par les remboursements
        parts = []             # (tx, bill_id, montant)
        for tx, gp in rows:
            for a in gp.allocations:
                per_bill[a.bill_id] = per_bill.get(a.bill_id, Decimal("0")) + a.amount
                parts.append((tx, a.bill_id, a.amount))
        bills = {b.id: b for b in (await db.execute(select(Bill).where(Bill.id.in_(per_bill.keys())))).scalars().all()}
        bills_before = await _bill_balances(db, list(per_bill.keys()))
        print(f"remboursements {len(rows)} ({sum(-t.amount for t, _ in rows)} $) ; factures {len(per_bill)} ; parts {len(parts)}")
        if not APPLY:
            print("essai a blanc : rien d'ecrit"); return
        with open(f"/home/simpleip/Simple_IP/remboursements_carte_avant_conversion_2026-11-11.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow(["retrait", "date", "montant", "paiement_groupe", "facture", "part"])
            for tx, b, amt in parts:
                w.writerow([tx.id, tx.posted_date, -tx.amount, tx.vendor_payment_id, b, amt])
        cps = {}
        for bid, total in per_bill.items():
            b = bills[bid]
            p = VendorPayment(payment_date=b.bill_date, vendor_id=b.vendor_id, amount=total, method=card_account.CARD_METHOD,
                              bank_account_id=card.id, source="card", notes=f"Payée par {card.name}", allocations=[])
            p.allocations.append(VendorPaymentAllocation(bill_id=bid, amount=total))
            db.add(p); cps[bid] = p
        await db.flush()
        for tx, bid, amt in parts:
            db.add(CardRepaymentAllocation(bank_transaction_id=tx.id, card_account_id=card.id, vendor_payment_id=cps[bid].id, amount=amt))
        for tx, gp in rows:
            tx.vendor_payment_id, tx.card_account_id, tx.payment_created = None, card.id, False
            if tx.vendor_source in ("rule", "match", "name"):
                tx.vendor_id, tx.vendor_source = None, None
            await db.flush()
            await db.delete(gp)
        await db.flush()
        for bid in per_bill:
            await recalc_bill_status(db, bid)
        after = await _bill_balances(db, list(per_bill.keys()))
        diff = [b for b in per_bill if bills_before.get(b) != after.get(b)]
        assert not diff, f"reglé change sur {len(diff)} factures"
        # fournisseurs payes par la carte, et leurs factures encore ouvertes
        vids = {bills[b].vendor_id for b in per_bill}
        for v in (await db.execute(select(Vendor).where(Vendor.id.in_(vids)))).scalars().all():
            v.default_card_account_id = card.id
        await db.flush()
        n_open = 0
        for b in (await db.execute(select(Bill).where(Bill.vendor_id.in_(vids), Bill.status != "payee", Bill.status != "brouillon"))).scalars().all():
            if await card_account.pay_bill_by_card(db, b):
                await recalc_bill_status(db, b.id); n_open += 1
        added = await card_account.allocate(db, card.id)
        s = await card_account.summary(db, card)
        await db.commit()
        print(f"fait : {len(cps)} factures payees par la carte, {len(parts)} parts, {len(vids)} fournisseurs ; "
              f"factures ouvertes payees par la carte : {n_open} ; parts ajoutees : {added}")
        print(f"a rembourser {s['to_repay']} $ ({s['open_count']} achats) ; rembourse {s['repaid_total']} $ ; non reparti {s['unassigned']} $")

asyncio.run(main())
