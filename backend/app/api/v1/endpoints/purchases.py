"""API du module Achats (TASK-044) -- /api/v1/purchases.

Taxes (meme arrondi que les ventes, demie vers le haut) :
- hors taxes  : TPS = 5 % et TVQ = 9,975 % de la base des lignes qui portent chaque taxe ;
- taxes incluses : chaque montant saisi contient deja ses taxes ; TPS et TVQ en sont extraites
  et arrondies ligne par ligne, la base prend le reste pour que le total reste exactement la somme saisie.
"""
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core import vendors as vendors_core
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.api.v1.endpoints.invoices import _money
from app.api.v1.endpoints.recurring_billing import FREQUENCIES, _cycle_bounds
from app.models.purchases import (
    Vendor, ExpenseCategory, Expense, ExpenseLine, ReceiptDocument, LINE_CLASSES, RecurringExpense, Bill, BillLine,
    RecurringBill, RecurringBillLine, VendorPayment, VendorPaymentAllocation, VendorCredit, VendorCreditAllocation,
    BillDocument,
)
from app.models.company import Company
from app.models.user import User

router = APIRouter()

TPS, TVQ = Decimal("5"), Decimal("9.975")
TAX_CODES = ("tps_tvq", "tps", "tvq", "aucune")
ZERO = Decimal("0.00")


def _rates(code: str) -> tuple[Decimal, Decimal]:
    return (TPS if code in ("tps_tvq", "tps") else ZERO, TVQ if code in ("tps_tvq", "tvq") else ZERO)


def compute_taxes(items: list[tuple[Decimal, str]], mode: str) -> dict:
    """items = [(montant saisi, code de taxe)] -> sous-total, TPS, TVQ, total."""
    if mode == "inclusive":
        # Chaque taxe est extraite du montant TTC puis arrondie ; la base prend le reste
        # (le total ne bouge jamais d'un cent), arrondi par ligne. Verifie sur les 851 factures fournisseurs importees.
        total = sum((Decimal(a) for a, _ in items), ZERO)
        tps = tvq = ZERO
        for a, code in items:   # arrondi ligne par ligne
            r1, r2 = _rates(code)
            tps += _money(Decimal(a) * r1 / (100 + r1 + r2))
            tvq += _money(Decimal(a) * r2 / (100 + r1 + r2))
        return {"subtotal": _money(total) - tps - tvq, "tps_amount": tps, "tvq_amount": tvq, "total": _money(total)}
    subtotal = _money(sum((Decimal(a) for a, _ in items), ZERO))
    base_tps = sum((Decimal(a) for a, c in items if _rates(c)[0]), ZERO)
    base_tvq = sum((Decimal(a) for a, c in items if _rates(c)[1]), ZERO)
    tps, tvq = _money(base_tps * TPS / 100), _money(base_tvq * TVQ / 100)
    return {"subtotal": subtotal, "tps_amount": tps, "tvq_amount": tvq, "total": subtotal + tps + tvq}


def _check_tax(mode: str, code: str | None = None) -> None:
    if mode not in ("exclusive", "inclusive"):
        raise HTTPException(status_code=400, detail="Mode de taxe invalide (hors taxes ou taxes incluses)")
    if code is not None and code not in TAX_CODES:
        raise HTTPException(status_code=400, detail="Code de taxe invalide")


def _check_freq(freq: str) -> None:
    if freq not in FREQUENCIES:
        raise HTTPException(status_code=400, detail="Fréquence invalide")


async def _reload(db: AsyncSession, model, oid: uuid.UUID):
    """Relit l'objet avec ses relations (un acces paresseux apres commit leverait MissingGreenlet)."""
    return (await db.execute(select(model).where(model.id == oid).execution_options(populate_existing=True))).scalar_one()


async def _get(db: AsyncSession, model, oid: uuid.UUID, what: str):
    obj = await db.get(model, oid)
    if not obj:
        raise HTTPException(status_code=404, detail=f"{what} introuvable")
    return obj


# ── Fournisseurs ─────────────────────────────────────────────────────────────

class VendorIn(BaseModel):
    name: str
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    notes: str | None = None
    company_id: uuid.UUID | None = None
    default_category_id: uuid.UUID | None = None
    default_card_account_id: uuid.UUID | None = None    # TASK-044.10 : ses factures sont payees par cette carte
    is_active: bool = True


def _vendor_out(v: Vendor, stats: dict | None = None, company: Company | None = None, suppliers: set | None = None) -> dict:
    """TASK-044.6 : le nom affiché est celui de la compagnie ; « fournisseur » = sa compagnie, active, porte la pastille (ou
    une ancienne fiche pas encore reliée à une compagnie) -- c'est le filtre d'Achats -> Fournisseurs et des choix de fournisseur."""
    s = stats or {}
    return {"id": str(v.id), "name": company.name if company else v.name, "email": v.email, "phone": v.phone,
            "address": v.address, "notes": v.notes,
            "company_id": str(v.company_id) if v.company_id else None,
            "account_number": company.account_number if company else None,
            "fournisseur": v.company_id is None or (suppliers is not None and v.company_id in suppliers
                                                    and (company is None or company.is_active)),   # compagnie désactivée : sortie
            "default_category_id": str(v.default_category_id) if v.default_category_id else None,
            "default_card_account_id": str(v.default_card_account_id) if v.default_card_account_id else None,
            "is_active": v.is_active, "bill_count": s.get("count", 0), "balance_due": float(s.get("due", 0))}


async def _vendor_full(db: AsyncSession, v: Vendor) -> dict:
    co = await db.get(Company, v.company_id) if v.company_id else None
    return _vendor_out(v, company=co, suppliers=await vendors_core.supplier_company_ids(db))


@router.get("/vendors")
async def list_vendors(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    vendors = (await db.execute(select(Vendor).order_by(Vendor.name))).scalars().all()
    companies = {c.id: c for c in (await db.execute(select(Company).where(
        Company.id.in_([v.company_id for v in vendors if v.company_id])))).scalars().all()}
    suppliers = await vendors_core.supplier_company_ids(db)
    bal = await _bill_balances(db)
    stats: dict = {}
    for b in (await db.execute(select(Bill.id, Bill.vendor_id, Bill.total, Bill.status))).all():
        s = stats.setdefault(b.vendor_id, {"count": 0, "due": ZERO})
        s["count"] += 1
        if b.status not in ("brouillon", "annulee"):
            s["due"] += max(ZERO, b.total - bal.get(b.id, ZERO))
    out = [_vendor_out(v, stats.get(v.id), companies.get(v.company_id), suppliers) for v in vendors]
    return sorted(out, key=lambda o: o["name"].lower())


async def _unique_vendor_name(db: AsyncSession, name: str, exclude: uuid.UUID | None = None) -> None:
    q = select(Vendor.id).where(func.lower(Vendor.name) == name.strip().lower())
    if exclude:
        q = q.where(Vendor.id != exclude)
    if (await db.execute(q)).first():
        raise HTTPException(status_code=400, detail="Un fournisseur porte déjà ce nom")


class VendorNew(BaseModel):
    """Nouveau fournisseur = une compagnie qui reçoit la pastille : une compagnie existante (company_id), ou un nom
    (la compagnie à ce nom si elle existe, sinon une nouvelle compagnie)."""
    company_id: uuid.UUID | None = None
    name: str | None = None
    default_category_id: uuid.UUID | None = None
    notes: str | None = None


@router.post("/vendors", status_code=status.HTTP_201_CREATED)
async def create_vendor(p: VendorNew, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    if p.company_id:
        co = await _get(db, Company, p.company_id, "Compagnie")
        await vendors_core.add_supplier_status(db, co, user.id)
    elif (p.name or "").strip():
        co = await vendors_core.new_supplier_company(db, p.name, user.id)
    else:
        raise HTTPException(status_code=400, detail="Choisis une compagnie ou tape un nom")
    v = await vendors_core.ensure_vendor(db, co)
    if p.default_category_id:
        v.default_category_id = p.default_category_id
    if p.notes:
        v.notes = p.notes
    await db.commit()
    return await _vendor_full(db, v)


@router.put("/vendors/{vid}")
async def update_vendor(vid: uuid.UUID, p: VendorIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Partie comptable. Le nom d'un fournisseur relié se change dans sa fiche compagnie ; relier une ancienne fiche à une
    compagnie lui pose la pastille."""
    v = await _get(db, Vendor, vid, "Fournisseur")
    if p.company_id and p.company_id != v.company_id:
        co = await _get(db, Company, p.company_id, "Compagnie")
        other = (await db.execute(select(Vendor).where(Vendor.company_id == co.id, Vendor.id != v.id))).scalar_one_or_none()
        if other:
            raise HTTPException(status_code=400, detail=f"« {co.name} » est déjà un fournisseur : une seule fiche par compagnie")
        v.company_id = co.id
        await db.flush()
        await vendors_core.add_supplier_status(db, co, user.id)
        await vendors_core.sync_name(db, co)
    elif not v.company_id:
        if not p.name.strip():
            raise HTTPException(status_code=400, detail="Nom requis")
        await _unique_vendor_name(db, p.name, exclude=vid)
        v.name = p.name.strip()
    for k in ("email", "phone", "address", "notes", "default_category_id", "is_active"):
        setattr(v, k, getattr(p, k))
    if "default_card_account_id" in p.model_fields_set:   # TASK-044.10 : absent de l'ecran d'avant = inchange
        v.default_card_account_id = p.default_card_account_id
    await db.commit()
    return await _vendor_full(db, v)


# ── Categories de depense ────────────────────────────────────────────────────

class CategoryIn(BaseModel):
    name: str
    claims_tax_credits: bool = True
    is_active: bool = True


@router.get("/categories")
async def list_categories(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(ExpenseCategory).order_by(ExpenseCategory.name))).scalars().all()
    return [{"id": str(c.id), "name": c.name, "claims_tax_credits": c.claims_tax_credits, "is_active": c.is_active} for c in rows]


@router.post("/categories", status_code=status.HTTP_201_CREATED)
async def create_category(p: CategoryIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    if not p.name.strip():
        raise HTTPException(status_code=400, detail="Nom requis")
    if (await db.execute(select(ExpenseCategory.id).where(func.lower(ExpenseCategory.name) == p.name.strip().lower()))).first():
        raise HTTPException(status_code=400, detail="Cette catégorie existe déjà")
    c = ExpenseCategory(name=p.name.strip(), claims_tax_credits=p.claims_tax_credits, is_active=p.is_active)
    db.add(c)
    await db.commit()
    return {"id": str(c.id), "name": c.name, "claims_tax_credits": c.claims_tax_credits, "is_active": c.is_active}


@router.put("/categories/{cid}")
async def update_category(cid: uuid.UUID, p: CategoryIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    c = await _get(db, ExpenseCategory, cid, "Catégorie")
    c.name, c.claims_tax_credits, c.is_active = p.name.strip(), p.claims_tax_credits, p.is_active
    await db.commit()
    return {"id": str(c.id), "name": c.name, "claims_tax_credits": c.claims_tax_credits, "is_active": c.is_active}


# ── Depenses ─────────────────────────────────────────────────────────────────

class ExpenseLineIn(BaseModel):
    line_class: str = "materiel_taxable"
    description: str | None = None
    amount: float
    tax_code: str = "tps_tvq"
    category_id: uuid.UUID | None = None


class ExpenseIn(BaseModel):
    expense_date: date
    vendor_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    description: str | None = None
    tax_mode: str = "exclusive"
    tax_code: str = "tps_tvq"
    amount: float
    paid_through: str | None = None
    bank_account_id: uuid.UUID | None = None
    reference: str | None = None
    notes: str | None = None
    lines: list[ExpenseLineIn] | None = None   # depense a plusieurs lignes (6 classes) ; sinon montant unique


def _expense_out(e: Expense, receipt_id=None) -> dict:
    return {"id": str(e.id), "expense_date": e.expense_date, "vendor_id": str(e.vendor_id) if e.vendor_id else None,
            "vendor_name": e.vendor.name if e.vendor else None, "category_id": str(e.category_id) if e.category_id else None,
            "category_name": e.category.name if e.category else None, "description": e.description,
            "tax_mode": e.tax_mode, "tax_code": e.tax_code, "amount": float(e.amount), "subtotal": float(e.subtotal),
            "tps_amount": float(e.tps_amount), "tvq_amount": float(e.tvq_amount), "total": float(e.total),
            "paid_through": e.paid_through, "bank_account_id": str(e.bank_account_id) if e.bank_account_id else None,
            "reference": e.reference, "notes": e.notes, "source": e.source,
            "recurring_id": str(e.recurring_id) if e.recurring_id else None,
            "lines": [{"id": str(l.id), "line_class": l.line_class, "class_label": LINE_CLASSES.get(l.line_class, l.line_class),
                       "description": l.description, "amount": float(l.amount), "tax_code": l.tax_code,
                       "category_id": str(l.category_id) if l.category_id else None} for l in e.lines],
            "receipt_id": str(receipt_id) if receipt_id else None}


def _apply_expense(e, p: ExpenseIn) -> None:
    _check_tax(p.tax_mode, p.tax_code)
    if p.lines:
        return _apply_expense_lines(e, p)
    if p.amount == 0:
        raise HTTPException(status_code=400, detail="Montant requis")
    for k, v in p.model_dump(exclude={"lines"}).items():
        setattr(e, k, Decimal(str(v)) if k == "amount" else v)
    if getattr(e, "lines", None):
        e.lines.clear()
    t = compute_taxes([(Decimal(str(p.amount)), p.tax_code)], p.tax_mode)
    e.subtotal, e.tps_amount, e.tvq_amount, e.total = t["subtotal"], t["tps_amount"], t["tvq_amount"], t["total"]


def _apply_expense_lines(e, p: ExpenseIn) -> None:
    """Depense a plusieurs lignes. Les taxes ne sont recalculees que si les montants ou les taxes des
    lignes changent : celles lues sur le recu (reellement payees) restent sinon."""
    new = [(Decimal(str(l.amount)).quantize(Decimal("0.01")), l.tax_code) for l in p.lines]
    old = [(l.amount, l.tax_code) for l in (e.lines or [])]
    old_mode = e.tax_mode
    for l in p.lines:
        _check_tax(p.tax_mode, l.tax_code)
        if l.line_class not in LINE_CLASSES:
            raise HTTPException(status_code=400, detail="Classe de ligne inconnue")
    for k, v in p.model_dump(exclude={"lines", "amount", "tax_code"}).items():
        setattr(e, k, v)
    if new != old or p.tax_mode != (old_mode or p.tax_mode) or not e.total:
        t = compute_taxes(new, p.tax_mode)
        e.subtotal, e.tps_amount, e.tvq_amount, e.total = t["subtotal"], t["tps_amount"], t["tvq_amount"], t["total"]
    e.tax_mode = p.tax_mode
    e.tax_code = "tps_tvq" if any(c != "aucune" for _, c in new) else "aucune"
    e.amount = e.total
    if e.lines is None:
        e.lines = []
    e.lines.clear()
    for n, l in enumerate(p.lines):
        e.lines.append(ExpenseLine(line_class=l.line_class, description=l.description, amount=Decimal(str(l.amount)).quantize(Decimal("0.01")),
                                   tax_code=l.tax_code, category_id=l.category_id or p.category_id, sort_order=n))


@router.get("/expenses/dashboard")
async def expenses_dashboard(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-059 : tableau de bord des depenses -- ce mois-ci / mois passe / cette annee, taxes payees (TPS+TVQ) ce mois-ci,
    comptes de depense qui coutent le plus ce mois-ci."""
    from datetime import timedelta
    today = clock.today()
    m0 = today.replace(day=1); p0 = (m0 - timedelta(days=1)).replace(day=1); y0 = today.replace(month=1, day=1)
    end = today + timedelta(days=1)
    async def agg(a, b):
        n, t, tx = (await db.execute(select(func.count(), func.coalesce(func.sum(Expense.total), 0),
                    func.coalesce(func.sum(Expense.tps_amount + Expense.tvq_amount), 0)).where(Expense.expense_date >= a, Expense.expense_date < b))).one()
        return {"n": n, "amount": float(t), "taxes": float(tx)}
    cats = (await db.execute(select(Expense.category_id, ExpenseCategory.name, func.count(), func.sum(Expense.total))
            .outerjoin(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
            .where(Expense.expense_date >= m0, Expense.expense_date < end).group_by(Expense.category_id, ExpenseCategory.name)
            .order_by(func.sum(Expense.total).desc()).limit(3))).all()
    return {"month": await agg(m0, end), "prev": await agg(p0, m0), "year": await agg(y0, end),
            "by_category": [{"category_id": str(c) if c else None, "name": n or "Plusieurs comptes", "n": k, "amount": float(a)} for c, n, k, a in cats]}


@router.get("/expenses")
async def list_expenses(limit: int | None = None, offset: int | None = None, db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_user)):
    from app.core.paging import page        # TASK-057 : 40 lignes, puis le reste
    rows = (await db.execute(page(select(Expense).order_by(Expense.expense_date.desc(), Expense.created_at.desc(), Expense.id.desc()),
                                  limit, offset))).scalars().all()
    receipts = dict((await db.execute(select(ReceiptDocument.expense_id, ReceiptDocument.id).where(ReceiptDocument.expense_id.is_not(None)))).all())
    counts = dict((await db.execute(select(ReceiptDocument.expense_id, func.count()).where(ReceiptDocument.expense_id.is_not(None))
                                    .group_by(ReceiptDocument.expense_id))).all())     # TASK-044.8 : trombone + nombre
    from app.models.bank_account import CardRepaymentAllocation, BankAccount
    from app.core.card_account import OWED_TYPES     # carte et compte de remboursement
    cards = set((await db.execute(select(BankAccount.id).where(BankAccount.account_type.in_(OWED_TYPES)))).scalars().all())
    repaid = dict((await db.execute(select(CardRepaymentAllocation.expense_id, func.sum(CardRepaymentAllocation.amount))
                                    .where(CardRepaymentAllocation.expense_id.is_not(None)).group_by(CardRepaymentAllocation.expense_id))).all())
    out = []
    for e in rows:
        o = _expense_out(e, receipts.get(e.id))
        o["document_count"] = counts.get(e.id, 0)
        if e.bank_account_id in cards:                   # TASK-044.10 : payee par la carte -- ce qui reste a se rembourser
            o["card_to_repay"] = float(e.total - repaid.get(e.id, ZERO))
        out.append(o)
    return out


@router.post("/expenses", status_code=status.HTTP_201_CREATED)
async def create_expense(p: ExpenseIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    e = Expense(lines=[])
    _apply_expense(e, p)
    db.add(e)
    await db.flush()
    await _card_after_expense(db, e.bank_account_id)
    await db.commit()
    return _expense_out(await _reload(db, Expense, e.id))


async def _card_after_expense(db: AsyncSession, *account_ids) -> None:
    """TASK-044.10 : une depense payee par la carte (ou qui ne l'est plus) -- la repartition des remboursements suit."""
    from app.core import card_account
    for acc in {a for a in account_ids if a}:
        if await card_account.is_card(db, acc):
            await card_account.allocate(db, acc)


@router.put("/expenses/{eid}")
async def update_expense(eid: uuid.UUID, p: ExpenseIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    e = await _get(db, Expense, eid, "Dépense")
    before = (e.bank_account_id, e.total)
    _apply_expense(e, p)
    if before != (e.bank_account_id, e.total):          # TASK-044.10 : montant ou compte change -> parts refaites
        await card_account.release_charge(db, expense_id=e.id)
    await db.flush()
    await _card_after_expense(db, before[0], e.bank_account_id)
    await db.commit()
    return _expense_out(await _reload(db, Expense, eid))


@router.delete("/expenses/{eid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_expense(eid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    e = await _get(db, Expense, eid, "Dépense")
    acc = e.bank_account_id
    await db.delete(e)
    await db.flush()
    await _card_after_expense(db, acc)
    await db.commit()


# ── Depenses periodiques ─────────────────────────────────────────────────────

class RecurringExpenseIn(BaseModel):
    name: str
    vendor_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    description: str | None = None
    tax_mode: str = "exclusive"
    tax_code: str = "tps_tvq"
    amount: float
    paid_through: str | None = None
    frequency: str = "mensuel"
    start_date: date
    end_date: date | None = None
    is_active: bool = True


def _cycle(start: date, freq: str, end: date | None, last: date | None) -> dict:
    """Prochain cycle a enregistrer : celui qui suit le dernier genere (ou le premier). Un cycle
    oublie n'est jamais perdu -- chaque generation rattrape le plus ancien cycle manquant."""
    nxt = start if not last else _cycle_bounds(start, freq, last)[1]
    cs, ce = _cycle_bounds(start, freq, nxt)
    return {"current_cycle_start": cs, "current_cycle_end": ce, "next_date": cs,
            "can_generate": not (end and cs > end) and cs <= clock.today()}


def _why_not(r, c: dict) -> str:
    if r.end_date and c["current_cycle_start"] > r.end_date:
        return f"Terminée : le prochain cycle ({c['current_cycle_start']}) est après la date de fin"
    return f"Rien à enregistrer : le prochain cycle commence le {c['current_cycle_start']}"


def _rexp_out(r: RecurringExpense) -> dict:
    t = compute_taxes([(r.amount, r.tax_code)], r.tax_mode)
    return {"id": str(r.id), "name": r.name, "vendor_id": str(r.vendor_id) if r.vendor_id else None,
            "vendor_name": r.vendor.name if r.vendor else None, "category_id": str(r.category_id) if r.category_id else None,
            "category_name": r.category.name if r.category else None, "description": r.description, "tax_mode": r.tax_mode,
            "tax_code": r.tax_code, "amount": float(r.amount), "total": float(t["total"]), "paid_through": r.paid_through,
            "frequency": r.frequency, "start_date": r.start_date, "end_date": r.end_date,
            "last_generated_date": r.last_generated_date, "is_active": r.is_active,
            **_cycle(r.start_date, r.frequency, r.end_date, r.last_generated_date)}


def _check_dates(start: date, end: date | None) -> None:
    if end and end < start:
        raise HTTPException(status_code=400, detail="La date de fin doit suivre la date de début")


@router.get("/recurring-expenses")
async def list_recurring_expenses(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(RecurringExpense).order_by(RecurringExpense.start_date))).scalars().all()
    return [_rexp_out(r) for r in rows]


@router.post("/recurring-expenses", status_code=status.HTTP_201_CREATED)
async def create_recurring_expense(p: RecurringExpenseIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    _check_tax(p.tax_mode, p.tax_code); _check_freq(p.frequency); _check_dates(p.start_date, p.end_date)
    r = RecurringExpense(**{**p.model_dump(), "amount": Decimal(str(p.amount))})
    db.add(r)
    await db.commit()
    return _rexp_out(await _reload(db, RecurringExpense, r.id))


@router.put("/recurring-expenses/{rid}")
async def update_recurring_expense(rid: uuid.UUID, p: RecurringExpenseIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    r = await _get(db, RecurringExpense, rid, "Dépense périodique")
    _check_tax(p.tax_mode, p.tax_code); _check_freq(p.frequency); _check_dates(p.start_date, p.end_date)
    for k, v in p.model_dump().items():
        setattr(r, k, Decimal(str(v)) if k == "amount" else v)
    await db.commit()
    return _rexp_out(await _reload(db, RecurringExpense, rid))


class NothingDue(Exception):
    pass


async def _lock(db: AsyncSession, model, rid: uuid.UUID):
    """Verrouille la periodique pendant la generation (bouton + creation automatique simultanes)."""
    await db.execute(select(model.id).where(model.id == rid).with_for_update())
    r = await _get(db, model, rid, "Périodique")
    await db.refresh(r)
    return r


async def create_recurring_expense(db: AsyncSession, r: RecurringExpense) -> Expense:
    """Depense du prochain cycle manquant ; leve NothingDue sinon. Ne fait pas le commit."""
    c = _cycle(r.start_date, r.frequency, r.end_date, r.last_generated_date)
    if not r.is_active:
        raise NothingDue("Récurrence inactive : réactivez-la d'abord")
    if not c["can_generate"]:
        raise NothingDue(_why_not(r, c))
    e = Expense(recurring_id=r.id, source="recurring")
    _apply_expense(e, ExpenseIn(expense_date=c["current_cycle_start"], vendor_id=r.vendor_id, category_id=r.category_id,
                                description=r.description or r.name, tax_mode=r.tax_mode, tax_code=r.tax_code,
                                amount=float(r.amount), paid_through=r.paid_through))
    db.add(e)
    r.last_generated_date = c["current_cycle_start"]
    await db.flush()
    return e


@router.post("/recurring-expenses/{rid}/generate", status_code=status.HTTP_201_CREATED)
async def generate_recurring_expense(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    r = await _lock(db, RecurringExpense, rid)
    try:
        e = await create_recurring_expense(db, r)
    except NothingDue as ex:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(ex))
    await db.commit()
    return _expense_out(await _reload(db, Expense, e.id))


@router.delete("/recurring-expenses/{rid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_recurring_expense(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Les depenses deja enregistrees restent (lien recurring_id remis a vide)."""
    await db.delete(await _get(db, RecurringExpense, rid, "Dépense périodique"))
    await db.commit()


# ── Factures fournisseurs ────────────────────────────────────────────────────

class BillLineIn(BaseModel):
    description: str = ""
    category_id: uuid.UUID | None = None
    qty: float = 1
    rate: float = 0
    tax_code: str = "tps_tvq"


class BillIn(BaseModel):
    vendor_id: uuid.UUID
    bill_number: str | None = None
    bill_date: date
    due_date: date | None = None
    tax_mode: str = "exclusive"
    adjustment: float = 0
    notes: str | None = None
    is_draft: bool = False
    lines: list[BillLineIn]


async def _bill_balances(db: AsyncSession, bill_ids: list | None = None) -> dict:
    """Montant regle par facture = paiements + avoirs appliques."""
    out: dict = {}
    for model in (VendorPaymentAllocation, VendorCreditAllocation):
        q = select(model.bill_id, func.sum(model.amount)).group_by(model.bill_id)
        if bill_ids is not None:
            q = q.where(model.bill_id.in_(bill_ids))
        for bid, s in (await db.execute(q)).all():
            out[bid] = out.get(bid, ZERO) + Decimal(s)
    return out


def _bill_status(b: Bill, paid: Decimal) -> str:
    if b.status in ("brouillon", "annulee"):
        return b.status
    if paid >= b.total:
        return "payee"
    if paid > 0:
        return "partielle"
    return "en_retard" if b.due_date and b.due_date < clock.today() else "ouverte"


async def recalc_bill_status(db: AsyncSession, bill_id: uuid.UUID) -> None:
    b = await db.get(Bill, bill_id)
    if b:
        b.status = _bill_status(b, (await _bill_balances(db, [bill_id])).get(bill_id, ZERO))


def _bill_out(b: Bill, paid: Decimal, with_lines: bool = False) -> dict:
    d = {"id": str(b.id), "vendor_id": str(b.vendor_id), "vendor_name": b.vendor.name, "bill_number": b.bill_number,
         "bill_date": b.bill_date, "due_date": b.due_date, "status": b.status, "tax_mode": b.tax_mode,
         "subtotal": float(b.subtotal), "tps_amount": float(b.tps_amount), "tvq_amount": float(b.tvq_amount),
         "adjustment": float(b.adjustment or 0), "total": float(b.total), "paid": float(paid), "balance": float(max(ZERO, b.total - paid)) if b.status not in ("brouillon", "annulee") else 0.0,
         "notes": b.notes, "source": b.source, "recurring_id": str(b.recurring_id) if b.recurring_id else None}
    if with_lines:
        d["lines"] = [{"id": str(l.id), "description": l.description, "category_id": str(l.category_id) if l.category_id else None,
                       "category_name": l.category.name if l.category else None, "qty": float(l.qty), "rate": float(l.rate),
                       "line_total": float(l.line_total), "tax_code": l.tax_code} for l in b.lines]
    return d


def _apply_bill(b: Bill, p: BillIn) -> None:
    _check_tax(p.tax_mode)
    if not p.lines:
        raise HTTPException(status_code=400, detail="Au moins une ligne")
    b.vendor_id, b.bill_number, b.bill_date, b.due_date = p.vendor_id, p.bill_number, p.bill_date, p.due_date
    b.tax_mode, b.notes = p.tax_mode, p.notes
    b.lines.clear()
    items = []
    for n, l in enumerate(p.lines):
        _check_tax(p.tax_mode, l.tax_code)
        total = _money(Decimal(str(l.qty)) * Decimal(str(l.rate)))
        b.lines.append(BillLine(description=l.description, category_id=l.category_id, qty=Decimal(str(l.qty)),
                                rate=Decimal(str(l.rate)), line_total=total, tax_code=l.tax_code, sort_order=n))
        items.append((total, l.tax_code))
    t = compute_taxes(items, p.tax_mode)
    b.adjustment = _money(p.adjustment or 0)
    if abs(b.adjustment) > 1:
        raise HTTPException(status_code=400, detail="Ajustement d'arrondi limité à 1 $")
    b.subtotal, b.tps_amount, b.tvq_amount = t["subtotal"], t["tps_amount"], t["tvq_amount"]
    b.total = t["total"] + b.adjustment


@router.get("/bills")
async def list_bills(limit: int | None = None, offset: int | None = None, db: AsyncSession = Depends(get_db),
                     _: User = Depends(get_current_user)):
    from app.core.paging import page        # TASK-057 : 40 lignes, puis le reste
    bills = (await db.execute(page(select(Bill).order_by(Bill.bill_date.desc(), Bill.created_at.desc(), Bill.id.desc()), limit, offset))).scalars().all()
    bal = await _bill_balances(db, [b.id for b in bills])
    return [_bill_out(b, bal.get(b.id, ZERO)) for b in bills]


@router.get("/bills/dashboard")
async def bills_dashboard(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-059 (Philippe 2026-11-14) : tableau de bord des factures fournisseurs (comptes a payer) -- ce que je dois,
    en retard par age, a venir, paye ce mois-ci, a qui je dois le plus ; ce mois-ci (factures recues, depenses, brouillons)."""
    from datetime import timedelta
    today = clock.today()
    bills = (await db.execute(select(Bill).where(Bill.status.in_(["ouverte", "partielle", "en_retard"])))).scalars().all()
    paid = await _bill_balances(db, [b.id for b in bills])
    out = {"owed": ZERO, "owed_n": 0, "overdue": ZERO, "overdue_n": 0, "upcoming": ZERO, "upcoming_n": 0, "due_7": ZERO, "due_7_n": 0,
           "aging": {"1_30": [ZERO, 0], "31_60": [ZERO, 0], "61_90": [ZERO, 0], "90p": [ZERO, 0]}}
    by_v: dict = {}
    for b in bills:
        bal = b.total - paid.get(b.id, ZERO)
        if bal <= Decimal("0.004"):
            continue
        out["owed"] += bal; out["owed_n"] += 1
        v = by_v.setdefault(b.vendor_id, {"vendor_id": str(b.vendor_id), "name": b.vendor.name, "owed": ZERO, "n": 0})
        v["owed"] += bal; v["n"] += 1
        if b.due_date and b.due_date < today:
            out["overdue"] += bal; out["overdue_n"] += 1
            days = (today - b.due_date).days
            k = "1_30" if days <= 30 else "31_60" if days <= 60 else "61_90" if days <= 90 else "90p"
            out["aging"][k][0] += bal; out["aging"][k][1] += 1
        else:
            out["upcoming"] += bal; out["upcoming_n"] += 1
            if b.due_date and (b.due_date - today).days <= 7:
                out["due_7"] += bal; out["due_7_n"] += 1
    m0 = today.replace(day=1)
    p0 = (m0 - timedelta(days=1)).replace(day=1)
    end = today + timedelta(days=1)
    async def total(col, datecol, a, b, *where):
        return Decimal((await db.execute(select(func.coalesce(func.sum(col), 0)).where(datecol >= a, datecol < b, *where))).scalar())
    paid_month = await total(VendorPayment.amount, VendorPayment.payment_date, m0, end)
    paid_prev = await total(VendorPayment.amount, VendorPayment.payment_date, p0, m0)
    bills_month = await total(Bill.total, Bill.bill_date, m0, end, Bill.status.not_in(["brouillon", "annulee"]))
    bills_month_n = (await db.execute(select(func.count()).select_from(Bill).where(
        Bill.bill_date >= m0, Bill.bill_date < end, Bill.status.not_in(["brouillon", "annulee"])))).scalar()
    expenses_month = await total(Expense.total, Expense.expense_date, m0, end)
    expenses_prev = await total(Expense.total, Expense.expense_date, p0, m0)
    drafts = (await db.execute(select(func.count()).select_from(Bill).where(Bill.status == "brouillon"))).scalar()
    f = lambda v: float(round(v, 2))
    top = sorted(by_v.values(), key=lambda v: -v["owed"])[:5]
    return {"today": today, "owed": f(out["owed"]), "owed_n": out["owed_n"], "vendors_owed": len(by_v),
            "overdue": f(out["overdue"]), "overdue_n": out["overdue_n"], "upcoming": f(out["upcoming"]), "upcoming_n": out["upcoming_n"],
            "due_7": f(out["due_7"]), "due_7_n": out["due_7_n"],
            "aging": {k: {"amount": f(v[0]), "n": v[1]} for k, v in out["aging"].items()},
            "paid_month": f(paid_month), "paid_prev": f(paid_prev), "bills_month": f(bills_month), "bills_month_n": bills_month_n,
            "expenses_month": f(expenses_month), "expenses_prev": f(expenses_prev), "drafts": drafts,
            "top": [{**v, "owed": f(v["owed"])} for v in top]}


@router.get("/bills/open")
async def open_bills(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Factures avec un solde, tous fournisseurs -- pour repartir un paiement groupe."""
    bills = (await db.execute(select(Bill).where(Bill.status.in_(["ouverte", "partielle", "en_retard"])).order_by(Bill.bill_date))).scalars().all()
    bal = await _bill_balances(db, [b.id for b in bills])
    return [_bill_out(b, bal.get(b.id, ZERO)) for b in bills if b.total - bal.get(b.id, ZERO) > 0]


@router.get("/bills/{bid}")
async def get_bill(bid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _get(db, Bill, bid, "Facture fournisseur")
    b = await _reload(db, Bill, bid)
    paid = (await _bill_balances(db, [bid])).get(bid, ZERO)
    out = _bill_out(b, paid, with_lines=True)
    pays = (await db.execute(select(VendorPayment, VendorPaymentAllocation.amount)
                             .join(VendorPaymentAllocation, VendorPaymentAllocation.payment_id == VendorPayment.id)
                             .where(VendorPaymentAllocation.bill_id == bid))).all()
    creds = (await db.execute(select(VendorCredit, VendorCreditAllocation.amount)
                              .join(VendorCreditAllocation, VendorCreditAllocation.credit_id == VendorCredit.id)
                              .where(VendorCreditAllocation.bill_id == bid))).all()
    from app.core import card_account
    from app.models.bank_account import BankAccount
    out["payments"] = []
    for p, a in pays:
        o = {"id": str(p.id), "date": p.payment_date, "amount": float(a), "method": p.method, "reference": p.reference,
             "payee": p.vendor.name if p.vendor else p.payee_label}
        acc = await db.get(BankAccount, p.bank_account_id) if p.bank_account_id else None
        if acc and acc.account_type in ("credit_card", "reimbursement"):     # TASK-044.10 : payee par la carte (ou un compte de remboursement), remboursee (ou pas) ensuite
            o["card_name"] = acc.name
            o["card_reimbursed"] = await card_account.reimbursements_of(db, vendor_payment_id=p.id)
            o["card_to_repay"] = float(Decimal(p.amount) - sum((Decimal(str(x["amount"])) for x in o["card_reimbursed"]), ZERO))
        out["payments"].append(o)
    out["credits"] = [{"id": str(c.id), "date": c.credit_date, "amount": float(a), "number": c.credit_number} for c, a in creds]
    docs = (await db.execute(select(BillDocument).where(BillDocument.bill_id == bid).order_by(BillDocument.created_at))).scalars().all()
    out["documents"] = [_bill_doc_out(d) for d in docs]
    return out


@router.post("/bills", status_code=status.HTTP_201_CREATED)
async def create_bill(p: BillIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _get(db, Vendor, p.vendor_id, "Fournisseur")
    from app.core import card_account
    b = Bill(status="brouillon" if p.is_draft else "ouverte", lines=[])
    _apply_bill(b, p)
    db.add(b)
    await db.flush()
    await recalc_bill_status(db, b.id)
    if await card_account.pay_bill_by_card(db, b):       # TASK-044.10 : fournisseur paye par la carte
        await recalc_bill_status(db, b.id)
    await db.commit()
    return await get_bill(b.id, db)


@router.put("/bills/{bid}")
async def update_bill(bid: uuid.UUID, p: BillIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    b = await _get(db, Bill, bid, "Facture fournisseur")
    _apply_bill(b, p)
    if b.status == "brouillon" and not p.is_draft:
        b.status = "ouverte"
    await db.flush()
    await _card_follow_bill(db, b)                       # TASK-044.10
    paid = (await _bill_balances(db, [bid])).get(bid, ZERO)
    if paid > b.total:
        raise HTTPException(status_code=400, detail="Le total ne peut pas être inférieur à ce qui est déjà réglé")
    await recalc_bill_status(db, bid)
    await db.commit()
    return await get_bill(bid, db)


async def _card_payments_of_bill(db: AsyncSession, bid) -> list:
    return list((await db.execute(select(VendorPayment).join(VendorPaymentAllocation, VendorPaymentAllocation.payment_id == VendorPayment.id)
                                  .where(VendorPaymentAllocation.bill_id == bid, VendorPayment.source == "card"))).scalars().all())


async def _card_follow_bill(db: AsyncSession, b: Bill) -> None:
    """TASK-044.10 : la facture payee automatiquement par la carte suit son total et sa date ; une facture qui sort
    du brouillon d'un fournisseur paye par la carte est payee par la carte."""
    from app.core import card_account
    cps = await _card_payments_of_bill(db, b.id)
    if len(cps) == 1 and len(cps[0].allocations) == 1 and (cps[0].amount != b.total or cps[0].payment_date != b.bill_date):
        p = cps[0]
        await card_account.release_charge(db, vendor_payment_id=p.id)
        p.amount, p.payment_date, p.allocations[0].amount = b.total, b.bill_date, b.total
        await db.flush()
        await card_account.allocate(db, p.bank_account_id)
    elif not cps:
        await card_account.pay_bill_by_card(db, b)


@router.delete("/bills/{bid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bill(bid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    from app.models.bank_account import CardRepaymentAllocation
    b = await _get(db, Bill, bid, "Facture fournisseur")
    cps = await _card_payments_of_bill(db, bid)          # TASK-044.10 : payee par la carte, pas encore remboursee -> retiree avec
    if cps and not (await db.execute(select(func.count()).select_from(CardRepaymentAllocation)
                                     .where(CardRepaymentAllocation.vendor_payment_id.in_([p.id for p in cps])))).scalar_one():
        for p in cps:
            if len(p.allocations) == 1:
                await db.delete(p)
        await db.flush()
    if (await _bill_balances(db, [bid])).get(bid, ZERO) > 0:
        raise HTTPException(status_code=400, detail="Facture déjà réglée en partie : retirez d'abord ses paiements")
    await db.delete(b)
    await db.commit()


# ── Documents des factures fournisseurs (TASK-044.7) ─────────────────────────

def _bill_doc_out(d: BillDocument) -> dict:
    return {"id": str(d.id), "filename": d.filename, "mime": d.mime, "size": d.size, "source": d.source, "created_at": d.created_at}


def store_bill_document(bill_id: uuid.UUID, raw: bytes, name: str, mime: str | None, source: str, user_id) -> BillDocument:
    """Garde le fichier dans storage/bill_documents/<facture>/ (le nom d'origine est garde pour l'affichage)."""
    d = BillDocument(id=uuid.uuid4(), bill_id=bill_id, filename=(name or "document")[:255], mime=mime, size=len(raw),
                     sha256=hashlib.sha256(raw).hexdigest(), source=source, uploaded_by=user_id, stored_path="")
    folder = BILL_DOCS_DIR / str(bill_id)
    folder.mkdir(parents=True, exist_ok=True)
    safe = _re.sub(r"[^A-Za-z0-9._-]+", "_", d.filename)[-100:]
    path = folder / f"{d.id}_{safe}"
    path.write_bytes(raw)
    d.stored_path = str(path)
    return d


@router.post("/bills/{bid}/documents", status_code=status.HTTP_201_CREATED)
async def upload_bill_documents(bid: uuid.UUID, files: list[UploadFile] = File(...), db: AsyncSession = Depends(get_db),
                                user: User = Depends(get_current_user)):
    await _get(db, Bill, bid, "Facture fournisseur")
    created = []
    for f in files:
        raw = await f.read()
        if len(raw) > MAX_RECEIPT_BYTES:
            raise HTTPException(status_code=400, detail=f"{f.filename} : fichier trop volumineux (25 Mo maximum)")
        d = store_bill_document(bid, raw, f.filename, f.content_type, "manual", user.id)
        db.add(d)
        created.append(d)
    await db.commit()
    return [_bill_doc_out(d) for d in created]


@router.get("/bills/{bid}/documents/{did}/file")
async def bill_document_file(bid: uuid.UUID, did: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    d = await _get(db, BillDocument, did, "Document")
    if d.bill_id != bid or not Path(d.stored_path).exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    return FileResponse(d.stored_path, filename=d.filename, media_type=d.mime or None)


@router.delete("/bills/{bid}/documents/{did}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bill_document(bid: uuid.UUID, did: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    d = await _get(db, BillDocument, did, "Document")
    if d.bill_id != bid:
        raise HTTPException(status_code=404, detail="Document introuvable")
    Path(d.stored_path).unlink(missing_ok=True)
    await db.delete(d)
    await db.commit()


# ── Factures fournisseurs periodiques ────────────────────────────────────────

class RecurringBillIn(BaseModel):
    name: str
    vendor_id: uuid.UUID
    tax_mode: str = "exclusive"
    frequency: str = "mensuel"
    start_date: date
    end_date: date | None = None
    is_active: bool = True
    notes: str | None = None
    lines: list[BillLineIn]


def _rbill_out(r: RecurringBill) -> dict:
    items = [(_money(l.qty * l.rate), l.tax_code) for l in r.lines]
    t = compute_taxes(items, r.tax_mode) if items else {"total": ZERO}
    return {"id": str(r.id), "name": r.name, "vendor_id": str(r.vendor_id), "vendor_name": r.vendor.name, "tax_mode": r.tax_mode,
            "frequency": r.frequency, "start_date": r.start_date, "end_date": r.end_date, "last_generated_date": r.last_generated_date,
            "is_active": r.is_active, "notes": r.notes, "total": float(t["total"]),
            "lines": [{"description": l.description, "category_id": str(l.category_id) if l.category_id else None, "qty": float(l.qty),
                       "rate": float(l.rate), "tax_code": l.tax_code} for l in r.lines],
            **_cycle(r.start_date, r.frequency, r.end_date, r.last_generated_date)}


def _apply_rbill(r: RecurringBill, p: RecurringBillIn) -> None:
    _check_tax(p.tax_mode); _check_freq(p.frequency); _check_dates(p.start_date, p.end_date)
    if not p.lines:
        raise HTTPException(status_code=400, detail="Au moins une ligne")
    for k in ("name", "vendor_id", "tax_mode", "frequency", "start_date", "end_date", "is_active", "notes"):
        setattr(r, k, getattr(p, k))
    r.lines.clear()
    for n, l in enumerate(p.lines):
        _check_tax(p.tax_mode, l.tax_code)
        r.lines.append(RecurringBillLine(description=l.description, category_id=l.category_id, qty=Decimal(str(l.qty)),
                                         rate=Decimal(str(l.rate)), tax_code=l.tax_code, sort_order=n))


@router.get("/recurring-bills")
async def list_recurring_bills(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(RecurringBill).order_by(RecurringBill.start_date))).scalars().all()
    return [_rbill_out(r) for r in rows]


@router.post("/recurring-bills", status_code=status.HTTP_201_CREATED)
async def create_recurring_bill(p: RecurringBillIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _get(db, Vendor, p.vendor_id, "Fournisseur")
    r = RecurringBill(lines=[])
    _apply_rbill(r, p)
    db.add(r)
    await db.commit()
    return _rbill_out(await _reload(db, RecurringBill, r.id))


@router.put("/recurring-bills/{rid}")
async def update_recurring_bill(rid: uuid.UUID, p: RecurringBillIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    r = await _get(db, RecurringBill, rid, "Facture périodique")
    _apply_rbill(r, p)
    await db.commit()
    return _rbill_out(await _reload(db, RecurringBill, rid))


async def create_recurring_bill(db: AsyncSession, r: RecurringBill) -> Bill:
    """Facture fournisseur du prochain cycle manquant ; leve NothingDue sinon. Ne fait pas le commit."""
    c = _cycle(r.start_date, r.frequency, r.end_date, r.last_generated_date)
    if not r.is_active:
        raise NothingDue("Récurrence inactive : réactivez-la d'abord")
    if not c["can_generate"]:
        raise NothingDue(_why_not(r, c))
    if not r.lines:
        raise NothingDue("Aucune ligne")
    b = Bill(status="ouverte", recurring_id=r.id, source="recurring", lines=[])
    _apply_bill(b, BillIn(vendor_id=r.vendor_id, bill_date=c["current_cycle_start"], due_date=c["current_cycle_start"],
                          tax_mode=r.tax_mode, notes=f"Générée depuis la facture périodique « {r.name} »",
                          lines=[BillLineIn(description=l.description, category_id=l.category_id, qty=float(l.qty),
                                            rate=float(l.rate), tax_code=l.tax_code) for l in r.lines]))
    db.add(b)
    r.last_generated_date = c["current_cycle_start"]
    await db.flush()
    await recalc_bill_status(db, b.id)
    from app.core import card_account
    if await card_account.pay_bill_by_card(db, b):       # TASK-044.10 : fournisseur paye par la carte
        await recalc_bill_status(db, b.id)
    return b


@router.post("/recurring-bills/{rid}/generate", status_code=status.HTTP_201_CREATED)
async def generate_recurring_bill(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    r = await _lock(db, RecurringBill, rid)
    try:
        b = await create_recurring_bill(db, r)
    except NothingDue as ex:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(ex))
    await db.commit()
    return await get_bill(b.id, db)


@router.delete("/recurring-bills/{rid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_recurring_bill(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Les factures deja generees restent (lien recurring_id remis a vide)."""
    await db.delete(await _get(db, RecurringBill, rid, "Facture périodique"))
    await db.commit()


# ── Paiements effectues (groupes) ────────────────────────────────────────────

class AllocIn(BaseModel):
    bill_id: uuid.UUID
    amount: float


class VendorPaymentIn(BaseModel):
    payment_date: date
    vendor_id: uuid.UUID | None = None
    payee_label: str | None = None
    amount: float
    method: str | None = None
    reference: str | None = None
    bank_account_id: uuid.UUID | None = None
    notes: str | None = None
    allocations: list[AllocIn] = []


async def _alloc_bills(db: AsyncSession, payments) -> dict:
    """{facture: Bill} des factures reglees par ces paiements, en UNE requete (sans leurs lignes)."""
    from sqlalchemy.orm import noload
    ids = {a.bill_id for p in payments for a in p.allocations}
    if not ids:
        return {}
    return {b.id: b for b in (await db.execute(select(Bill).options(noload(Bill.lines)).where(Bill.id.in_(ids)))).scalars().all()}


async def _payments_out(db: AsyncSession, payments) -> list[dict]:
    """Comme _payment_out pour une liste : les factures lues une seule fois pour tous (avant : 4 requetes par paiement ;
    fiche compagnie, 2026-11-01)."""
    bills = await _alloc_bills(db, payments)
    return [_payment_dict(p, bills) for p in payments]


async def _payment_out(db: AsyncSession, p: VendorPayment) -> dict:
    return _payment_dict(p, await _alloc_bills(db, [p]))


def _payment_dict(p: VendorPayment, bills: dict) -> dict:
    return {"id": str(p.id), "payment_date": p.payment_date, "vendor_id": str(p.vendor_id) if p.vendor_id else None,
            "payee": p.vendor.name if p.vendor else p.payee_label, "payee_label": p.payee_label, "amount": float(p.amount),
            "method": p.method, "reference": p.reference, "notes": p.notes, "source": p.source,
            "bank_account_id": str(p.bank_account_id) if p.bank_account_id else None,
            "allocated": float(sum((a.amount for a in p.allocations), ZERO)),
            "allocations": [{"bill_id": str(a.bill_id), "amount": float(a.amount), "bill_number": bills[a.bill_id].bill_number,
                             "vendor_name": bills[a.bill_id].vendor.name, "bill_date": bills[a.bill_id].bill_date}
                            for a in p.allocations if a.bill_id in bills]}


async def _apply_allocations(db: AsyncSession, allocs: list[AllocIn], total: Decimal, own_model, own_id, same_vendor: uuid.UUID | None = None) -> list:
    if sum((Decimal(str(a.amount)) for a in allocs), ZERO) > total:
        raise HTTPException(status_code=400, detail="La répartition dépasse le montant")
    paid = await _bill_balances(db, [a.bill_id for a in allocs])
    # Ce qui est deja reparti par CE document (en modification) ne compte pas contre lui-meme
    mine = {a.bill_id: a.amount for a in (await db.execute(select(own_model).where(
        (own_model.payment_id if own_model is VendorPaymentAllocation else own_model.credit_id) == own_id))).scalars().all()} if own_id else {}
    for a in allocs:
        b = await _get(db, Bill, a.bill_id, "Facture fournisseur")
        if a.amount <= 0:
            raise HTTPException(status_code=400, detail="Montant de répartition invalide")
        if b.status in ("brouillon", "annulee"):
            raise HTTPException(status_code=400, detail=f"Facture {b.bill_number or b.id} en brouillon ou annulée")
        if same_vendor and b.vendor_id != same_vendor:
            raise HTTPException(status_code=400, detail="Un avoir ne s'applique qu'aux factures du même fournisseur")
        left = b.total - paid.get(b.id, ZERO) + mine.get(b.id, ZERO)
        if Decimal(str(a.amount)) > left:
            raise HTTPException(status_code=400, detail=f"Facture {b.bill_number or ''} : il ne reste que {left} $ à régler")
    return [a.bill_id for a in allocs]


@router.get("/payments/dashboard")
async def vendor_payments_dashboard(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-059 : tableau de bord des paiements effectues -- ce mois-ci / mois passe / cette annee, pas encore repartis
    sur une facture, par mode et a qui ce mois-ci."""
    from datetime import timedelta
    today = clock.today()
    m0 = today.replace(day=1); p0 = (m0 - timedelta(days=1)).replace(day=1); y0 = today.replace(month=1, day=1)
    end = today + timedelta(days=1)
    async def agg(a, b):
        n, t = (await db.execute(select(func.count(), func.coalesce(func.sum(VendorPayment.amount), 0))
                .where(VendorPayment.payment_date >= a, VendorPayment.payment_date < b))).one()
        return {"n": n, "amount": float(t)}
    alloc = (select(VendorPaymentAllocation.payment_id, func.sum(VendorPaymentAllocation.amount).label("s"))
             .group_by(VendorPaymentAllocation.payment_id).subquery())
    left = VendorPayment.amount - func.coalesce(alloc.c.s, 0)
    un_n, un_t = (await db.execute(select(func.count(), func.coalesce(func.sum(left), 0)).outerjoin(alloc, alloc.c.payment_id == VendorPayment.id)
                  .where(left > Decimal("0.004")))).one()
    month = (VendorPayment.payment_date >= m0, VendorPayment.payment_date < end)
    methods = (await db.execute(select(VendorPayment.method, func.count(), func.sum(VendorPayment.amount)).where(*month)
               .group_by(VendorPayment.method).order_by(func.sum(VendorPayment.amount).desc()).limit(3))).all()
    payee = func.coalesce(Vendor.name, VendorPayment.payee_label, "—")
    payees = (await db.execute(select(payee, func.count(), func.sum(VendorPayment.amount)).outerjoin(Vendor, Vendor.id == VendorPayment.vendor_id)
              .where(*month).group_by(payee).order_by(func.sum(VendorPayment.amount).desc()).limit(3))).all()
    return {"month": await agg(m0, end), "prev": await agg(p0, m0), "year": await agg(y0, end),
            "unallocated": {"n": un_n, "amount": float(un_t)},
            "by_method": [{"name": m or "—", "n": n, "amount": float(a)} for m, n, a in methods],
            "by_payee": [{"name": m, "n": n, "amount": float(a)} for m, n, a in payees]}


@router.get("/payments")
async def list_vendor_payments(limit: int | None = None, offset: int | None = None, db: AsyncSession = Depends(get_db),
                               _: User = Depends(get_current_user)):
    from app.core.paging import page        # TASK-057 : 40 lignes, puis le reste
    rows = (await db.execute(page(select(VendorPayment).order_by(VendorPayment.payment_date.desc(), VendorPayment.created_at.desc(),
                                                                 VendorPayment.id.desc()), limit, offset))).scalars().all()
    return await _payments_out(db, rows)           # factures lues en une fois (avant : une lecture par paiement, ~4,5 s)


async def _save_payment(db: AsyncSession, p: VendorPaymentIn, vp: VendorPayment | None) -> VendorPayment:
    if p.amount <= 0:
        raise HTTPException(status_code=400, detail="Montant requis")
    if not p.vendor_id and not (p.payee_label or "").strip():
        raise HTTPException(status_code=400, detail="Indiquez le fournisseur ou à qui le paiement a été fait (ex. carte de crédit)")
    await _apply_allocations(db, p.allocations, Decimal(str(p.amount)), VendorPaymentAllocation, vp.id if vp else None)
    before = [a.bill_id for a in vp.allocations] if vp else []
    if vp is None:
        vp = VendorPayment(allocations=[])
        db.add(vp)
    for k in ("payment_date", "vendor_id", "payee_label", "method", "reference", "bank_account_id", "notes"):
        setattr(vp, k, getattr(p, k))
    vp.amount = Decimal(str(p.amount))
    vp.allocations.clear()
    for a in p.allocations:
        vp.allocations.append(VendorPaymentAllocation(bill_id=a.bill_id, amount=Decimal(str(a.amount))))
    await db.flush()
    for bid in set(before) | {a.bill_id for a in p.allocations}:
        await recalc_bill_status(db, bid)
    await db.commit()
    return vp


@router.post("/payments", status_code=status.HTTP_201_CREATED)
async def create_vendor_payment(p: VendorPaymentIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    vp = await _save_payment(db, p, None)
    if await card_account.is_card(db, p.bank_account_id):     # TASK-044.10 : achat paye par la carte
        await card_account.allocate(db, p.bank_account_id)
        await db.commit()
    return await _payment_out(db, await _reload(db, VendorPayment, vp.id))


@router.put("/payments/{pid}")
async def update_vendor_payment(pid: uuid.UUID, p: VendorPaymentIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    vp = await _get(db, VendorPayment, pid, "Paiement")
    before = vp.bank_account_id
    await card_account.release_charge(db, vendor_payment_id=pid)     # TASK-044.10 : parts refaites apres la modification
    await _save_payment(db, p, vp)
    for acc in {before, p.bank_account_id}:
        if await card_account.is_card(db, acc):
            await card_account.allocate(db, acc)
    await db.commit()
    return await _payment_out(db, await _reload(db, VendorPayment, pid))


@router.delete("/payments/{pid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_vendor_payment(pid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    vp = await _get(db, VendorPayment, pid, "Paiement")
    bills = [a.bill_id for a in vp.allocations]
    acc = vp.bank_account_id
    await db.delete(vp)
    await db.flush()
    for bid in bills:
        await recalc_bill_status(db, bid)
    if await card_account.is_card(db, acc):                   # TASK-044.10 : sa part de remboursement va a l'achat suivant
        await card_account.allocate(db, acc)
    await db.commit()


# ── Avoirs fournisseur ───────────────────────────────────────────────────────

class VendorCreditIn(BaseModel):
    vendor_id: uuid.UUID
    credit_number: str | None = None
    credit_date: date
    tax_mode: str = "exclusive"
    tax_code: str = "tps_tvq"
    amount: float
    category_id: uuid.UUID | None = None
    description: str | None = None
    allocations: list[AllocIn] = []


def _credit_out(c: VendorCredit) -> dict:
    applied = sum((a.amount for a in c.allocations), ZERO)
    return {"id": str(c.id), "vendor_id": str(c.vendor_id), "vendor_name": c.vendor.name, "credit_number": c.credit_number,
            "credit_date": c.credit_date, "tax_mode": c.tax_mode, "tax_code": c.tax_code, "amount": float(c.amount),
            "subtotal": float(c.subtotal), "tps_amount": float(c.tps_amount), "tvq_amount": float(c.tvq_amount),
            "total": float(c.total), "applied": float(applied), "refunded": float(c.refunded or 0),
            "remaining": float(c.total - applied - (c.refunded or ZERO)),     # TASK-042.16 : rembourse par un depot
            "category_id": str(c.category_id) if c.category_id else None, "description": c.description,
            "allocations": [{"bill_id": str(a.bill_id), "amount": float(a.amount)} for a in c.allocations]}


@router.get("/credits")
async def list_vendor_credits(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(VendorCredit).order_by(VendorCredit.credit_date.desc()))).scalars().all()
    return [_credit_out(c) for c in rows]


async def _save_credit(db: AsyncSession, p: VendorCreditIn, c: VendorCredit | None) -> VendorCredit:
    _check_tax(p.tax_mode, p.tax_code)
    if p.amount <= 0:
        raise HTTPException(status_code=400, detail="Montant requis")
    await _get(db, Vendor, p.vendor_id, "Fournisseur")
    t = compute_taxes([(Decimal(str(p.amount)), p.tax_code)], p.tax_mode)
    refunded = (c.refunded or ZERO) if c else ZERO      # TASK-042.16 : la part remboursee par un depot ne s'applique plus
    if t["total"] < refunded:
        raise HTTPException(status_code=400, detail=f"{refunded} $ de cet avoir ont déjà été remboursés par un dépôt")
    await _apply_allocations(db, p.allocations, t["total"] - refunded, VendorCreditAllocation, c.id if c else None, same_vendor=p.vendor_id)
    before = [a.bill_id for a in c.allocations] if c else []
    if c is None:
        c = VendorCredit(allocations=[])
        db.add(c)
    for k in ("vendor_id", "credit_number", "credit_date", "tax_mode", "tax_code", "category_id", "description"):
        setattr(c, k, getattr(p, k))
    c.amount = Decimal(str(p.amount))
    c.subtotal, c.tps_amount, c.tvq_amount, c.total = t["subtotal"], t["tps_amount"], t["tvq_amount"], t["total"]
    c.allocations.clear()
    for a in p.allocations:
        c.allocations.append(VendorCreditAllocation(bill_id=a.bill_id, amount=Decimal(str(a.amount))))
    await db.flush()
    for bid in set(before) | {a.bill_id for a in p.allocations}:
        await recalc_bill_status(db, bid)
    await db.commit()
    return c


@router.post("/credits", status_code=status.HTTP_201_CREATED)
async def create_vendor_credit(p: VendorCreditIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    c = await _save_credit(db, p, None)
    return _credit_out(await _reload(db, VendorCredit, c.id))


@router.put("/credits/{cid}")
async def update_vendor_credit(cid: uuid.UUID, p: VendorCreditIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _save_credit(db, p, await _get(db, VendorCredit, cid, "Avoir"))
    return _credit_out(await _reload(db, VendorCredit, cid))


@router.delete("/credits/{cid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_vendor_credit(cid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    c = await _get(db, VendorCredit, cid, "Avoir")
    from app.models.bank_account import BankTransaction
    if (await db.execute(select(func.count()).select_from(BankTransaction).where(BankTransaction.vendor_credit_id == cid))).scalar_one():
        raise HTTPException(status_code=400, detail="Cet avoir est remboursé par un dépôt : annulez d'abord l'association dans Banque")
    bills = [a.bill_id for a in c.allocations]
    await db.delete(c)
    await db.flush()
    for bid in bills:
        await recalc_bill_status(db, bid)
    await db.commit()


# ── Recus deposes, analyses par l'IA locale (TASK-044.1) ─────────────────────

import hashlib
import io
import json as _json
import re as _re
import zipfile
from pathlib import Path
from fastapi import UploadFile, File
from fastapi.responses import FileResponse

RECEIPTS_DIR = Path(__file__).resolve().parents[4] / "storage" / "receipts"
BILL_DOCS_DIR = Path(__file__).resolve().parents[4] / "storage" / "bill_documents"   # TASK-044.7
MAX_RECEIPT_BYTES = 25 * 1024 * 1024
SECONDS_PER_RECEIPT = 90     # lecture + IA, ordre de grandeur mesure sur ce serveur sans carte graphique
RECEIPT_QUEUE_ORDER = (ReceiptDocument.created_at, ReceiptDocument.id)
CLASS_DEFAULT_CATEGORY = {"assurance": "Assurance", "frais_fournisseur": "Frais de fournisseur"}


def _store_receipt(raw: bytes, name: str, from_zip: str | None, user_id) -> ReceiptDocument:
    doc = ReceiptDocument(id=uuid.uuid4(), filename=name[:255], from_zip=from_zip, size=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                          mime=None, stored_path="", uploaded_by=user_id)
    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)
    safe = _re.sub(r"[^A-Za-z0-9._-]+", "_", name)[-100:]
    path = RECEIPTS_DIR / f"{doc.id}_{safe}"
    path.write_bytes(raw)
    doc.stored_path = str(path)
    return doc


def _receipt_out(d: ReceiptDocument, pos: dict) -> dict:
    return {"id": str(d.id), "filename": d.filename, "from_zip": d.from_zip, "status": d.status, "size": d.size,
            "error": d.error, "created_at": d.created_at, "processed_at": d.processed_at,
            "expense_id": str(d.expense_id) if d.expense_id else None, "bill_id": str(d.bill_id) if d.bill_id else None,
            "from_mail": bool(d.mail_message_id),
            "extracted": _json.loads(d.extracted) if d.extracted else None, "checks": _json.loads(d.checks) if d.checks else [],
            "queue_position": pos.get(d.id), "eta_seconds": pos[d.id] * _eta["s"] if d.id in pos else None}


_eta = {"s": SECONDS_PER_RECEIPT}


async def _queue_positions(db: AsyncSession) -> dict:
    """Positions dans la file ; l'attente estimee vient de la duree REELLE des 10 dernieres lectures (mediane) --
    2026-11-12 : « environ 2 min » affiche alors qu'une lecture prenait 10 a 20 min."""
    from app.models.zeko import ZekoInvocation
    durs = sorted((await db.execute(select(ZekoInvocation.duration_ms).where(ZekoInvocation.purpose == "recu", ZekoInvocation.status == "ok")
                                    .order_by(ZekoInvocation.created_at.desc()).limit(10))).scalars().all())
    if durs:
        _eta["s"] = int(durs[len(durs) // 2] / 1000) + 30          # + lecture du texte
    ids = (await db.execute(select(ReceiptDocument.id).where(ReceiptDocument.status.in_(["pending", "reading", "analyzing"]))
                            .order_by(*RECEIPT_QUEUE_ORDER))).scalars().all()
    return {i: k + 1 for k, i in enumerate(ids)}


@router.post("/receipts", status_code=status.HTTP_201_CREATED)
async def upload_receipts(files: list[UploadFile] = File(...), db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Depot de recus : PDF, images, texte, ou ZIP (ouvert, un recu par fichier). Un fichier deja depose
    (meme contenu) est marque doublon. L'analyse se fait en arriere-plan, le plus vieux depot d'abord."""
    created, known = [], set((await db.execute(select(ReceiptDocument.sha256).where(ReceiptDocument.status != "failed"))).scalars().all())
    for f in files:
        raw = await f.read()
        if len(raw) > MAX_RECEIPT_BYTES:
            raise HTTPException(status_code=400, detail=f"{f.filename} : fichier trop volumineux (25 Mo maximum)")
        items = []
        if (f.filename or "").lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    for info in z.infolist():
                        if info.is_dir() or info.filename.startswith("__MACOSX") or Path(info.filename).name.startswith("."):
                            continue
                        if info.file_size > MAX_RECEIPT_BYTES:
                            continue
                        items.append((Path(info.filename).name, z.read(info), f.filename))
            except zipfile.BadZipFile:
                raise HTTPException(status_code=400, detail=f"{f.filename} : ZIP illisible")
        else:
            items.append((f.filename or "recu", raw, None))
        for name, data, zipname in items:
            doc = _store_receipt(data, name, zipname, user.id)
            if doc.sha256 in known:
                doc.status, doc.error = "duplicate", "Ce fichier a déjà été déposé"
            known.add(doc.sha256)
            db.add(doc)
            created.append(doc)
    await db.commit()
    pos = await _queue_positions(db)
    return [_receipt_out(d, pos) for d in created]


@router.get("/receipts")
async def list_receipts(limit: int = 200, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(ReceiptDocument).order_by(ReceiptDocument.created_at.desc()).limit(min(limit, 1000)))).scalars().all()
    pos = await _queue_positions(db)
    return [_receipt_out(d, pos) for d in rows]


@router.get("/receipts/{rid}/file")
async def receipt_file(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    d = await _get(db, ReceiptDocument, rid, "Reçu")
    if not Path(d.stored_path).exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    return FileResponse(d.stored_path, filename=d.filename)


# TASK-044.8 : documents d'une depense (glisses dans la depense) -- deja justifies, pas relus par l'IA
@router.get("/expenses/{eid}/documents")
async def list_expense_documents(eid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _get(db, Expense, eid, "Dépense")
    rows = (await db.execute(select(ReceiptDocument).where(ReceiptDocument.expense_id == eid).order_by(ReceiptDocument.created_at))).scalars().all()
    return [{"id": str(d.id), "filename": d.filename, "size": d.size, "created_at": d.created_at,
             "source": "zoho" if d.from_zip == "Zoho Books" else ("ia" if d.extracted else "manual")} for d in rows]


@router.post("/expenses/{eid}/documents", status_code=status.HTTP_201_CREATED)
async def upload_expense_documents(eid: uuid.UUID, files: list[UploadFile] = File(...), db: AsyncSession = Depends(get_db),
                                   user: User = Depends(get_current_user)):
    await _get(db, Expense, eid, "Dépense")
    for f in files:
        raw = await f.read()
        if len(raw) > MAX_RECEIPT_BYTES:
            raise HTTPException(status_code=400, detail=f"{f.filename} : fichier trop volumineux (25 Mo maximum)")
        d = _store_receipt(raw, f.filename or "document", None, user.id)
        d.expense_id, d.status, d.mime = eid, "created", f.content_type
        db.add(d)
    await db.commit()
    return await list_expense_documents(eid, db)


@router.delete("/expenses/{eid}/documents/{rid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_expense_document(eid: uuid.UUID, rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Retire un document de SA depense (choix de la personne, apres confirmation a l'ecran)."""
    d = await _get(db, ReceiptDocument, rid, "Document")
    if d.expense_id != eid:
        raise HTTPException(status_code=404, detail="Document introuvable")
    Path(d.stored_path).unlink(missing_ok=True)
    await db.delete(d)
    await db.commit()


# Pages d'un recu en images (TASK-044.11) : l'apercu de « À vérifier » zoome et se deplace pareil pour un PDF et une photo
RECEIPT_PAGES_DIR = RECEIPTS_DIR / "_pages"


def _pdf_pages(path: Path) -> int:
    import subprocess
    out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=30).stdout
    m = _re.search(r"Pages:\s+(\d+)", out)
    return min(int(m.group(1)), 20) if m else 1


@router.get("/receipts/{rid}/pages")
async def receipt_pages(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    d = await _get(db, ReceiptDocument, rid, "Reçu")
    p = Path(d.stored_path)
    return {"pages": _pdf_pages(p) if p.suffix.lower() == ".pdf" else 1}


@router.get("/receipts/{rid}/pages/{n}")
async def receipt_page(rid: uuid.UUID, n: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    import asyncio, subprocess
    d = await _get(db, ReceiptDocument, rid, "Reçu")
    p = Path(d.stored_path)
    if p.suffix.lower() != ".pdf":
        return FileResponse(p)
    if not 1 <= n <= _pdf_pages(p):
        raise HTTPException(status_code=404, detail="Page introuvable")
    RECEIPT_PAGES_DIR.mkdir(parents=True, exist_ok=True)
    out = RECEIPT_PAGES_DIR / f"{d.id}-{n}.png"
    if not out.exists():
        await asyncio.to_thread(subprocess.run, ["pdftoppm", "-r", "150", "-png", "-singlefile", "-f", str(n), "-l", str(n),
                                                  str(p), str(out.with_suffix(""))], capture_output=True, timeout=120)
    if not out.exists():
        raise HTTPException(status_code=500, detail="Page illisible")
    return FileResponse(out, media_type="image/png")


@router.post("/receipts/{rid}/retry")
async def retry_receipt(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    d = await _get(db, ReceiptDocument, rid, "Reçu")
    if d.expense_id:
        raise HTTPException(status_code=400, detail="Ce reçu a déjà sa dépense")
    d.status, d.error = "pending", None
    await db.commit()
    return {"ok": True}


@router.delete("/receipts/{rid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_receipt(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Retire un recu depose. Refuse s'il justifie une depense (piece justificative a garder)."""
    d = await _get(db, ReceiptDocument, rid, "Reçu")
    if d.expense_id or d.bill_id:
        raise HTTPException(status_code=400, detail="Ce reçu justifie une dépense ou une facture fournisseur : il est gardé")
    # TASK-044.12 (Philippe 2026-11-12 : « quand je clique retirer, est-ce que ça enlève le PDF aussi ? ») : tout part --
    # le fichier, les images de l'apercu et la copie gardee par Zeko quand il a ete depose sur Zeko (meme fichier)
    from app.models.zeko import ZekoDrop
    Path(d.stored_path).unlink(missing_ok=True)
    for f in RECEIPT_PAGES_DIR.glob(f"{d.id}-*.png"):
        f.unlink(missing_ok=True)
    others = (await db.execute(select(func.count()).select_from(ReceiptDocument).where(ReceiptDocument.sha256 == d.sha256,
                                                                                         ReceiptDocument.id != d.id))).scalar_one()
    if not others:
        for z in (await db.execute(select(ZekoDrop).where(ZekoDrop.sha256 == d.sha256, ZekoDrop.status.in_(["done", "archived"])))).scalars().all():
            if (z.analysis or {}).get("type") == "depense":
                Path(z.stored_path).unlink(missing_ok=True)
                await db.delete(z)
    await db.delete(d)
    await db.commit()


class ReceiptLineIn(BaseModel):
    description: str | None = None
    classe: str
    taxable: bool
    montant: float


class ReceiptCreateIn(BaseModel):
    """Lecture corrigee par Philippe (fenetre « A verifier »)."""
    fournisseur: str
    date: date
    numero: str | None = None
    prix_taxes_incluses: bool = False
    lignes: list[ReceiptLineIn]
    sous_total: float | None = None
    tps: float = 0
    tvq: float = 0
    total: float
    compte: str | None = None
    vendor_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None


async def create_expense_from_receipt(db: AsyncSession, doc: ReceiptDocument, r: dict, vendor_id=None, category_id=None) -> Expense:
    """Cree la depense (lignes, taxes REELLEMENT payees lues sur le recu, fichier joint). Ne fait pas le commit."""
    from app.core.bank_matching import name_similarity
    if not vendor_id:
        vendors = list((await db.execute(select(Vendor.id, Vendor.name))).all())
        name = r["fournisseur"] or "Fournisseur inconnu"
        best = max(((((name_similarity(name, n) + name_similarity(n, name)) / 2), vid) for vid, n in vendors), default=(0, None))
        if best[0] >= 0.6:
            vendor_id = best[1]
        else:                                 # TASK-044.6 : un nouveau fournisseur est une compagnie avec la pastille
            co = await vendors_core.new_supplier_company(db, name)
            vendor_id = (await vendors_core.ensure_vendor(db, co)).id
    cats = {c.name.lower(): c.id for c in (await db.execute(select(ExpenseCategory))).scalars().all()}
    vendor = await db.get(Vendor, vendor_id)
    category_id = category_id or cats.get((r.get("compte") or "").strip().lower()) or (vendor.default_category_id if vendor else None)
    tps, tvq, total = r["tps"] or Decimal("0.00"), r["tvq"] or Decimal("0.00"), r["total"]
    e = Expense(expense_date=r["date"], vendor_id=vendor_id, category_id=category_id,
                # Courte (Philippe, 2026-10-07) : « Facture ScopServ 2026-10-01 » -- le detail est dans les lignes
                description=f"Facture {vendor.name if vendor else (r['fournisseur'] or '')} {r['date']}".strip(),
                tax_mode="inclusive" if r["prix_taxes_incluses"] else "exclusive",
                tax_code="tps_tvq" if any(l["taxable"] for l in r["lignes"]) else "aucune",
                amount=total, subtotal=total - tps - tvq, tps_amount=tps, tvq_amount=tvq, total=total,
                reference=r["numero"], notes=f"Créée depuis le reçu « {doc.filename} »", source="receipt", lines=[])
    from app.core import card_account                    # TASK-044.10 : paye par la carte (sauf retrait de banque trouve)
    cards = [c for c in await card_account.card_accounts(db) if c.is_active]
    if len(cards) == 1:
        e.bank_account_id, e.paid_through = cards[0].id, cards[0].name
    from app.core.receipt_reader import aggregate_lines
    for n, l in enumerate(aggregate_lines(r["lignes"])):
        e.lines.append(ExpenseLine(line_class=l["classe"], description=l["description"] or None, amount=l["montant"],
                                   tax_code="tps_tvq" if l["taxable"] else "aucune",
                                   category_id=cats.get(CLASS_DEFAULT_CATEGORY.get(l["classe"], "").lower()) or category_id, sort_order=n))
    db.add(e)
    await db.flush()
    doc.expense_id, doc.status = e.id, "created"
    if e.bank_account_id:
        await card_account.allocate(db, e.bank_account_id)
    return e


async def link_expense_to_bank(db: AsyncSession, e: Expense) -> bool:
    """Lie la depense au retrait bancaire correspondant s'il est unique (meme montant, 10 jours au plus)."""
    from datetime import timedelta
    from app.models.bank_account import BankTransaction
    from app.api.v1.endpoints.bank import match_withdrawal, WithdrawalMatchIn
    cands = (await db.execute(select(BankTransaction).where(
        BankTransaction.status == "unclassified", BankTransaction.amount == -e.total,
        BankTransaction.posted_date >= e.expense_date - timedelta(days=10),
        BankTransaction.posted_date <= e.expense_date + timedelta(days=10)))).scalars().all()
    if len(cands) != 1:
        return False
    try:
        from app.core import card_account
        from app.models.bank_account import BankAccount
        card = e.bank_account_id                         # TASK-044.10 : un retrait de banque l'a payee, pas la carte
        acc = await db.get(BankAccount, cands[0].account_id)
        await card_account.release_charge(db, expense_id=e.id)
        e.bank_account_id, e.paid_through = cands[0].account_id, acc.name if acc else e.paid_through
        await db.flush()
        await match_withdrawal(cands[0].id, WithdrawalMatchIn(expense_id=e.id), db)
        if card and await card_account.is_card(db, card):
            await card_account.allocate(db, card)
            await db.commit()
        return True
    except HTTPException:
        await db.rollback()
        return False


# ── Factures fournisseurs lues dans les courriels (TASK-044.9) ───────────────

def _norm_ref(v) -> str:
    return _re.sub(r"[^0-9A-Z]", "", (v or "").upper())


async def vendor_uses_bills(db: AsyncSession, vendor_id) -> bool:
    """Fournisseur dont les achats sont entres en factures fournisseurs (ScopServ, Bell…) plutot qu'en depenses."""
    if not vendor_id:
        return False
    nb = (await db.execute(select(func.count()).select_from(Bill).where(Bill.vendor_id == vendor_id))).scalar_one()
    ne = (await db.execute(select(func.count()).select_from(Expense).where(Expense.vendor_id == vendor_id))).scalar_one()
    return nb > ne


async def find_existing(db: AsyncSession, r: dict, vendor_id) -> tuple:
    """Facture deja dans ERPCRM (venue de Zoho, entree a la main ou deja lue) : ("bill"|"expense", id, texte) ou (None, None, None).
    1) meme fournisseur et meme numero ; 2) meme fournisseur, meme date et meme total."""
    num = _norm_ref(r.get("numero"))
    if vendor_id:
        bills = (await db.execute(select(Bill).where(Bill.vendor_id == vendor_id))).scalars().all()
        exps = (await db.execute(select(Expense).where(Expense.vendor_id == vendor_id))).scalars().all()
        # Meme numero ET (meme total ou dates a 40 jours au plus) : chez Bell, le « numero » lu est le n° de compte,
        # le meme sur toutes ses factures -- le numero seul ne prouve pas que c'est la meme facture
        def near(d, t):
            return (r.get("total") is not None and t == r["total"]) or (r.get("date") and d and abs((d - r["date"]).days) <= 40)
        if num:
            for b in bills:
                if _norm_ref(b.bill_number) == num and near(b.bill_date, b.total):
                    return "bill", b.id, f"facture fournisseur n° {b.bill_number} du {b.bill_date}"
            for e in exps:
                if _norm_ref(e.reference) == num and near(e.expense_date, e.total):
                    return "expense", e.id, f"dépense n° {e.reference} du {e.expense_date}"
        if r.get("date") and r.get("total"):
            for b in bills:
                if b.bill_date == r["date"] and b.total == r["total"]:
                    return "bill", b.id, f"facture fournisseur du {b.bill_date} ({b.total} $)"
            for e in exps:
                if e.expense_date == r["date"] and e.total == r["total"]:
                    return "expense", e.id, f"dépense du {e.expense_date} ({e.total} $)"
    return None, None, None


async def create_bill_from_receipt(db: AsyncSession, doc: ReceiptDocument, r: dict, vendor_id, category_id=None) -> Bill:
    """Facture fournisseur a partir d'une lecture verifiee (taxes et total REELS de la facture) ; payee par la carte si
    le fournisseur est paye par la carte (TASK-044.10) ; le document est joint. Ne fait pas le commit."""
    from app.core import card_account
    from app.core.receipt_reader import aggregate_lines
    from app.models.mailbox import MailMessage
    vendor = await db.get(Vendor, vendor_id)
    cats = {c.name.lower(): c.id for c in (await db.execute(select(ExpenseCategory))).scalars().all()}
    # Compte de depense : celui de la derniere facture du fournisseur (ScopServ -> Frais de fournisseur), sinon lu
    last = (await db.execute(select(Bill).where(Bill.vendor_id == vendor_id).order_by(Bill.bill_date.desc()).limit(1))).scalar_one_or_none()
    last_cats = {l.category_id for l in (last.lines if last else []) if l.category_id}
    category_id = (category_id or (next(iter(last_cats)) if len(last_cats) == 1 else None)
                   or cats.get((r.get("compte") or "").strip().lower()) or vendor.default_category_id)
    groups = aggregate_lines(r["lignes"])
    descs = {}
    for l in r["lignes"]:
        if l["description"]:
            descs.setdefault((l["classe"], l["taxable"]), []).append(l["description"])
    lines = [BillLineIn(description="; ".join(descs.get((g["classe"], g["taxable"]), []))[:250] or f"Facture {r['numero'] or ''}".strip(),
                        category_id=cats.get(CLASS_DEFAULT_CATEGORY.get(g["classe"], "").lower()) or category_id,
                        qty=1, rate=float(g["montant"]), tax_code="tps_tvq" if g["taxable"] else "aucune") for g in groups]
    m = await db.get(MailMessage, doc.mail_message_id) if doc.mail_message_id else None
    note = (f"Créée par Zéko depuis le courriel « {m.subject or ''} » de {m.from_email} ({m.sent_at.date() if m.sent_at else ''})"
            if m else f"Créée depuis le reçu « {doc.filename} »")
    b = Bill(status="ouverte", source="courriel" if m else "receipt", lines=[])
    _apply_bill(b, BillIn(vendor_id=vendor_id, bill_number=r["numero"], bill_date=r["date"],
                          tax_mode="inclusive" if r["prix_taxes_incluses"] else "exclusive", notes=note, lines=lines))
    # Les taxes et le total sont ceux de la facture (pas recalcules) ; un ecart de quelques cents va dans l'ajustement
    tps, tvq, total = r["tps"] or ZERO, r["tvq"] or ZERO, r["total"]
    if abs(b.tps_amount - tps) > Decimal("0.05") or abs(b.tvq_amount - tvq) > Decimal("0.05"):
        raise ValueError(f"Taxes calculées ({b.tps_amount} / {b.tvq_amount}) différentes de la facture ({tps} / {tvq})")
    b.tps_amount, b.tvq_amount = tps, tvq
    base = (total - tps - tvq) if r["prix_taxes_incluses"] else b.subtotal
    b.adjustment = total - (base + tps + tvq) if not r["prix_taxes_incluses"] else ZERO
    if r["prix_taxes_incluses"]:
        b.subtotal = base
    b.total = total
    db.add(b)
    await db.flush()
    raw = Path(doc.stored_path).read_bytes()
    db.add(store_bill_document(b.id, raw, doc.filename, doc.mime, "courriel" if m else "manual", None))
    await recalc_bill_status(db, b.id)
    if await card_account.pay_bill_by_card(db, b):
        await recalc_bill_status(db, b.id)
    doc.bill_id, doc.status = b.id, "created"
    return b


async def attach_to_existing(db: AsyncSession, doc: ReceiptDocument, kind: str, oid) -> None:
    """Facture deja dans ERPCRM : rien n'est cree, le document y est joint (s'il n'y est pas deja)."""
    if kind == "bill":
        if not (await db.execute(select(BillDocument.id).where(BillDocument.bill_id == oid, BillDocument.sha256 == doc.sha256))).first():
            db.add(store_bill_document(oid, Path(doc.stored_path).read_bytes(), doc.filename, doc.mime, "courriel", None))
        doc.bill_id = oid
    else:
        already = (await db.execute(select(ReceiptDocument.id).where(ReceiptDocument.expense_id == oid, ReceiptDocument.sha256 == doc.sha256,
                                                                     ReceiptDocument.id != doc.id))).first()
        if not already:
            doc.expense_id = oid
    doc.status = "attached"


@router.post("/receipts/{rid}/create")
async def create_from_receipt(rid: uuid.UUID, p: ReceiptCreateIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """« Créer la dépense » depuis la fenetre A verifier (lecture corrigee a la main)."""
    from app.core.receipt_reader import normalize, check, to_json
    d = await _get(db, ReceiptDocument, rid, "Reçu")
    if d.expense_id:
        raise HTTPException(status_code=400, detail="Ce reçu a déjà sa dépense")
    if not p.lignes:
        raise HTTPException(status_code=400, detail="Au moins une ligne")
    r = normalize({**p.model_dump(), "date": p.date.isoformat(), "lignes": [l.model_dump() for l in p.lignes]})
    for l, src in zip(r["lignes"], p.lignes):
        l["taxable"] = src.taxable          # choix explicite de Philippe
    d.extracted, d.checks = to_json(r), _json.dumps(check(r), ensure_ascii=False)
    if d.bill_id:
        raise HTTPException(status_code=400, detail="Ce document a déjà sa facture fournisseur")
    # TASK-044.9 : facture lue dans un courriel, d'un fournisseur entre en factures fournisseurs -> facture fournisseur
    if d.mail_message_id and p.vendor_id and await vendor_uses_bills(db, p.vendor_id):
        try:
            b = await create_bill_from_receipt(db, d, r, p.vendor_id, p.category_id)
        except ValueError as ex:
            await db.rollback()
            raise HTTPException(status_code=400, detail=str(ex))
        await db.commit()
        return {"expense_id": None, "bill_id": str(b.id), "bank_linked": False}
    e = await create_expense_from_receipt(db, d, r, p.vendor_id, p.category_id)
    await db.commit()
    linked = await link_expense_to_bank(db, e)
    return {"expense_id": str(e.id), "bank_linked": linked}
