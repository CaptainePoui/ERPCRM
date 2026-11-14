"""Onglet « Impôts et formulaires » (TASK-043).

Déclaration de TPS/TVQ : par période (mensuelle / trimestrielle / annuelle, alignée sur
l'exercice), taxes perçues = somme des factures émises datées dans la période (hors
brouillons et annulées ; les avoirs, négatifs, se soustraient), + ajustements fiscaux datés
dans la période, − paiements de taxe rattachés à la période, − CTI/RTI.

CTI/RTI (TASK-044, 2026-10-03) : calculés depuis le module Achats -- TPS/TVQ des dépenses et des
factures fournisseurs datées dans la période (hors brouillons/annulées), moins celles des avoirs
fournisseur. Exclus : les comptes de dépense marqués « pas de CTI/RTI » (salaires, versements de
taxe, impôts) ; une facture fournisseur est exclue si toutes ses lignes sont dans de tels comptes.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import clock
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.api.v1.endpoints.settings import get_setting, set_setting
from app.core.tax_reminders import FREQ_MONTHS, _add_months, deadline, complete_declared_tasks
from app.models.invoice import Invoice
from app.models.tax import TaxAdjustment, TaxPayment, TaxObligation
from app.models.purchases import Expense, ExpenseCategory, Bill, BillLine, VendorCredit
from app.models.user import User

router = APIRouter()

ADJ_CATEGORIES = {
    "cti_rti": "CTI/RTI — correction manuelle (ceux des achats sont déjà calculés)",
    "creance_irrecouvrable": "Créance irrécouvrable",
    "correction": "Correction",
    "decouvert": "Document découvert après coup (taxes d'une période déjà déclarée)",     # TASK-044.5
    "autre": "Autre",
}
ZERO = Decimal("0.00")


# ── Périodes ─────────────────────────────────────────────────────────────────

def _periods(today: date, frequency: str, fiscal_start_month: int, count: int) -> list[tuple[date, date]]:
    """Période en cours + `count - 1` précédentes, la plus récente d'abord."""
    step = FREQ_MONTHS[frequency]
    start = date(today.year if today.month >= fiscal_start_month else today.year - 1, fiscal_start_month, 1)
    while _add_months(start, step) <= today:
        start = _add_months(start, step)
    out = []
    for _ in range(count):
        out.append((start, _add_months(start, step) - timedelta(days=1)))
        start = _add_months(start, -step)
    return out


async def _context(db: AsyncSession, frequency: str | None):
    freq = frequency or (await get_setting(db, "tax_filing_frequency") or "").strip() or "trimestrielle"
    if freq not in FREQ_MONTHS:
        raise HTTPException(status_code=400, detail="Fréquence invalide (mensuelle, trimestrielle ou annuelle)")
    lock_s = (await get_setting(db, "tax_lock_date") or "").strip()
    fiscal = int(await get_setting(db, "fiscal_year_start_month") or 1)
    return freq, (date.fromisoformat(lock_s) if lock_s else None), fiscal


def _no_credit_categories():
    return select(ExpenseCategory.id).where(ExpenseCategory.claims_tax_credits.is_(False))


def _purchase_docs(start: date, end: date):
    """Requetes des documents d'achat qui donnent des CTI/RTI dans la periode."""
    excluded = _no_credit_categories()
    exp = select(Expense).where(Expense.expense_date >= start, Expense.expense_date <= end,
                                (Expense.category_id.is_(None)) | (Expense.category_id.not_in(excluded)))
    # Facture exclue seulement si TOUTES ses lignes sont dans des comptes sans CTI/RTI
    claimable_line = select(BillLine.id).where(BillLine.bill_id == Bill.id,
                                               (BillLine.category_id.is_(None)) | (BillLine.category_id.not_in(excluded))).exists()
    bills = select(Bill).where(Bill.bill_date >= start, Bill.bill_date <= end, Bill.status.not_in(["brouillon", "annulee"]), claimable_line)
    creds = select(VendorCredit).where(VendorCredit.credit_date >= start, VendorCredit.credit_date <= end,
                                       (VendorCredit.category_id.is_(None)) | (VendorCredit.category_id.not_in(excluded)))
    return exp, bills, creds


async def _purchase_credits(db: AsyncSession, start: date, end: date) -> tuple[Decimal, Decimal, int]:
    exp, bills, creds = _purchase_docs(start, end)
    tps = tvq = ZERO
    n = 0
    for q, sign in ((exp, 1), (bills, 1), (creds, -1)):
        sub = q.subquery()
        r = (await db.execute(select(func.count(), func.coalesce(func.sum(sub.c.tps_amount), 0), func.coalesce(func.sum(sub.c.tvq_amount), 0)))).one()
        n += r[0]
        tps += sign * Decimal(r[1])
        tvq += sign * Decimal(r[2])
    # Repas et representation : seulement 50 % des taxes reclamables (part des lignes taxables de cette classe)
    from app.models.purchases import ExpenseLine, CLAIM_RATIO
    excluded = _no_credit_categories()
    for e in (await db.execute(select(Expense).where(Expense.expense_date >= start, Expense.expense_date <= end,
                                                     (Expense.category_id.is_(None)) | (Expense.category_id.not_in(excluded)),
                                                     Expense.lines.any(ExpenseLine.line_class.in_(list(CLAIM_RATIO)))))).scalars().all():
        taxable = sum((l.amount for l in e.lines if l.tax_code != "aucune"), ZERO)
        if not taxable:
            continue
        cut = sum((l.amount * (1 - CLAIM_RATIO[l.line_class]) for l in e.lines if l.line_class in CLAIM_RATIO and l.tax_code != "aucune"), ZERO) / taxable
        tps -= (e.tps_amount * cut).quantize(Decimal("0.01"))
        tvq -= (e.tvq_amount * cut).quantize(Decimal("0.01"))
    return tps, tvq, n


async def _summary(db: AsyncSession, start: date, end: date) -> dict:
    inv = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Invoice.subtotal), 0), func.coalesce(func.sum(Invoice.tps_amount), 0),
               func.coalesce(func.sum(Invoice.tvq_amount), 0))
        .where(Invoice.issue_date >= start, Invoice.issue_date <= end, Invoice.status.not_in(["brouillon", "annulee"]))
    )).one()
    adj = (await db.execute(
        select(func.coalesce(func.sum(TaxAdjustment.tps_amount), 0), func.coalesce(func.sum(TaxAdjustment.tvq_amount), 0))
        .where(TaxAdjustment.adjustment_date >= start, TaxAdjustment.adjustment_date <= end)
    )).one()
    paid = (await db.execute(
        select(func.coalesce(func.sum(TaxPayment.tps_amount), 0), func.coalesce(func.sum(TaxPayment.tvq_amount), 0))
        .where(TaxPayment.period_start == start, TaxPayment.period_end == end, TaxPayment.kind == "tps_tvq")
    )).one()
    cti, rti, purchase_count = await _purchase_credits(db, start, end)
    tps_net, tvq_net = Decimal(inv[2]) + Decimal(adj[0]) - cti, Decimal(inv[3]) + Decimal(adj[1]) - rti
    return {
        "invoice_count": inv[0], "sales": float(inv[1]),
        "tps_collected": float(inv[2]), "tvq_collected": float(inv[3]),
        "tps_adjustments": float(adj[0]), "tvq_adjustments": float(adj[1]),
        "tps_credits": float(cti), "tvq_credits": float(rti), "purchase_count": purchase_count,
        "tps_net": float(tps_net), "tvq_net": float(tvq_net),
        "tps_paid": float(paid[0]), "tvq_paid": float(paid[1]),
        "balance": float(tps_net + tvq_net - Decimal(paid[0]) - Decimal(paid[1])),
    }


def _state(start: date, end: date, lock: date | None, today: date) -> str:
    if lock and end <= lock:
        return "declaree"
    if end >= today:
        return "en_cours"
    return "a_produire"


@router.get("/periods")
async def list_periods(frequency: str | None = None, count: int = 8, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    freq, lock, fiscal = await _context(db, frequency)
    today = clock.today()
    out = []
    for start, end in _periods(today, freq, fiscal, max(1, min(count, 36))):
        out.append({"start": start, "end": end, "deadline": deadline(end, freq), "state": _state(start, end, lock, today),
                    **await _summary(db, start, end)})
    return {"frequency": freq, "tax_lock_date": lock, "periods": out, "portal_url": await get_setting(db, "tax_portal_url")}


def _form_lines(s: dict, adjs: list) -> dict:
    """Montants dans l'ordre de la declaration de Revenu Quebec (TASK-043.3, lignes du formulaire FP-500) :
    101 ventes ; 103/203 taxe exigible ; 104/204 redressements (ajustements qui l'augmentent) ; 105/205 total ;
    106/206 CTI/RTI des achats ; 107/207 redressements (ajustements qui la reduisent) ; 108/208 total ; 109/209 nette ;
    111/211 autres remboursements (aucun dans ERPCRM) ; 113/213 a remettre (+) ou remboursement (-)."""
    q = lambda v: Decimal(str(v)).quantize(Decimal("0.01"))
    out = {"101": q(s["sales"])}
    for tax, n in (("tps", "1"), ("tvq", "2")):
        plus = sum((q(getattr(a, f"{tax}_amount")) for a in adjs if getattr(a, f"{tax}_amount") > 0), ZERO)
        minus = -sum((q(getattr(a, f"{tax}_amount")) for a in adjs if getattr(a, f"{tax}_amount") < 0), ZERO)
        l = {"03": q(s[f"{tax}_collected"]), "04": plus, "06": q(s[f"{tax}_credits"]), "07": minus}
        l["05"] = l["03"] + l["04"]
        l["08"] = l["06"] + l["07"]
        l["09"] = l["05"] - l["08"]
        l["11"] = ZERO
        l["13"] = l["09"] - l["11"]
        out.update({f"{n}{k}": v for k, v in l.items()})
    total = out["113"] + out["213"]
    out = {k: float(v) for k, v in out.items()}
    out["solde"] = float(total) if total > 0 else 0.0
    out["remboursement"] = float(-total) if total < 0 else 0.0
    return out


@router.get("/report")
async def period_report(start: date, end: date, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    if end < start:
        raise HTTPException(status_code=400, detail="Période invalide")
    _, lock, _ = await _context(db, None)
    invs = (await db.execute(
        select(Invoice).options(selectinload(Invoice.company))
        .where(Invoice.issue_date >= start, Invoice.issue_date <= end, Invoice.status.not_in(["brouillon", "annulee"]))
        .order_by(Invoice.issue_date, Invoice.number)
    )).scalars().all()
    adjs = (await db.execute(select(TaxAdjustment).where(TaxAdjustment.adjustment_date >= start, TaxAdjustment.adjustment_date <= end)
                             .order_by(TaxAdjustment.adjustment_date))).scalars().all()
    pays = (await db.execute(select(TaxPayment).where(TaxPayment.period_start == start, TaxPayment.period_end == end, TaxPayment.kind == "tps_tvq")
                             .order_by(TaxPayment.payment_date))).scalars().all()
    return {
        "start": start, "end": end, "state": _state(start, end, lock, clock.today()),
        "summary": (sm := await _summary(db, start, end)),
        "form": _form_lines(sm, adjs),
        "invoices": [{"id": str(i.id), "number": i.number, "issue_date": i.issue_date, "company_name": i.company.name, "company_id": str(i.company_id),
                      "status": i.status, "is_credit": i.credit_of_id is not None, "subtotal": float(i.subtotal),
                      "tps": float(i.tps_amount), "tvq": float(i.tvq_amount), "total": float(i.total)} for i in invs],
        "purchases": await _purchase_list(db, start, end),
        "adjustments": [_adj_out(a) for a in adjs],
        "payments": [_pay_out(p) for p in pays],
    }


async def _purchase_list(db: AsyncSession, start: date, end: date) -> list:
    """Documents d'achat avec des taxes dans la periode (detail des CTI/RTI)."""
    exp, bills, creds = _purchase_docs(start, end)
    out = []
    for e in (await db.execute(exp)).scalars().all():
        if e.tps_amount or e.tvq_amount:
            out.append({"kind": "expense", "id": str(e.id), "date": e.expense_date, "label": e.description or (e.category.name if e.category else "Dépense"),
                        "vendor": e.vendor.name if e.vendor else None, "tps": float(e.tps_amount), "tvq": float(e.tvq_amount)})
    for b in (await db.execute(bills)).scalars().all():
        if b.tps_amount or b.tvq_amount:
            out.append({"kind": "bill", "id": str(b.id), "date": b.bill_date, "label": f"Facture {b.bill_number or ''}".strip(),
                        "vendor": b.vendor.name, "tps": float(b.tps_amount), "tvq": float(b.tvq_amount)})
    for c in (await db.execute(creds)).scalars().all():
        if c.tps_amount or c.tvq_amount:
            out.append({"kind": "credit", "id": str(c.id), "date": c.credit_date, "label": f"Avoir {c.credit_number or ''}".strip(),
                        "vendor": c.vendor.name, "tps": -float(c.tps_amount), "tvq": -float(c.tvq_amount)})
    return sorted(out, key=lambda x: x["date"])


class DeclareIn(BaseModel):
    end: date


@router.post("/declare")
async def declare_period(payload: DeclareIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Marque la période comme déclarée : « Taxes déclarées jusqu'au » avance à sa fin
    (les factures de la période sont verrouillées) et la tâche de rappel se ferme."""
    _, lock, _ = await _context(db, None)
    if payload.end >= clock.today():
        raise HTTPException(status_code=400, detail="La période n'est pas terminée")
    if lock and payload.end <= lock:
        raise HTTPException(status_code=400, detail=f"Déjà déclarée (taxes déclarées jusqu'au {lock})")
    await set_setting(db, "tax_lock_date", payload.end.isoformat())
    await set_setting(db, "tax_lock_auto", "")
    await _record_declaration(db, payload.end, "manuel")
    if await complete_declared_tasks(db, payload.end):
        await db.commit()
    return {"tax_lock_date": payload.end}


# ── Déclarée au versement (TASK-043.3, 2026-10-26) ────────────────────────────
# Philippe : « comme les paiements, ça se fait quand on reçoit la transaction ». Un versement TPS/TVQ (retrait à
# Revenu Québec) ou un remboursement (dépôt) rattaché à une période terminée marque la période déclarée. On n'avance
# jamais par-dessus une période antérieure pas déclarée. Retirer ce versement remet la date d'avant, sauf si elle a
# été changée à la main entre-temps (« tax_lock_auto » = versement|date d'avant).

async def declare_from_payment(db: AsyncSession, tp: TaxPayment) -> date | None:
    if tp.kind != "tps_tvq" or tp.period_end >= clock.today():
        return None
    _, lock, _ = await _context(db, None)
    if lock and (tp.period_end <= lock or tp.period_start > lock + timedelta(days=1)):
        return None
    await set_setting(db, "tax_lock_date", tp.period_end.isoformat())
    await set_setting(db, "tax_lock_auto", f"{tp.id}|{lock.isoformat() if lock else ''}")
    await _record_declaration(db, tp.period_end, "versement")
    if await complete_declared_tasks(db, tp.period_end):
        await db.commit()
    return tp.period_end


async def undeclare_from_payment(db: AsyncSession, tp_id) -> None:
    v = (await get_setting(db, "tax_lock_auto") or "").strip()
    if not v.startswith(f"{tp_id}|"):
        return
    prev = v.split("|", 1)[1]
    await set_setting(db, "tax_lock_date", prev)
    await set_setting(db, "tax_lock_auto", "")
    from app.core.tax_reminders import reopen_declared_tasks
    if await reopen_declared_tasks(db, date.fromisoformat(prev) if prev else None):
        await db.commit()


# ── Ajustements fiscaux ──────────────────────────────────────────────────────

class AdjustmentIn(BaseModel):
    adjustment_date: date
    category: str = "autre"
    tps_amount: float = 0
    tvq_amount: float = 0
    description: str | None = None


def _adj_out(a: TaxAdjustment) -> dict:
    return {"id": str(a.id), "adjustment_date": a.adjustment_date, "category": a.category,
            "category_label": ADJ_CATEGORIES.get(a.category, a.category),
            "tps_amount": float(a.tps_amount), "tvq_amount": float(a.tvq_amount), "description": a.description}


async def _check_unlocked(db: AsyncSession, d: date, what: str) -> None:
    _, lock, _ = await _context(db, None)
    if lock and d <= lock:
        raise HTTPException(status_code=400, detail=f"{what} dans une période déjà déclarée (jusqu'au {lock}) : à inscrire dans une période ouverte")


def _validate_adj(p: AdjustmentIn) -> None:
    if p.category not in ADJ_CATEGORIES:
        raise HTTPException(status_code=400, detail="Catégorie invalide")
    if not p.tps_amount and not p.tvq_amount:
        raise HTTPException(status_code=400, detail="Montant TPS ou TVQ requis")


@router.get("/adjustments")
async def list_adjustments(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(TaxAdjustment).order_by(TaxAdjustment.adjustment_date.desc()))).scalars().all()
    return {"categories": ADJ_CATEGORIES, "items": [_adj_out(a) for a in rows]}


@router.post("/adjustments", status_code=status.HTTP_201_CREATED)
async def create_adjustment(payload: AdjustmentIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _validate_adj(payload)
    await _check_unlocked(db, payload.adjustment_date, "Ajustement daté")
    a = TaxAdjustment(adjustment_date=payload.adjustment_date, category=payload.category,
                      tps_amount=Decimal(str(payload.tps_amount)), tvq_amount=Decimal(str(payload.tvq_amount)),
                      description=payload.description, created_by=user.id)
    db.add(a)
    await db.commit()
    return _adj_out(a)


@router.put("/adjustments/{adj_id}")
async def update_adjustment(adj_id: uuid.UUID, payload: AdjustmentIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    a = await db.get(TaxAdjustment, adj_id)
    if not a:
        raise HTTPException(status_code=404, detail="Ajustement introuvable")
    _validate_adj(payload)
    await _check_unlocked(db, a.adjustment_date, "Ajustement")
    await _check_unlocked(db, payload.adjustment_date, "Ajustement daté")
    a.adjustment_date, a.category, a.description = payload.adjustment_date, payload.category, payload.description
    a.tps_amount, a.tvq_amount = Decimal(str(payload.tps_amount)), Decimal(str(payload.tvq_amount))
    await db.commit()
    return _adj_out(a)


@router.delete("/adjustments/{adj_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_adjustment(adj_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    a = await db.get(TaxAdjustment, adj_id)
    if not a:
        raise HTTPException(status_code=404, detail="Ajustement introuvable")
    await _check_unlocked(db, a.adjustment_date, "Ajustement")
    await db.delete(a)
    await db.commit()


# ── Paiements de taxe ────────────────────────────────────────────────────────

class TaxPaymentIn(BaseModel):
    payment_date: date
    period_start: date
    period_end: date
    tps_amount: float = 0
    tvq_amount: float = 0
    method: str | None = None
    reference: str | None = None
    notes: str | None = None


def _pay_out(p: TaxPayment) -> dict:
    return {"id": str(p.id), "payment_date": p.payment_date, "period_start": p.period_start, "period_end": p.period_end,
            "tps_amount": float(p.tps_amount), "tvq_amount": float(p.tvq_amount), "method": p.method,
            "reference": p.reference, "notes": p.notes, "kind": p.kind, "amount": float(p.amount or 0),
            "penalty_amount": float(p.penalty_amount or 0), "bank_transaction_id": str(p.bank_transaction_id) if p.bank_transaction_id else None}


def _validate_pay(p: TaxPaymentIn) -> None:
    if p.period_end < p.period_start:
        raise HTTPException(status_code=400, detail="Période invalide")
    if not p.tps_amount and not p.tvq_amount:
        raise HTTPException(status_code=400, detail="Montant TPS ou TVQ requis")


@router.get("/payments")
async def list_tax_payments(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.tax import GovCredit
    from app.core.government import KINDS, credit_label
    rows = (await db.execute(select(TaxPayment).order_by(TaxPayment.payment_date.desc(), TaxPayment.period_start.desc()))).scalars().all()
    uses = {c.tax_payment_id: c for c in (await db.execute(select(GovCredit).where(GovCredit.tax_payment_id.is_not(None)))).scalars().all()}
    from app.models.bank_account import BankTransaction
    accts = dict((await db.execute(select(BankTransaction.id, BankTransaction.account_id).where(
        BankTransaction.id.in_([p.bank_transaction_id for p in rows if p.bank_transaction_id])))).all())
    out = []
    for p in rows:          # TASK-043.8 : type, total reel (TPS + TVQ + montant + penalites) et provenance (retrait, credit, a la main)
        o = _pay_out(p)
        c = uses.get(p.id)
        o.update(kind_label=KINDS.get(p.kind, p.kind), total=float(p.tps_amount + p.tvq_amount + p.amount + p.penalty_amount),
                 from_credit=credit_label(c.kind, c.part) if c else None,
                 bank_account_id=str(accts[p.bank_transaction_id]) if p.bank_transaction_id in accts else None)
        out.append(o)
    return out


async def _refuse_bank_line(db: AsyncSession, p: TaxPayment) -> None:
    """TASK-043.8 : une ligne venue d'un retrait ne se modifie/supprime pas seule ici (le retrait ne balancerait plus) :
    on annule ou on refait l'association dans Banque."""
    if p.bank_transaction_id:
        raise HTTPException(status_code=400, detail="Ce paiement vient d'un retrait de la banque : annule ou refais l'association dans Banque, "
                                                    "sinon le retrait ne balance plus")


@router.post("/payments", status_code=status.HTTP_201_CREATED)
async def create_tax_payment(payload: TaxPaymentIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _validate_pay(payload)
    p = TaxPayment(**{k: v for k, v in payload.model_dump().items() if k not in ("tps_amount", "tvq_amount")},
                   tps_amount=Decimal(str(payload.tps_amount)), tvq_amount=Decimal(str(payload.tvq_amount)), created_by=user.id)
    db.add(p)
    await db.commit()
    await declare_from_payment(db, p)
    return _pay_out(p)


@router.put("/payments/{pay_id}")
async def update_tax_payment(pay_id: uuid.UUID, payload: TaxPaymentIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    p = await db.get(TaxPayment, pay_id)
    if not p:
        raise HTTPException(status_code=404, detail="Paiement introuvable")
    await _refuse_bank_line(db, p)
    _validate_pay(payload)
    for k, v in payload.model_dump().items():
        setattr(p, k, Decimal(str(v)) if k in ("tps_amount", "tvq_amount") else v)
    await _sync_credit_use(db, p)               # TASK-043.8 : paiement fait avec un credit au dossier -> le credit suit
    await db.commit()
    return _pay_out(p)


@router.delete("/payments/{pay_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tax_payment(pay_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    p = await db.get(TaxPayment, pay_id)
    if not p:
        raise HTTPException(status_code=404, detail="Paiement introuvable")
    await _refuse_bank_line(db, p)
    await db.delete(p)
    await db.commit()
    await undeclare_from_payment(db, pay_id)


# ── Montants declares et versements au gouvernement (TASK-043.1) ─────────────

class ObligationIn(BaseModel):
    kind: str
    period_start: date
    period_end: date
    tps_due: float = 0
    tvq_due: float = 0
    amount_due: float = 0
    notes: str | None = None


@router.get("/government/periods")
async def government_periods(kind: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Periodes proposees pour rattacher un versement, avec le declare, le paye et le reste du."""
    from app.core.government import KINDS, period_options, obligation_status
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail="Type de versement inconnu")
    fiscal = int(await get_setting(db, "fiscal_year_start_month") or 1)
    return [{"start": p["start"], "end": p["end"], **await obligation_status(db, kind, p["start"], p["end"])}
            for p in period_options(kind, fiscal)]


# ── Credit au dossier (TASK-043.8, Philippe 2026-11-13 : « il me faut un credit pour que la balance marche, il faut
# debit et credit ») ── un trop-paye garde par Revenu Quebec entre avec son retrait (Banque) ; il sort quand il paie une
# periode (« Utiliser » : un paiement « Credit au dossier », supprimable = credit rendu) ou quand il est rembourse.

async def _sync_credit_use(db: AsyncSession, p: TaxPayment) -> None:
    from app.models.tax import GovCredit
    from app.core.government import credit_balance, credit_label
    use = (await db.execute(select(GovCredit).where(GovCredit.tax_payment_id == p.id))).scalar_one_or_none()
    if not use:
        return
    use.amount = -(p.tps_amount + p.tvq_amount + p.amount + p.penalty_amount)
    use.entry_date = p.payment_date
    await db.flush()
    if await credit_balance(db, use.kind, use.part) < 0:
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"Le crédit {credit_label(use.kind, use.part)} ne suffit pas pour ce montant")


@router.get("/government/credits")
async def government_credits(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Solde et mouvements de chaque dossier (plus recent d'abord)."""
    from app.models.tax import GovCredit
    from app.models.bank_account import BankTransaction
    from app.core.government import CREDIT_DOSSIERS, KINDS
    rows = (await db.execute(select(GovCredit).order_by(GovCredit.entry_date.desc(), GovCredit.created_at.desc()))).scalars().all()
    txs = {t.id: t for t in (await db.execute(select(BankTransaction).where(
        BankTransaction.id.in_([r.bank_transaction_id for r in rows if r.bank_transaction_id])))).scalars().all()} if rows else {}
    pays = {t.id: t for t in (await db.execute(select(TaxPayment).where(
        TaxPayment.id.in_([r.tax_payment_id for r in rows if r.tax_payment_id])))).scalars().all()} if rows else {}
    out = []
    for kind, part, label in CREDIT_DOSSIERS:
        mine = [r for r in rows if r.kind == kind and (r.part or None) == part]
        entries = []
        for r in mine:
            e = {"id": str(r.id), "date": r.entry_date, "amount": float(r.amount), "note": r.note}
            t = txs.get(r.bank_transaction_id)
            if t:
                e["bank"] = {"id": str(t.id), "account_id": str(t.account_id), "date": t.posted_date, "amount": float(t.amount), "reference": t.reference}
            tp = pays.get(r.tax_payment_id)
            if tp:
                e["used"] = {"tax_payment_id": str(tp.id), "kind": KINDS.get(tp.kind, tp.kind), "period_start": tp.period_start, "period_end": tp.period_end,
                             "what": "pénalités et intérêts" if tp.penalty_amount else ("TPS" if tp.tps_amount else "TVQ" if tp.tvq_amount else "montant dû")}
            entries.append(e)
        out.append({"kind": kind, "part": part, "label": label, "balance": float(sum((r.amount for r in mine), Decimal("0"))), "entries": entries})
    return out


class CreditUseIn(BaseModel):
    kind: str                     # dossier dont le credit sert
    part: str | None = None
    use_date: date
    target_kind: str              # ce qu'il paie : type et periode (RQ peut envoyer un credit vers un autre dossier)
    period_start: date
    period_end: date
    column: str                   # tps | tvq | amount | penalty
    amount: float
    note: str | None = None


@router.post("/government/credits/use", status_code=status.HTTP_201_CREATED)
async def use_government_credit(p: CreditUseIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from app.models.tax import GovCredit
    from app.core.government import KINDS, credit_dossier, credit_balance, credit_label
    try:
        kind, part = credit_dossier(p.kind, p.part)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    amt = Decimal(str(p.amount)).quantize(Decimal("0.01"))
    if p.target_kind not in KINDS or p.period_end < p.period_start:
        raise HTTPException(status_code=400, detail="Type ou période invalide")
    if p.column not in ("tps", "tvq", "amount", "penalty") or (p.column in ("tps", "tvq")) != (p.target_kind == "tps_tvq") and p.column != "penalty":
        raise HTTPException(status_code=400, detail="TPS et TVQ : seulement pour une période de TPS/TVQ ; sinon « montant » ou « pénalités »")
    if amt <= 0:
        raise HTTPException(status_code=400, detail="Montant requis")
    bal = await credit_balance(db, kind, part)
    if amt > bal:
        raise HTTPException(status_code=400, detail=f"Crédit {credit_label(kind, part)} : il reste {bal} $, pas {amt} $")
    tp = TaxPayment(kind=p.target_kind, payment_date=p.use_date, period_start=p.period_start, period_end=p.period_end,
                    tps_amount=amt if p.column == "tps" else 0, tvq_amount=amt if p.column == "tvq" else 0,
                    amount=amt if p.column == "amount" else 0, penalty_amount=amt if p.column == "penalty" else 0,
                    method="Crédit au dossier", notes=f"Payé par le crédit au dossier {credit_label(kind, part)}" + (f" — {p.note}" if p.note else ""),
                    created_by=user.id)
    db.add(tp)
    await db.flush()
    db.add(GovCredit(kind=kind, part=part, entry_date=p.use_date, amount=-amt, tax_payment_id=tp.id,
                     note=f"Utilisé : {KINDS[p.target_kind]} {p.period_start} au {p.period_end}" + (f" — {p.note}" if p.note else ""), created_by=user.id))
    await db.commit()
    await declare_from_payment(db, tp)
    return _pay_out(tp)


@router.put("/government/obligations")
async def save_obligation(p: ObligationIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Saisit ou corrige le montant declare d'une periode (depuis l'avis de Revenu Quebec ou de l'ARC)."""
    from app.core.government import KINDS, obligation_status
    if p.kind not in KINDS or p.period_end < p.period_start:
        raise HTTPException(status_code=400, detail="Type ou période invalide")
    ob = (await db.execute(select(TaxObligation).where(TaxObligation.kind == p.kind, TaxObligation.period_start == p.period_start,
                                                       TaxObligation.period_end == p.period_end))).scalar_one_or_none()
    if ob is None:
        ob = TaxObligation(kind=p.kind, period_start=p.period_start, period_end=p.period_end)
        db.add(ob)
    ob.tps_due, ob.tvq_due, ob.amount_due = Decimal(str(p.tps_due)), Decimal(str(p.tvq_due)), Decimal(str(p.amount_due))
    ob.notes = p.notes
    await db.commit()
    return await obligation_status(db, p.kind, p.period_start, p.period_end)



# ── Documents découverts après coup (TASK-044.5) ───────────────────────────────────────────────────────────────
# Philippe (2026-11-01) : « je veux réclamer ou donner toutes les taxes des factures que je découvre dès que je les
# découvre ». Un document d'achat (facture fournisseur, dépense, avoir) daté dans une période déjà déclarée mais saisi
# APRÈS sa déclaration : ses CTI/RTI se réclament dans la période ouverte, par un ajustement « document découvert après
# coup » qui pointe le document (une seule fois : index unique). Les factures de vente d'une période déclarée sont déjà
# bloquées (TASK-005.29). La liste est proposée ; Philippe choisit ce qu'il ajoute ; l'ajustement reste modifiable.

async def _record_declaration(db: AsyncSession, end: date, how: str) -> None:
    from app.models.tax import TaxDeclaration
    freq, _lock, fiscal = await _context(db, None)
    start = next((s for s, e in _periods(end, freq, fiscal, 36) if e == end), end.replace(day=1))
    row = (await db.execute(select(TaxDeclaration).where(TaxDeclaration.period_end == end))).scalar_one_or_none()
    if row:
        row.declared_at, row.how = datetime.now(timezone.utc), how
    else:
        db.add(TaxDeclaration(period_start=start, period_end=end, declared_at=datetime.now(timezone.utc), how=how))
    await db.commit()


async def _late_candidates(db: AsyncSession) -> list[dict]:
    from app.models.tax import TaxDeclaration
    _, lock, _ = await _context(db, None)
    if not lock:
        return []
    since_s = (await get_setting(db, "tax_late_docs_since") or "2026-10-05").strip()
    baseline = datetime.fromisoformat(since_s).replace(tzinfo=timezone.utc) if "T" not in since_s else datetime.fromisoformat(since_s)
    decls = (await db.execute(select(TaxDeclaration))).scalars().all()

    def declared_at(d: date) -> datetime:
        return next((x.declared_at for x in decls if x.period_start <= d <= x.period_end), baseline)
    done = {(k, i) for k, i in (await db.execute(select(TaxAdjustment.doc_kind, TaxAdjustment.doc_id)
                                                 .where(TaxAdjustment.doc_id.is_not(None)))).all()}
    exp, bills, creds = _purchase_docs(date(2000, 1, 1), lock)
    out = []
    for kind, q, dfield, sign in (("expense", exp, "expense_date", -1), ("bill", bills, "bill_date", -1), ("vendor_credit", creds, "credit_date", 1)):
        for doc in (await db.execute(q)).scalars().all():
            d = getattr(doc, dfield)
            if not (doc.tps_amount or doc.tvq_amount) or (kind, doc.id) in done or not doc.created_at or doc.created_at <= declared_at(d):
                continue
            label = {"expense": doc.description if kind == "expense" else None, "bill": f"Facture {getattr(doc, 'bill_number', '') or ''}".strip(),
                     "vendor_credit": f"Avoir {getattr(doc, 'credit_number', '') or ''}".strip()}[kind] or "Dépense"
            out.append({"kind": kind, "id": str(doc.id), "date": d, "created_at": doc.created_at, "label": label,
                        "vendor": doc.vendor.name if getattr(doc, "vendor", None) else None,
                        "tps": float(sign * doc.tps_amount), "tvq": float(sign * doc.tvq_amount)})
    return sorted(out, key=lambda x: x["date"])


def _open_date(lock: date | None) -> date:
    today = clock.today()
    return today if not lock or today > lock else lock + timedelta(days=1)


@router.get("/late-documents")
async def late_documents(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Documents d'achat découverts après la déclaration de leur période (montants signés : négatif = taxe réclamée)."""
    _, lock, _ = await _context(db, None)
    items = await _late_candidates(db)
    return {"items": items, "tax_lock_date": lock, "into": _open_date(lock),
            "tps": round(sum(i["tps"] for i in items), 2), "tvq": round(sum(i["tvq"] for i in items), 2)}


class LateApplyIn(BaseModel):
    docs: list[dict]           # [{kind, id}]


@router.post("/late-documents/apply")
async def apply_late_documents(p: LateApplyIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Ajoute les taxes des documents choisis à la période ouverte (un ajustement par document, compté une fois)."""
    _, lock, _ = await _context(db, None)
    cand = {(c["kind"], c["id"]): c for c in await _late_candidates(db)}
    when = _open_date(lock)
    made = []
    for d in p.docs:
        c = cand.get((d.get("kind"), str(d.get("id"))))
        if not c:
            continue                                   # déjà ajouté, ou plus un document découvert après coup
        db.add(TaxAdjustment(adjustment_date=when, category="decouvert", tps_amount=Decimal(str(c["tps"])), tvq_amount=Decimal(str(c["tvq"])),
                             description=f"{c['label']}{' — ' + c['vendor'] if c['vendor'] else ''}, daté du {c['date']} (période déjà déclarée)",
                             doc_kind=c["kind"], doc_id=uuid.UUID(c["id"]), created_by=user.id))
        made.append(c)
    await db.commit()
    return {"added": len(made), "date": when, "tps": round(sum(c["tps"] for c in made), 2), "tvq": round(sum(c["tvq"] for c in made), 2)}
