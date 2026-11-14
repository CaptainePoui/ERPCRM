"""2026-11-13 : lot Elavon du 2026-02-26 (1 596,35 $) = Garage du Coin 321,90 (INV-111810/846/883/928) + Waterco 1 274,44
(INV-111820/855/896/945) + Simple IP inc. 0,01 (INV-111971), d'apres l'historique de paiement -> reparti (TASK-042.22).
Depot HB Architectes 52,78 $ du 2026-06-18 : INV-112122 -> INV-112076 (historique). Usage : [--apply]"""
import asyncio, json, sys
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankTransaction
from app.models.invoice import Invoice
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.core.bank_matching import invoice_balances
Z = json.load(open("storage/zoho_payments/zoho_customerpayments_20261113.json"))
async def main():
    from app.api.v1.endpoints.bank import create_split, SplitPartIn, AllocIn
    from app.api.v1.endpoints.payments import _recalculate_invoice_status
    async with AsyncSessionLocal() as db:
        lot = [p for p in Z["payments"] if p["date"] in ("2026-02-25", "2026-02-24", "2026-02-23", "2026-02-26")
               and str(D(str(p["amount"])).quantize(D("0.01"))) in ("321.90", "1274.44", "0.01")]
        per = defaultdict(lambda: defaultdict(D))
        for p in lot:
            det = Z["details"].get(p["payment_id"]) or [{"invoice_number": p["invoice_numbers"], "amount_applied": p["amount"]}]
            for x in det:
                inv = (await db.execute(select(Invoice).where(Invoice.number == x["invoice_number"]))).scalar_one()
                per[inv.company_id][inv.id] += D(str(x["amount_applied"])).quantize(D("0.01"))
        total = sum(v for al in per.values() for v in al.values())
        ids = [i for al in per.values() for i in al]
        paid = await invoice_balances(db, ids)
        tot = {i.id: i.total for i in (await db.execute(select(Invoice).where(Invoice.id.in_(ids)))).scalars().all()}
        over = [i for al in per.values() for i, v in al.items() if (paid.get(i) or 0) + v > tot[i] + D("0.005")]
        tx = (await db.execute(select(BankTransaction).where(BankTransaction.posted_date == date(2026, 2, 26), BankTransaction.amount == D("1596.35"),
                                                             BankTransaction.payee.like("ELAVON%")))).scalar_one()
        hb = (await db.execute(select(BankTransaction).where(BankTransaction.posted_date == date(2026, 6, 18), BankTransaction.amount == D("52.78"),
                                                             BankTransaction.payee.like("ELAVON%")))).scalar_one()
        i122 = (await db.execute(select(Invoice).where(Invoice.number == "INV-112122"))).scalar_one()
        i076 = (await db.execute(select(Invoice).where(Invoice.number == "INV-112076"))).scalar_one()
        print("lot :", len(lot), "paiements,", total, "$ (dépôt", tx.amount, tx.status, ") ; trop payées :", len(over), "; HB INV-112076 réglé :", paid.get(i076.id) or (await invoice_balances(db, [i076.id])).get(i076.id))
        if "--apply" not in sys.argv or over or total != tx.amount or tx.status != "unclassified":
            return
        parts = [SplitPartIn(company_id=c, amount=float(sum(al.values())), proof="historique de paiement (lot Elavon du 2026-02-26)",
                             allocations=[AllocIn(invoice_id=i, amount=float(v)) for i, v in al.items()]) for c, al in per.items()]
        await create_split(db, tx, parts, "elavon")
        for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == hb.client_payment_id))).scalars().all():
            if a.invoice_id == i122.id:
                a.invoice_id = i076.id
        cp = await db.get(ClientPayment, hb.client_payment_id)
        cp.notes = ((cp.notes or "") + " — factures corrigées selon l'historique de paiement (2026-11-13)").strip(" —")
        await db.flush()
        for i in (i122.id, i076.id):
            await _recalculate_invoice_status(i, db)
        await db.commit()
        print("appliqué")
asyncio.run(main())
