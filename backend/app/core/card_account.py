"""TASK-044.10 : compte de carte de credit (Philippe 2026-11-11 : « tout le reste de mes depenses est paye par ma
carte de credit… payes par ma carte mais pas rembourses ; il faudrait un concept qui nous permette de comprendre que
c'est paye par ma carte » -- GO « construis le compte Mastercard »).

- Un ACHAT paye par la carte = un paiement fournisseur ou une depense dont le compte (bank_account_id) est la carte
  (bank_accounts.account_type = 'credit_card'), a la date de l'achat. Le fournisseur est paye ; la facture aussi.
- Un REMBOURSEMENT = un retrait du compte de banque qui paie la carte (bank_transactions.card_account_id).
- Chaque remboursement couvre les achats encore non rembourses, du plus vieux au plus recent, jamais un achat date
  apres lui (« assure-toi que je ne me rembourse pas plus, mais aussi pas moins ») : card_repayment_allocations.
- A rembourser = achats - parts remboursees. Un remboursement plus gros que les achats connus garde un reste « non
  reparti » (factures pas encore entrees, ex. Amazon) : il sera reparti des qu'un achat date avant lui sera ajoute.
"""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select, func, delete

from app.models.bank_account import BankAccount, BankTransaction, CardRepaymentAllocation
from app.models.purchases import VendorPayment, VendorPaymentAllocation, Expense, Bill, Vendor

ZERO = Decimal("0")
CARD_METHOD = "Carte de crédit"
# 2026-11-14 (Philippe : kilométrage et dépenses payées de sa poche, remboursés par virement Interac quand il a besoin
# d'argent) : un compte « remboursement » fonctionne comme la carte -- dépenses payées pour l'entreprise, remboursements,
# reste à rembourser. Les deux types partagent toute la mécanique ci-dessous.
OWED_TYPES = ("credit_card", "reimbursement")


async def card_accounts(db) -> list[BankAccount]:
    return list((await db.execute(select(BankAccount).where(BankAccount.account_type.in_(OWED_TYPES))
                                  .order_by(BankAccount.name))).scalars().all())


async def is_card(db, account_id) -> bool:
    if not account_id:
        return False
    acc = await db.get(BankAccount, account_id)
    return bool(acc and acc.account_type in OWED_TYPES)


async def card_for_withdrawal(db, tx: BankTransaction) -> BankAccount | None:
    """Carte remboursee par ce retrait : le beneficiaire contient le « beneficiaire des remboursements » de la carte."""
    if tx.amount >= 0:
        return None
    text = f"{tx.payee or ''} {tx.description or ''}".lower()
    hits = [c for c in await card_accounts(db) if c.is_active and c.repayment_payee and c.repayment_payee.strip().lower() in text]
    return hits[0] if len(hits) == 1 else None


async def _reimbursed(db, card_id) -> tuple[dict, dict, dict]:
    """Parts deja remboursees : par paiement, par depense, et par retrait."""
    rows = (await db.execute(select(CardRepaymentAllocation).where(CardRepaymentAllocation.card_account_id == card_id))).scalars().all()
    by_vp, by_exp, by_tx = {}, {}, {}
    for a in rows:
        if a.vendor_payment_id:
            by_vp[a.vendor_payment_id] = by_vp.get(a.vendor_payment_id, ZERO) + a.amount
        else:
            by_exp[a.expense_id] = by_exp.get(a.expense_id, ZERO) + a.amount
        by_tx[a.bank_transaction_id] = by_tx.get(a.bank_transaction_id, ZERO) + a.amount
    return by_vp, by_exp, by_tx


async def charges(db, card_id) -> list[dict]:
    """Achats payes par la carte, du plus vieux au plus recent, avec ce qui en est rembourse."""
    by_vp, by_exp, _ = await _reimbursed(db, card_id)
    out = []
    vps = (await db.execute(select(VendorPayment).where(VendorPayment.bank_account_id == card_id))).scalars().all()
    bills_of: dict = {}
    for pid, bid, num in (await db.execute(select(VendorPaymentAllocation.payment_id, Bill.id, Bill.bill_number)
                                           .join(Bill, Bill.id == VendorPaymentAllocation.bill_id)
                                           .join(VendorPayment, VendorPayment.id == VendorPaymentAllocation.payment_id)
                                           .where(VendorPayment.bank_account_id == card_id))).all():
        bills_of.setdefault(pid, []).append((bid, num))
    for p in vps:
        bills = bills_of.get(p.id, [])
        r = by_vp.get(p.id, ZERO)
        out.append({"kind": "payment", "id": p.id, "date": p.payment_date, "amount": p.amount, "reimbursed": r, "remaining": p.amount - r,
                    "vendor": p.vendor.name if p.vendor else p.payee_label, "bill_id": bills[0][0] if len(bills) == 1 else None,
                    "label": "Facture " + ", ".join(b[1] or "" for b in bills) if bills else (p.notes or "Paiement"), "created_at": p.created_at})
    exps = (await db.execute(select(Expense).where(Expense.bank_account_id == card_id))).scalars().all()
    for e in exps:
        r = by_exp.get(e.id, ZERO)
        out.append({"kind": "expense", "id": e.id, "date": e.expense_date, "amount": e.total, "reimbursed": r, "remaining": e.total - r,
                    "vendor": e.vendor.name if e.vendor else None, "bill_id": None, "label": e.description or "Dépense", "created_at": e.created_at})
    out.sort(key=lambda c: (c["date"], c["created_at"] or datetime.min.replace(tzinfo=timezone.utc), str(c["id"])))
    return out


async def repayments(db, card_id) -> list[BankTransaction]:
    return list((await db.execute(select(BankTransaction).where(BankTransaction.card_account_id == card_id)
                                  .order_by(BankTransaction.posted_date, BankTransaction.id))).scalars().all())


async def allocate(db, card_id) -> int:
    """Repartit ce qui reste de chaque remboursement sur les achats non rembourses dates avant lui, plus vieux
    d'abord. Ne touche jamais aux parts deja faites. Ne fait pas le commit. Rend le nombre de parts ajoutees."""
    open_charges = [c for c in await charges(db, card_id) if c["remaining"] > 0]
    _, _, by_tx = await _reimbursed(db, card_id)
    n = 0
    for tx in await repayments(db, card_id):
        room = -Decimal(tx.amount) - by_tx.get(tx.id, ZERO)
        for c in open_charges:
            if room <= 0:
                break
            if c["remaining"] <= 0 or c["date"] > tx.posted_date:
                continue
            part = min(room, c["remaining"])
            db.add(CardRepaymentAllocation(bank_transaction_id=tx.id, card_account_id=card_id, amount=part,
                                           vendor_payment_id=c["id"] if c["kind"] == "payment" else None,
                                           expense_id=c["id"] if c["kind"] == "expense" else None))
            c["remaining"] -= part
            room -= part
            n += 1
    await db.flush()
    return n


async def link_repayment(db, tx: BankTransaction, card: BankAccount) -> None:
    """Le retrait rembourse la carte : associe, puis reparti sur les achats. Ne fait pas le commit."""
    tx.card_account_id = card.id
    tx.status, tx.matched_at, tx.payment_created = "matched", datetime.now(timezone.utc), False
    if tx.vendor_source in ("rule", "match", "name"):
        tx.vendor_id, tx.vendor_source = None, None
    await db.flush()
    await allocate(db, card.id)


async def unlink_repayment(db, tx: BankTransaction) -> None:
    card_id = tx.card_account_id
    await db.execute(delete(CardRepaymentAllocation).where(CardRepaymentAllocation.bank_transaction_id == tx.id))
    tx.card_account_id = None
    await db.flush()
    if card_id:
        await allocate(db, card_id)


async def release_charge(db, *, vendor_payment_id=None, expense_id=None) -> None:
    """Un achat modifie (montant) ou retire de la carte : ses parts sont defaites, puis tout est reparti a nouveau."""
    q = delete(CardRepaymentAllocation)
    q = q.where(CardRepaymentAllocation.vendor_payment_id == vendor_payment_id) if vendor_payment_id else q.where(CardRepaymentAllocation.expense_id == expense_id)
    await db.execute(q)
    await db.flush()


async def reallocate_all(db) -> None:
    for c in await card_accounts(db):
        await allocate(db, c.id)


async def pay_bill_by_card(db, bill: Bill) -> VendorPayment | None:
    """Facture d'un fournisseur paye par la carte (vendors.default_card_account_id) : payee par la carte a sa date,
    si elle n'a encore aucun paiement. Ne fait pas le commit."""
    if bill.status == "brouillon" or not bill.total or bill.total <= 0:
        return None
    vendor = await db.get(Vendor, bill.vendor_id)
    if not vendor or not vendor.default_card_account_id:
        return None
    if (await db.execute(select(func.count()).select_from(VendorPaymentAllocation).where(VendorPaymentAllocation.bill_id == bill.id))).scalar_one():
        return None
    card = await db.get(BankAccount, vendor.default_card_account_id)
    if not card or card.account_type not in OWED_TYPES:
        return None
    p = VendorPayment(payment_date=bill.bill_date, vendor_id=vendor.id, amount=bill.total, method=CARD_METHOD,
                      bank_account_id=card.id, source="card", notes=f"Payée par {card.name}", allocations=[])
    p.allocations.append(VendorPaymentAllocation(bill_id=bill.id, amount=bill.total))
    db.add(p)
    await db.flush()
    await allocate(db, card.id)
    return p


async def summary(db, card: BankAccount) -> dict:
    ch = await charges(db, card.id)
    _, _, by_tx = await _reimbursed(db, card.id)
    reps = await repayments(db, card.id)
    open_ch = [c for c in ch if c["remaining"] > 0]
    return {
        "to_repay": float(sum((c["remaining"] for c in open_ch), ZERO)),
        "open_count": len(open_ch),
        "unassigned": float(sum((-Decimal(t.amount) - by_tx.get(t.id, ZERO) for t in reps), ZERO)),
        "charges_total": float(sum((c["amount"] for c in ch), ZERO)),
        "repaid_total": float(sum((-Decimal(t.amount) for t in reps), ZERO)),
        "open": [_charge_out(c) for c in open_ch],
        "repayments": [{"id": str(t.id), "date": t.posted_date, "amount": float(-t.amount), "assigned": float(by_tx.get(t.id, ZERO)),
                        "unassigned": float(-Decimal(t.amount) - by_tx.get(t.id, ZERO)), "description": t.payee or t.description}
                       for t in reversed(reps)],
    }


def _charge_out(c: dict) -> dict:
    return {"kind": c["kind"], "id": str(c["id"]), "date": c["date"], "vendor": c["vendor"], "label": c["label"],
            "bill_id": str(c["bill_id"]) if c["bill_id"] else None,
            "amount": float(c["amount"]), "reimbursed": float(c["reimbursed"]), "remaining": float(c["remaining"])}


async def repayment_detail(db, tx: BankTransaction) -> list[dict]:
    """Achats couverts par un remboursement (fiche du retrait dans Banque)."""
    rows = (await db.execute(select(CardRepaymentAllocation).where(CardRepaymentAllocation.bank_transaction_id == tx.id))).scalars().all()
    if not rows:
        return []
    by_id = {c["id"]: c for c in await charges(db, tx.card_account_id)}
    out = []
    for a in rows:
        c = by_id.get(a.vendor_payment_id or a.expense_id)
        if c:
            o = _charge_out(c)
            o["part"] = float(a.amount)
            out.append(o)
    out.sort(key=lambda o: o["date"])
    return out


async def reimbursements_of(db, *, vendor_payment_id=None, expense_id=None) -> list[dict]:
    """Remboursements qui couvrent un achat (affiche « remboursee le … » dans la facture ou la depense)."""
    q = select(CardRepaymentAllocation.amount, BankTransaction.posted_date).join(
        BankTransaction, BankTransaction.id == CardRepaymentAllocation.bank_transaction_id)
    q = q.where(CardRepaymentAllocation.vendor_payment_id == vendor_payment_id) if vendor_payment_id else q.where(CardRepaymentAllocation.expense_id == expense_id)
    return [{"date": d, "amount": float(a)} for a, d in (await db.execute(q.order_by(BankTransaction.posted_date))).all()]
