"""TASK-059.1 (Philippe 2026-11-16) : remettre les paiements sur la facture de leur periode (regle de la periode,
bank_matching.period_plan / TASK-042.21 : la facture du mois ; jusqu'a 14 jours apres la facture suivante, la facture
d'avant si elle est encore ouverte), pour retrouver le mois saute. Date d'un cheque = date ecrite sur le cheque.
Fixes (jamais deplaces) : avoirs, paiements par troc, paiements « Facture perdue » (ancien logiciel -- ils ne paient
jamais une facture d'ERPCRM), remboursements. Sauvegarde : /home/simpleip/backups/erpcrm_avant_paiements_par_periode_20261116.sql

    venv/bin/python reallocate_by_period_20261116.py          # a blanc : montre ce qui change
    venv/bin/python reallocate_by_period_20261116.py --apply  # applique
"""
import asyncio, re, shutil, sys, uuid
import datetime as dt
from decimal import Decimal
from itertools import combinations
from sqlalchemy import select, delete
from app.core.database import AsyncSessionLocal
from app.core import clock
from app.core.bank_matching import LATE_DAYS
from app.models.company import Company
from app.models.invoice import Invoice
from app.models.client_payment import ClientPayment, PaymentAllocation, CreditAllocation, PaymentDocument
from app.api.v1.endpoints.payments import _recalculate_invoice_status

D0 = Decimal(0)
APPLY = "--apply" in sys.argv
COMPANIES = ["PAD", "Garage Du Coin", "Resto Bar le 103", "Remorque 125", "SST CONSTRUCTION 2016 INC", "Talentech",
             "Les Jardins Bleu & Or", "Mc Crystal", "Centre de santé cardiovasculaire inc.", "HB Architectes inc."]
# Cheque 20493 de Remorque 125 (172,12 $, date 2026-10-15), photo envoyee a Zeko le 2026-11-16, depose le 2026-10-26
ZEKO_CHEQUE = ("Remorque 125", dt.date(2026, 10, 26), Decimal("172.12"), dt.date(2026, 10, 15),
               "/home/simpleip/erpcrm/backend/storage/zeko_images/4ce1c821-120e-4443-84ee-fa6d5b1a0693.jpg")


def target_of(invs, bal, day):                      # = bank_matching._target
    if not invs or not bal:
        return None
    latest = invs[0]
    if latest.id in bal:
        prev = invs[1] if len(invs) > 1 else None
        if prev is not None and prev.id in bal and (day - latest.issue_date).days <= LATE_DAYS:
            return prev
        return latest
    return next(i for i in invs if i.id in bal)


def plan(all_invs, rem, amount, day):               # = bank_matching.period_plan, une compagnie, etat simule
    invs = sorted([i for i in all_invs if i.issue_date <= day], key=lambda i: (i.issue_date, i.number), reverse=True)
    bal = {i.id: rem[i.id] for i in invs if rem[i.id] > 0}
    opened = [i for i in invs if i.id in bal]
    t = target_of(invs, bal, day)
    if t is None:
        return [], amount
    if bal[t.id] == amount:
        return [(t, amount)], D0
    run = D0
    for k, inv in enumerate(opened[:12]):
        run += bal[inv.id]
        if run == amount and k > 0:
            return [(i, bal[i.id]) for i in opened[:k + 1]], D0
        if run > amount:
            break
    others = [i for i in opened if i.id != t.id][:24]
    found = {}
    for i in others:
        if bal[i.id] == amount:
            found[(i.id,)] = [i]
    for r in (1, 2):
        for combo in combinations(others, r):
            if bal[t.id] + sum(bal[i.id] for i in combo) == amount:
                found[tuple(sorted([t.id] + [i.id for i in combo]))] = [t, *combo]
    if len(found) == 1:
        return [(i, bal[i.id]) for i in next(iter(found.values()))], D0
    if amount <= bal[t.id]:
        return [(t, amount)], D0
    combo, left = [(t, bal[t.id])], amount - bal[t.id]
    for inv in sorted((i for i in invs if i.id in bal and i.id != t.id), key=lambda i: (i.issue_date, i.number)):
        if left <= 0:
            break
        take = min(bal[inv.id], left)
        combo.append((inv, take))
        left -= take
    return combo, left


async def company_plan(db, cid, name):
    invs = (await db.execute(select(Invoice).where(Invoice.company_id == cid, Invoice.credit_of_id.is_(None),
            Invoice.status.not_in(["brouillon", "annulee"]), Invoice.total > 0))).scalars().all()
    ids = [i.id for i in invs]
    rem = {i.id: Decimal(i.total) for i in invs}
    for ca in (await db.execute(select(CreditAllocation).where(CreditAllocation.invoice_id.in_(ids)))).scalars().all():
        rem[ca.invoice_id] -= Decimal(ca.amount)
    for a in (await db.execute(select(PaymentAllocation).join(ClientPayment, ClientPayment.id == PaymentAllocation.payment_id)
              .where(PaymentAllocation.invoice_id.in_(ids), ClientPayment.method_code == "troc"))).scalars().all():
        rem[a.invoice_id] -= Decimal(a.amount_allocated)
    pays = (await db.execute(select(ClientPayment).where(ClientPayment.company_id == cid, ClientPayment.status == "confirmed",
            ClientPayment.method_code != "troc", ClientPayment.lost_invoice.is_(False))
            .order_by(ClientPayment.received_at, ClientPayment.created_at))).scalars().all()
    docs = {}
    for pid, fn in (await db.execute(select(PaymentDocument.payment_id, PaymentDocument.original_name).where(
            PaymentDocument.payment_id.in_([p.id for p in pays]), PaymentDocument.kind == "cheque"))).all():
        m = re.search(r"(\d{4}-\d{2}-\d{2})", fn or "")
        if m:
            docs[pid] = dt.date.fromisoformat(m.group(1))
    zeko_pid = None
    for p in pays:
        if (name, p.received_at, Decimal(p.amount)) == ZEKO_CHEQUE[:3] and p.id not in docs:
            docs[p.id] = ZEKO_CHEQUE[3]
            zeko_pid = p.id

    def eff(p):
        d = docs.get(p.id)
        return min(d, p.received_at) if d and p.received_at else (d or p.received_at or p.created_at.date())

    new = []                    # (payment_id, invoice, montant, du_credit)
    credit = []                 # [(payment_id, reste)]
    events = sorted([(i.issue_date, 0, i) for i in invs] + [(eff(p), 1, p) for p in pays], key=lambda e: (e[0], e[1]))
    for day, kind, obj in events:
        if kind == 0:           # facture emise : le credit du client la paie (plus vieux credit d'abord)
            while credit and rem[obj.id] > 0:
                pid, left = credit[0]
                take = min(left, rem[obj.id])
                rem[obj.id] -= take
                new.append((pid, obj, take, True))
                credit[0] = (pid, left - take)
                if credit[0][1] <= 0:
                    credit.pop(0)
            continue
        combo, left = plan(invs, rem, Decimal(obj.amount), day)
        for inv, amt in combo:
            rem[inv.id] -= amt
            new.append((obj.id, inv, amt, False))
        if left > 0:
            credit.append((obj.id, left))
    return invs, pays, new, rem, credit, zeko_pid


async def main():
    today = clock.today()
    async with AsyncSessionLocal() as db:
        for name in COMPANIES:
            cid = (await db.execute(select(Company.id).where(Company.name == name))).scalar_one()
            invs, pays, new, rem, credit, zeko_pid = await company_plan(db, cid, name)
            # verifications : aucune facture trop payee, aucun paiement depasse
            assert all(v >= 0 for v in rem.values()), (name, "facture trop payee")
            per_pay = {}
            for pid, _i, amt, _c in new:
                per_pay[pid] = per_pay.get(pid, D0) + amt
            for p in pays:
                assert per_pay.get(p.id, D0) <= Decimal(p.amount), (name, "paiement depasse", p.id)
            open_late = sorted([(i, rem[i.id]) for i in invs if rem[i.id] > Decimal("0.004") and not i.barter_settlement
                                and i.due_date and i.due_date < today], key=lambda x: x[0].issue_date)
            print(f"{name}: {len(new)} repartitions ; en retard {sum(b for _, b in open_late):.2f} : "
                  + ", ".join(f"{i.number} ({i.issue_date:%Y-%m}) {b:.2f}" for i, b in open_late)
                  + (f" ; credit {sum(l for _, l in credit):.2f}" if credit else ""))
            if not APPLY:
                continue
            all_pay_ids = (await db.execute(select(ClientPayment.id).where(ClientPayment.company_id == cid,
                           ClientPayment.method_code != "troc"))).scalars().all()
            await db.execute(delete(PaymentAllocation).where(PaymentAllocation.payment_id.in_(all_pay_ids)))
            await db.flush()
            for pid, inv, amt, from_credit in new:
                db.add(PaymentAllocation(payment_id=pid, invoice_id=inv.id, amount_allocated=amt, from_credit=from_credit))
            if zeko_pid:
                fname = f"{uuid.uuid4()}.jpg"
                shutil.copyfile(ZEKO_CHEQUE[4], f"/home/simpleip/erpcrm/backend/storage/payment_documents/{fname}")
                db.add(PaymentDocument(payment_id=zeko_pid, kind="cheque", filename=fname,
                                       original_name=f"cheque_{ZEKO_CHEQUE[3].isoformat()}.jpg"))
            await db.flush()
            for inv in invs:
                await _recalculate_invoice_status(inv.id, db)
            await db.flush()
        if APPLY:
            await db.commit()
            print("applique")
        else:
            await db.rollback()
            print("a blanc : rien n'est ecrit")


if __name__ == "__main__":
    asyncio.run(main())
