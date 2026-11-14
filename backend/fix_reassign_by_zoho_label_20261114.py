"""2026-11-14 (Philippe : « va voir dans Zoho… il me semble que j'ai attribué les paiements aux clients ») : depots de la
banque associes au mauvais client ou aux mauvaises factures ; retrouves par le libelle et la date notes dans l'historique de
paiement (Zoho). Chaque depot : association defaite (son paiement retire s'il venait de l'import ou de l'association),
puis reparti selon l'historique (un client ou plusieurs). Sauvegarde : /home/simpleip/backups/erpcrm_avant_reattribution_libelles_20261114.sql
Usage : venv/bin/python fix_reassign_by_zoho_label_20261114.py [--apply]"""
import asyncio, sys
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankTransaction, BankDepositSplit
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.models.invoice import Invoice
from app.core.bank_matching import invoice_balances
# (date, montant, mot du libelle, [(facture, montant)] selon l'historique)
FIX = [
    (date(2021, 1, 11), "371.66", "DEPOT MOBILE", [("1306", "60.37"), ("1322", "120.72"), ("1406", "63.54"), ("1407", "69.54"), ("1505", "57.49")]),
    (date(2021, 2, 23), "131.65", "DEPOT M/C", [("1468", "26.33"), ("1489", "26.33"), ("1510", "26.33"), ("1532", "26.33"), ("1557", "26.33")]),
    (date(2021, 2, 23), "26.33", "MAISON", [("1476", "26.33")]),
    (date(2021, 2, 23), "26.33", "MAISON", [("1496", "26.33")]),
    (date(2021, 2, 23), "26.33", "MAISON", [("1516", "26.33")]),
    (date(2021, 2, 23), "26.33", "MAISON", [("1540", "26.33")]),
    (date(2022, 1, 24), "352.80", "CREDIT VISA", [("INV-000265", "289.56"), ("INV-000271", "63.24")]),
    (date(2023, 12, 15), "509.64", "GBL VI", [("INV-000789", "82.50"), ("INV-000818", "82.50"), ("INV-000853", "82.50"), ("INV-000882", "262.14")]),
    (date(2024, 2, 26), "143.72", "GBL VI", [("INV-000962", "143.72")]),
    (date(2024, 5, 22), "143.72", "DEPOT MOBILE", [("INV-000943", "143.72")]),
]
async def main():
    from app.api.v1.endpoints.bank import unmatch_transaction, create_split, match_transaction, MatchIn, SplitPartIn, AllocIn
    from app.api.v1.endpoints.payments import _recalculate_invoice_status
    APPLY = "--apply" in sys.argv
    async with AsyncSessionLocal() as db:
        used = set()
        plan = []
        for day, amt, word, allocs in FIX:
            txs = (await db.execute(select(BankTransaction).where(BankTransaction.posted_date == day, BankTransaction.amount == D(amt),
                                                                  BankTransaction.amount > 0))).scalars().all()
            txs = [t for t in txs if word in f"{t.payee or ''} {t.description}".upper() and t.id not in used]
            keep = []                                   # un depot deja sur la facture que l'historique lui donne ne bouge pas
            for t in txs:
                on = set((await db.execute(select(Invoice.number).join(PaymentAllocation, PaymentAllocation.invoice_id == Invoice.id)
                                           .where(PaymentAllocation.payment_id == t.client_payment_id))).scalars().all()) if t.client_payment_id else set()
                if on & {"1591"}:
                    continue
                keep.append(t)
            txs = keep
            # pour les 4 x 26,33 : prendre d'abord ceux qui ne sont pas deja sur la bonne facture
            if not txs:
                print("INTROUVABLE", day, amt, word); return
            t = txs[0]; used.add(t.id)
            invs = [(await db.execute(select(Invoice).where(Invoice.number == n))).scalar_one() for n, _ in allocs]
            plan.append((t, invs, [D(a) for _, a in allocs]))
            print(day, amt, word, "->", ", ".join(f"{i.number} ({i.company_id})"[:30] for i in invs))
        if not APPLY:
            return
        from app.models.client_payment import PaymentDocument
        for t, invs, amts in plan:
            if t.status == "matched" and t.client_payment_id and len({i.company_id for i in invs}) == 1 and (await db.execute(
                    select(PaymentDocument).where(PaymentDocument.payment_id == t.client_payment_id))).first():
                # cheque attache (classe par Philippe) : le paiement est modifie sur place, le cheque reste
                cp = await db.get(ClientPayment, t.client_payment_id)
                old = [a.invoice_id for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == cp.id))).scalars().all()]
                for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == cp.id))).scalars().all():
                    await db.delete(a)
                await db.flush()
                payer = (await db.get(app.models.Company, cp.company_id)).name if cp.company_id else ""
                cp.company_id, cp.lost_invoice, cp.lost_invoice_number = invs[0].company_id, False, None
                cp.notes = f"Chèque de {payer} — factures selon l'historique de paiement (2026-11-14)"
                for i, a in zip(invs, amts):
                    db.add(PaymentAllocation(payment_id=cp.id, invoice_id=i.id, amount_allocated=a))
                t.company_id, t.company_source = invs[0].company_id, "manual"
                await db.flush()
                for i in set(old) | {i.id for i in invs}:
                    await _recalculate_invoice_status(i, db)
                await db.commit()
                print("modifié sur place (chèque gardé) :", t.posted_date, t.amount)
                continue
            pids = [x.client_payment_id for x in (await db.execute(select(BankDepositSplit).where(BankDepositSplit.bank_transaction_id == t.id))).scalars().all()]
            old_cp = t.client_payment_id
            old_created = t.payment_created
            if t.status == "matched":
                await unmatch_transaction(t.id, db, None)
            # un paiement importe (pas cree par l'association) reste apres « annuler » : il est retire (le depot le remplace)
            if old_cp and not old_created and not pids:
                cp = await db.get(ClientPayment, old_cp)
                if cp and cp.source == "zoho_import":
                    iids = [a.invoice_id for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == cp.id))).scalars().all()]
                    await db.delete(cp)
                    await db.flush()
                    for i in iids:
                        await _recalculate_invoice_status(i, db)
                    await db.commit()
            t = await db.get(BankTransaction, t.id)
            per = defaultdict(list)
            for i, a in zip(invs, amts):
                per[i.company_id].append(AllocIn(invoice_id=i.id, amount=float(a)))
            if len(per) == 1:
                cid = next(iter(per))
                await match_transaction(t.id, MatchIn(company_id=cid, remember_payee=False, allocations=per[cid]), db, None)
            else:
                await create_split(db, t, [SplitPartIn(company_id=c, amount=float(sum(D(str(x.amount)) for x in al)), allocations=al,
                                                       proof="historique de paiement") for c, al in per.items()], None)
        print("appliqué")
asyncio.run(main())
