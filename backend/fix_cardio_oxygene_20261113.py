"""2026-11-13 (GO de Philippe) : derniers cas de la comparaison avec l'historique de paiement.
Centre de sante cardiovasculaire (suivre l'historique) : depot du 2024-05-29 -> INV-111037 ; depot du 2024-06-26 (254,07 $)
-> INV-000992, INV-000994, INV-000995 (13,63 chacune), INV-111091, INV-111138 (106,59 chacune) ; depot du 2024-07-02
(106,59 $, absent de l'historique) : son « Paiement anterieur » importe (sur INV-111037) retire, puis regle de la periode.
Oxygene (Philippe : « elle a paye 2 fois, ca s'en va en credit ») : depot du 2021-02-23 (131,65 $) -> facture encore ouverte
1557 (26,33 $, l'une des 5 de l'historique ; surplus a la plus vieille ouverte) + 105,32 $ en credit d'Oxygene.
Sauvegarde : /home/simpleip/backups/erpcrm_avant_cardio_oxygene_20261113.sql. Usage : ... [--apply]"""
import asyncio, sys
from decimal import Decimal as D
from datetime import date
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankTransaction
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.models.invoice import Invoice
from app.models.company import Company
APPLY = "--apply" in sys.argv
async def main():
    from app.api.v1.endpoints.bank import match_transaction, unmatch_transaction, MatchIn, AllocIn, _match_body
    from app.api.v1.endpoints.payments import _recalculate_invoice_status
    from app.core import bank_matching as bm
    async with AsyncSessionLocal() as db:
        inv = {i.number: i for i in (await db.execute(select(Invoice).where(Invoice.number.in_(
            ["INV-111037", "INV-111138", "INV-000992", "INV-000994", "INV-000995", "INV-111091", "1557"])))).scalars().all()}
        cardio = (await db.execute(select(Company).where(Company.name == "Centre de santé cardiovasculaire inc."))).scalar_one()
        oxy = (await db.execute(select(Company).where(Company.name.ilike("oxyg%")))).scalar_one()
        def tx_q(day, amt, st):
            return select(BankTransaction).where(BankTransaction.posted_date == day, BankTransaction.amount == amt, BankTransaction.status == st, BankTransaction.amount > 0)
        t0529 = (await db.execute(tx_q(date(2024, 5, 29), D("106.59"), "matched"))).scalar_one()
        t0626 = (await db.execute(tx_q(date(2024, 6, 26), D("254.07"), "unclassified"))).scalar_one()
        t0702 = (await db.execute(tx_q(date(2024, 7, 2), D("106.59"), "matched"))).scalar_one()
        toxy = (await db.execute(tx_q(date(2021, 2, 23), D("131.65"), "unclassified"))).scalar_one()
        p0702 = await db.get(ClientPayment, t0702.client_payment_id)
        assert p0702.source == "zoho_import", p0702.source
        print("plan : 07-02 retiré de INV-111037 puis règle de la période ; 05-29 INV-111138 -> INV-111037 ; 06-26 -> 5 factures ; Oxygène 1557 + crédit")
        if not APPLY:
            return
        # 1. 2024-07-02 : depot delie, son paiement importe (sans equivalent dans l'historique) retire
        await unmatch_transaction(t0702.id, db, None)
        for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == p0702.id))).scalars().all():
            await db.delete(a)
        await db.delete(await db.get(ClientPayment, p0702.id))
        # 2. 2024-05-29 -> INV-111037
        p0529 = t0529.client_payment_id
        for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == p0529))).scalars().all():
            a.invoice_id = inv["INV-111037"].id
        cp = await db.get(ClientPayment, p0529)
        cp.notes = ((cp.notes or "") + " — factures corrigées selon l'historique de paiement (2026-11-13)").strip(" —")
        await db.flush()
        for n in ("INV-111037", "INV-111138"):
            await _recalculate_invoice_status(inv[n].id, db)
        await db.commit()
        # 3. 2024-06-26 -> ses 5 factures
        await match_transaction(t0626.id, MatchIn(company_id=cardio.id, remember_payee=False, allocations=[
            AllocIn(invoice_id=inv[n].id, amount=a) for n, a in (("INV-000992", 13.63), ("INV-000994", 13.63), ("INV-000995", 13.63),
                                                                 ("INV-111091", 106.59), ("INV-111138", 106.59))]), db, None)
        # 4. 2024-07-02 : regle de la periode
        t = await db.get(BankTransaction, t0702.id)
        t.company_id, t.company_source = cardio.id, "manual"
        await db.commit()
        sug = await bm.best_exact(db, t)
        if sug:
            await match_transaction(t.id, _match_body(sug), db, None)
        print("07-02 ->", sug and (sug.get("number") or "crédit"), sug and sug.get("credit"))
        # 5. Oxygene : 1557 + le reste en credit
        await match_transaction(toxy.id, MatchIn(company_id=oxy.id, remember_payee=False, allocations=[AllocIn(invoice_id=inv["1557"].id, amount=26.33)]), db, None)
        print("appliqué")
asyncio.run(main())
