"""2026-11-13 : depot DEPOT M/C du 2023-02-07 (2 284,55 $) = les 5 paiements du 2023-02-06 restes sans depot ; reparti selon l historique. Usage : [--apply]"""
import asyncio, json, re, sys
from collections import defaultdict
from datetime import date
from decimal import Decimal as D
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankTransaction
from app.models.invoice import Invoice
from app.core.bank_matching import invoice_balances
Z = json.load(open("storage/zoho_payments/zoho_customerpayments_20261113.json"))
LOT = set(json.load(open("storage/zoho_payments/lot_20230207.json")))
async def main():
    from app.api.v1.endpoints.bank import create_split, SplitPartIn, AllocIn
    async with AsyncSessionLocal() as db:
        tx = (await db.execute(select(BankTransaction).where(BankTransaction.posted_date == date(2023, 2, 7), BankTransaction.amount == D("2284.55"),
                                                             BankTransaction.status == "unclassified"))).scalar_one()
        per = defaultdict(lambda: defaultdict(D))
        for p in Z["payments"]:
            if p["payment_id"] not in LOT:
                continue
            det = Z["details"].get(p["payment_id"]) or [{"invoice_number": n, "amount_applied": p["amount"]} for n in p["invoice_numbers"].split(",")]
            for x in det:
                n = re.sub(r"^\s*n[º°o]\s*", "", x["invoice_number"]).strip()
                inv = (await db.execute(select(Invoice).where(Invoice.number == n))).scalar_one()
                per[inv.company_id][inv.id] += D(str(x["amount_applied"])).quantize(D("0.01"))
        ids = [i for al in per.values() for i in al]
        paid = await invoice_balances(db, ids)
        tot = {i.id: i.total for i in (await db.execute(select(Invoice).where(Invoice.id.in_(ids)))).scalars().all()}
        over = [i for al in per.values() for i, v in al.items() if (paid.get(i) or 0) + v > tot[i] + D("0.005")]
        print("parts:", len(per), "; total:", sum(v for al in per.values() for v in al.values()), "; factures qui seraient trop payées:", len(over))
        if over or not "--apply" in sys.argv:
            return
        parts = [SplitPartIn(company_id=c, amount=float(sum(al.values())), proof="historique de paiement (dépôt de cartes du 2023-02-07)",
                             allocations=[AllocIn(invoice_id=i, amount=float(v)) for i, v in al.items()]) for c, al in per.items()]
        await create_split(db, tx, parts, "carte_credit")
        print("appliqué")
asyncio.run(main())
