import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from dateutil.relativedelta import relativedelta
from fastapi import APIRouter, Depends, HTTPException, status, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from sqlalchemy.orm import selectinload
from pydantic import BaseModel
from app.core import clock
from app.core import barter as bt
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.models.invoice import Invoice, InvoiceLine
from app.models.company import Company
from app.models.company_site import CompanySite
from app.models.catalogue import CatalogueItem
from app.models.user import User
from app.core.tracking import get_open_stats
from app.core.email import send_invoice_email

from app.api.v1.endpoints.settings import payment_terms_days
router = APIRouter()


# ── Schemas ──────────────────────────────────────────────────────────────────

class LineOut(BaseModel):
    id: uuid.UUID
    catalogue_item_id: uuid.UUID | None
    description: str
    qty: float
    unit_price: float
    line_total: float
    sort_order: int
    is_taxable: bool = True
    model_config = {"from_attributes": True}


class InvoiceOut(BaseModel):
    id: uuid.UUID
    number: str
    company_id: uuid.UUID
    company_name: str
    status: str
    issue_date: date
    due_date: date
    notes: str | None
    apply_tps: bool
    apply_tvq: bool
    tps_rate: float
    tvq_rate: float
    subtotal: float
    tps_amount: float
    tvq_amount: float
    total: float
    is_recurring: bool
    recurrence_frequency: str | None
    recurrence_next_date: date | None
    credit_of_id: uuid.UUID | None
    site_id: uuid.UUID | None
    site_label_snapshot: str | None
    site_address_snapshot: str | None
    lines: list[LineOut]
    transmission_status: str | None = None
    transmitted_at: datetime | None = None    # TASK-005.32 : quand et a qui elle a ete transmise
    transmitted_to: str | None = None
    credited: float = 0                       # TASK-005.32 : montant regle par des avoirs (« Créditée »)
    last_opened_at: datetime | None = None
    open_count: int = 0
    barter_settlement: bool = False          # TASK-005.14 : « a regler en troc », jamais de frais de retard
    troc: bool = False                       # TASK-005.41 : en troc (cette case OU la pastille « troc » de la compagnie)
    late_fee_for_id: uuid.UUID | None = None  # facture de frais de retard : la facture en retard qu'elle vise
    offered_at: datetime | None = None        # TASK-005.22 : brouillon offert au client (statut annulee)
    has_original_pdf: bool = False            # TASK-005.23 : PDF d'origine de l'ancien logiciel
    bell_ignored_at: datetime | None = None   # TASK-047.6 : en retard, mais ignorée dans la cloche


class InvoiceListItem(BaseModel):
    id: uuid.UUID
    number: str
    company_id: uuid.UUID
    company_name: str
    status: str
    issue_date: date
    due_date: date
    total: float
    is_recurring: bool
    credit_of_id: uuid.UUID | None
    site_label_snapshot: str | None = None
    transmission_status: str | None = None
    credited: float = 0                     # TASK-005.32 : montant regle par des avoirs (« Créditée »)
    credits: list[dict] = []                # avoirs appliques : [{id, number}]
    last_opened_at: datetime | None = None
    open_count: int = 0
    barter_settlement: bool = False
    troc: bool = False                  # TASK-005.41
    late_fee_for_id: uuid.UUID | None = None
    offered_at: datetime | None = None   # TASK-005.22 : « Offerte »
    bell_ignored_at: datetime | None = None   # TASK-047.6
    paid: float = 0                      # regle (paiements confirmes + avoirs) : actions de masse (TASK-046)


class InvoiceCreate(BaseModel):
    company_id: uuid.UUID
    site_id: uuid.UUID | None = None
    issue_date: date | None = None
    due_date: date | None = None
    notes: str | None = None
    apply_tps: bool | None = None      # None = selon la fiche du client (taxes reglees dans le client)
    apply_tvq: bool | None = None
    is_recurring: bool = False
    recurrence_frequency: str | None = None


class InvoiceUpdate(BaseModel):
    status: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    notes: str | None = None
    apply_tps: bool | None = None
    apply_tvq: bool | None = None
    is_recurring: bool | None = None
    recurrence_frequency: str | None = None
    recurrence_next_date: date | None = None
    site_id: uuid.UUID | None = None
    clear_site: bool = False  # distingue "site_id absent du payload" de "retirer la succursale"
    transmission_status: str | None = None  # non_transmise | courriel | autre | zoho | autre_crm (TASK-005.8, 005.32)
    barter_settlement: bool | None = None   # « a regler en troc » (TASK-005.14)


class LineCreate(BaseModel):
    catalogue_item_id: uuid.UUID | None = None
    description: str
    qty: float = 1.0
    unit_price: float = 0.0
    sort_order: int = 0
    is_taxable: bool = True


class LineUpdate(BaseModel):
    description: str | None = None
    qty: float | None = None
    unit_price: float | None = None
    sort_order: int | None = None
    is_taxable: bool | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _next_number(db: AsyncSession) -> str:
    """Factures et avoirs : compteur qui ne recule jamais (app/core/numbering.py)."""
    from app.core.numbering import next_document_number
    return await next_document_number(db, "invoice")


async def _next_credit_number(db: AsyncSession) -> str:
    """Avoirs : leur propre suite CN- (meme compteur qui ne recule jamais)."""
    from app.core.numbering import next_document_number
    return await next_document_number(db, "credit")


def _money(v) -> Decimal:
    """Arrondi au cent, demie vers le haut (regle usuelle des taxes ; round() de Python
    arrondit une demie au pair et donnait 1 cent de moins sur certaines factures)."""
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _recalc(inv: Invoice) -> None:
    # Une ligne tout juste creee porte encore un float (payload) : tout ramener en Decimal
    inv.subtotal = sum((Decimal(str(l.line_total)) for l in inv.lines), Decimal("0.00"))
    # Taxes seulement sur les lignes taxables (TASK-005.9)
    taxable = sum((Decimal(str(l.line_total)) for l in inv.lines if l.is_taxable is not False), Decimal("0.00"))
    inv.tps_amount = _money(taxable * inv.tps_rate / 100) if inv.apply_tps else Decimal("0.00")
    inv.tvq_amount = _money(taxable * inv.tvq_rate / 100) if inv.apply_tvq else Decimal("0.00")
    inv.total = _money(inv.subtotal + inv.tps_amount + inv.tvq_amount)


async def _tax_lock_date(db: AsyncSession) -> date | None:
    """Fin de la derniere periode de taxes declaree (parametre tax_lock_date, vide = aucune)."""
    from app.api.v1.endpoints.settings import get_setting
    v = (await get_setting(db, "tax_lock_date") or "").strip()
    return date.fromisoformat(v) if v else None


async def _check_can_revert_to_draft(inv: Invoice, db: AsyncSession) -> None:
    """Une facture ne revient en brouillon que si rien ne l'a encore « fixee » : aucun paiement
    confirme et pas datee dans une periode de taxes deja declaree (sinon : avoir)."""
    from app.models.client_payment import ClientPayment, PaymentAllocation, CreditAllocation
    if (await db.execute(select(func.count()).select_from(CreditAllocation).where(
            (CreditAllocation.invoice_id == inv.id) | (CreditAllocation.credit_invoice_id == inv.id)))).scalar():
        raise HTTPException(status_code=400, detail="Un avoir est appliqué sur ce document : retirez l'application avant de le remettre en brouillon")
    paid = (await db.execute(
        select(func.count()).select_from(PaymentAllocation)
        .join(ClientPayment, ClientPayment.id == PaymentAllocation.payment_id)
        .where(PaymentAllocation.invoice_id == inv.id, ClientPayment.status == "confirmed")
    )).scalar() or 0
    if paid:
        raise HTTPException(status_code=400, detail="Cette facture a déjà un paiement confirmé : elle ne peut pas revenir en brouillon")
    lock = await _tax_lock_date(db)
    if lock and inv.issue_date <= lock:
        raise HTTPException(status_code=400, detail=f"Facture datée dans une période de taxes déjà déclarée (jusqu'au {lock}) : elle ne peut plus revenir en brouillon, seulement être créditée")


async def _check_can_delete_issued(inv: Invoice, db: AsyncSession) -> None:
    from app.models.client_payment import ClientPayment, PaymentAllocation, CreditAllocation
    from app.models.barter import BarterApplication
    lock = await _tax_lock_date(db)
    if lock and inv.issue_date <= lock:
        raise HTTPException(status_code=400, detail=f"{inv.number} est datée dans une période de taxes déjà déclarée (jusqu'au {lock}) : elle ne se supprime pas, elle se crédite par un avoir")
    if (await db.execute(select(func.count()).select_from(PaymentAllocation).join(ClientPayment, ClientPayment.id == PaymentAllocation.payment_id)
                         .where(PaymentAllocation.invoice_id == inv.id))).scalar():
        raise HTTPException(status_code=400, detail=f"{inv.number} a un paiement : retirez d'abord le paiement")
    if (await db.execute(select(func.count()).select_from(CreditAllocation).where(CreditAllocation.invoice_id == inv.id))).scalar():
        raise HTTPException(status_code=400, detail=f"{inv.number} a un avoir appliqué : retirez d'abord l'avoir")
    if (await db.execute(select(func.count()).select_from(BarterApplication).where(BarterApplication.invoice_id == inv.id))).scalar():
        raise HTTPException(status_code=400, detail=f"{inv.number} est réglée en partie par un échange : retirez-la d'abord de l'échange")


async def _check_can_delete_issued_credit(inv: Invoice, db: AsyncSession) -> None:
    from app.models.client_payment import CreditAllocation
    from app.models.bank_account import ClientRefund
    lock = await _tax_lock_date(db)
    if lock and inv.issue_date <= lock:
        raise HTTPException(status_code=400, detail=f"{inv.number} est daté dans une période de taxes déjà déclarée (jusqu'au {lock}) : il ne se supprime pas")
    if (await db.execute(select(func.count()).select_from(CreditAllocation).where(CreditAllocation.credit_invoice_id == inv.id))).scalar():
        raise HTTPException(status_code=400, detail=f"{inv.number} est appliqué à une facture : retirez d'abord son application")
    if (await db.execute(select(func.count()).select_from(ClientRefund).where(ClientRefund.credit_invoice_id == inv.id))).scalar():
        raise HTTPException(status_code=400, detail=f"{inv.number} a été remboursé au client : retirez d'abord le remboursement")


async def _build_out(inv: Invoice, db: AsyncSession) -> InvoiceOut:
    from app.api.v1.endpoints.payments import credited_amounts
    stats = await get_open_stats(db, "invoice", [inv.id])
    last_opened_at, open_count = stats.get(inv.id, (None, 0))
    return InvoiceOut(
        id=inv.id,
        number=inv.number,
        company_id=inv.company_id,
        company_name=inv.company.name,
        status=inv.status,
        issue_date=inv.issue_date,
        due_date=inv.due_date,
        notes=inv.notes,
        apply_tps=inv.apply_tps,
        apply_tvq=inv.apply_tvq,
        tps_rate=inv.tps_rate,
        tvq_rate=inv.tvq_rate,
        subtotal=inv.subtotal,
        tps_amount=inv.tps_amount,
        tvq_amount=inv.tvq_amount,
        total=inv.total,
        is_recurring=inv.is_recurring,
        recurrence_frequency=inv.recurrence_frequency,
        recurrence_next_date=inv.recurrence_next_date,
        credit_of_id=inv.credit_of_id,
        barter_settlement=inv.barter_settlement,
        troc=bt.is_troc(inv, await bt.troc_company_ids(db)),
        late_fee_for_id=inv.late_fee_for_id,
        bell_ignored_at=inv.bell_ignored_at,
        site_id=inv.site_id,
        site_label_snapshot=inv.site_label_snapshot,
        site_address_snapshot=inv.site_address_snapshot,
        transmission_status=inv.transmission_status, transmitted_at=inv.transmitted_at, transmitted_to=inv.transmitted_to,
        credited=float((await credited_amounts(db, [inv.id])).get(inv.id) or 0),
        lines=[LineOut.model_validate(l) for l in inv.lines],
        last_opened_at=last_opened_at, open_count=open_count,
        offered_at=inv.offered_at, has_original_pdf=bool(inv.original_pdf) and inv.status == "payee",   # meme regle que original_bytes
    )


def _site_address_text(site: CompanySite) -> str:
    line1 = f"{site.civic_number} {site.street_name}" + (f", {site.unit}" if site.unit else "")
    return f"{line1}, {site.city} {site.province} {site.postal_code}"


async def _get_inv(invoice_id: uuid.UUID, db: AsyncSession) -> Invoice:
    # populate_existing : relit les lignes a jour (2026-10-08 : sans ca, une ligne ajoutee ou supprimee dans la meme
    # requete n'etait pas vue par _recalc -- totaux restes a 0 sur INV-112253 apres l'ajout de sa ligne)
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.company))
        .where(Invoice.id == invoice_id)
        .execution_options(populate_existing=True)
    )
    inv = result.scalar_one_or_none()
    if not inv:
        raise HTTPException(status_code=404, detail="Facture introuvable")
    return inv


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("", response_model=list[InvoiceListItem])
async def list_invoices(
    company_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    credits_only: bool = False,             # Ventes -> Avoirs : seulement les avoirs (avant : toutes les factures)
    invoices_only: bool = False,            # Ventes -> Factures : sans les avoirs (Philippe 2026-11-05 : ils ont leur onglet)
    limit: int | None = None, offset: int | None = None,     # TASK-057 : 40 lignes, puis le reste
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    from app.core.paging import page
    q = select(Invoice).options(selectinload(Invoice.company)).order_by(Invoice.created_at.desc(), Invoice.id.desc())
    if credits_only:
        q = q.where(Invoice.credit_of_id.is_not(None))
    elif invoices_only:
        q = q.where(Invoice.credit_of_id.is_(None))
    if company_id:
        q = q.where(Invoice.company_id == company_id)
    if status:
        q = q.where(Invoice.status == status)
    result = await db.execute(page(q, limit, offset))
    invs = result.scalars().all()
    open_stats = await get_open_stats(db, "invoice", [i.id for i in invs])
    from app.api.v1.endpoints.payments import settled_amounts
    settled = await settled_amounts(db, [i.id for i in invs])
    from app.api.v1.endpoints.payments import credited_amounts, credit_numbers
    credited = await credited_amounts(db, [i.id for i in invs])
    credits = await credit_numbers(db, [i.id for i in invs])
    troc_cos = await bt.troc_company_ids(db)
    return [InvoiceListItem(
        paid=float(settled.get(i.id) or 0),
        id=i.id, number=i.number, company_id=i.company_id,
        company_name=i.company.name, status=i.status,
        issue_date=i.issue_date, due_date=i.due_date,
        total=i.total, is_recurring=i.is_recurring,
        credit_of_id=i.credit_of_id,
        barter_settlement=i.barter_settlement,
        troc=bt.is_troc(i, troc_cos),
        late_fee_for_id=i.late_fee_for_id,
        offered_at=i.offered_at,
        bell_ignored_at=i.bell_ignored_at,
        site_label_snapshot=i.site_label_snapshot,
        transmission_status=i.transmission_status, credited=float(credited.get(i.id) or 0), credits=credits.get(i.id, []),
        last_opened_at=open_stats.get(i.id, (None, 0))[0],
        open_count=open_stats.get(i.id, (None, 0))[1],
    ) for i in invs]


@router.post("", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
async def create_invoice(payload: InvoiceCreate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    comp = await db.get(Company, payload.company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if comp.is_owner:                                   # TASK-002.5 : jamais facturee (son historique reste)
        from app.core.owner import NOT_BILLED
        raise HTTPException(status_code=400, detail=NOT_BILLED)

    site_label_snapshot = None
    site_address_snapshot = None
    if payload.site_id:
        site = await db.get(CompanySite, payload.site_id)
        if not site or site.company_id != payload.company_id:
            raise HTTPException(status_code=400, detail="Succursale invalide pour cette compagnie")
        site_label_snapshot = site.label
        site_address_snapshot = _site_address_text(site)

    today = clock.today()
    inv = Invoice(
        transmission_status="non_transmise",
        number=await _next_number(db),
        company_id=payload.company_id,
        site_id=payload.site_id,
        site_label_snapshot=site_label_snapshot,
        site_address_snapshot=site_address_snapshot,
        issue_date=payload.issue_date or today,
        due_date=payload.due_date or (today + timedelta(days=await payment_terms_days(db))),
        notes=payload.notes,
        apply_tps=payload.apply_tps if payload.apply_tps is not None else comp.is_taxable,
        apply_tvq=payload.apply_tvq if payload.apply_tvq is not None else comp.tvq_applicable,
        tps_rate=Decimal(str(comp.tps_rate if comp.tps_rate is not None else 5.0)),
        tvq_rate=Decimal(str(comp.tvq_rate if comp.tvq_rate is not None else 9.975)),
        is_recurring=payload.is_recurring,
        recurrence_frequency=payload.recurrence_frequency,
    )
    db.add(inv)
    await db.flush()
    from app.core.client_status import ensure_client_status
    await ensure_client_status(db, inv.company_id)      # TASK-002.21 : une facture = la pastille « client »
    await db.refresh(inv)
    # reload with relations
    inv = await _get_inv(inv.id, db)
    _recalc(inv)
    await db.commit()
    await db.refresh(inv)
    inv = await _get_inv(inv.id, db)
    return await _build_out(inv, db)


@router.get("/dashboard")
async def invoices_dashboard(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-059 (Philippe 2026-11-14) : tableau de bord des factures -- ce que les clients doivent (en retard par age, a
    venir), paye ce mois-ci, qui doit le plus, ce mois-ci. Factures emises seulement (pas les brouillons, annulees, avoirs).
    Le troc (Physotech, dette identifiee) est compte a part."""
    from app.api.v1.endpoints.payments import settled_amounts
    from app.models.client_payment import ClientPayment
    today = clock.today()
    invs = (await db.execute(select(Invoice, Company.name).join(Company, Company.id == Invoice.company_id).where(
        Invoice.credit_of_id.is_(None), Invoice.status.in_(["envoyee", "en_retard", "partiellement_payee"])))).all()
    paid = await settled_amounts(db, [i.id for i, _n in invs])
    troc_cos = await bt.troc_company_ids(db)
    D0 = Decimal("0")
    out = {"owed": D0, "owed_n": 0, "troc": D0, "troc_n": 0, "overdue": D0, "overdue_n": 0, "upcoming": D0, "upcoming_n": 0, "due_7": D0, "due_7_n": 0,
           "aging": {"1_30": [D0, 0], "31_60": [D0, 0], "61_90": [D0, 0], "90p": [D0, 0]}}
    by_co: dict = {}
    for inv, name in invs:
        bal = Decimal(inv.total) - (paid.get(inv.id) or D0)
        if bal <= Decimal("0.004"):
            continue
        out["owed"] += bal; out["owed_n"] += 1
        troc = bt.is_troc(inv, troc_cos)
        if troc:
            out["troc"] += bal; out["troc_n"] += 1
        co = by_co.setdefault(inv.company_id, {"company_id": str(inv.company_id), "name": name, "owed": D0, "overdue": D0, "troc": D0, "n": 0})
        co["owed"] += bal; co["n"] += 1
        if troc:
            co["troc"] += bal
            continue      # TASK-059.1 (Philippe 2026-11-16) : une dette en troc n'est ni en retard ni a venir, elle est comptee a part
        if inv.due_date and inv.due_date < today:
            out["overdue"] += bal; out["overdue_n"] += 1; co["overdue"] += bal
            days = (today - inv.due_date).days
            k = "1_30" if days <= 30 else "31_60" if days <= 60 else "61_90" if days <= 90 else "90p"
            out["aging"][k][0] += bal; out["aging"][k][1] += 1
        else:
            out["upcoming"] += bal; out["upcoming_n"] += 1
            if inv.due_date and (inv.due_date - today).days <= 7:
                out["due_7"] += bal; out["due_7_n"] += 1
    m0 = today.replace(day=1)
    p0 = (m0 - timedelta(days=1)).replace(day=1)
    def pay_sum(a, b):
        return select(func.coalesce(func.sum(ClientPayment.amount), 0)).where(
            ClientPayment.status == "confirmed", ClientPayment.method_code != "troc", ClientPayment.received_at >= a, ClientPayment.received_at < b)
    paid_month = Decimal((await db.execute(pay_sum(m0, today + timedelta(days=1)))).scalar())
    paid_prev = Decimal((await db.execute(pay_sum(p0, m0))).scalar())
    issued_month = Decimal((await db.execute(select(func.coalesce(func.sum(Invoice.total), 0)).where(
        Invoice.credit_of_id.is_(None), Invoice.status.not_in(["brouillon", "annulee"]), Invoice.issue_date >= m0, Invoice.issue_date <= today))).scalar())
    drafts = (await db.execute(select(func.count()).select_from(Invoice).where(Invoice.status == "brouillon", Invoice.credit_of_id.is_(None)))).scalar()
    not_sent = (await db.execute(select(func.count()).select_from(Invoice).where(
        Invoice.transmission_status == "non_transmise", Invoice.status.not_in(["brouillon", "annulee"]), Invoice.credit_of_id.is_(None)))).scalar()
    f = lambda v: float(round(v, 2))
    # TASK-005.41 : la 5e case du Résumé est « Troc » (Philippe : « je m'en fous qui doit le plus ») : qui doit en troc
    troc_top = sorted((c for c in by_co.values() if c["troc"] > 0), key=lambda c: -c["troc"])
    return {"today": today, "owed": f(out["owed"]), "owed_n": out["owed_n"], "troc": f(out["troc"]), "troc_n": out["troc_n"],
            "overdue": f(out["overdue"]), "overdue_n": out["overdue_n"], "upcoming": f(out["upcoming"]), "upcoming_n": out["upcoming_n"],
            "due_7": f(out["due_7"]), "due_7_n": out["due_7_n"],
            "aging": {k: {"amount": f(v[0]), "n": v[1]} for k, v in out["aging"].items()},
            "paid_month": f(paid_month), "paid_prev": f(paid_prev), "issued_month": f(issued_month), "drafts": drafts, "not_sent": not_sent,
            "clients_owing": len(by_co),
            "troc_top": [{"company_id": c["company_id"], "name": c["name"], "troc": f(c["troc"])} for c in troc_top]}


@router.get("/credits-dashboard")
async def credits_dashboard(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-059 : tableau de bord des factures d'avoir -- ce mois-ci / mois passe / cette annee (montants positifs),
    pas encore appliques, brouillons, clients qui en ont recu le plus cette annee."""
    today = clock.today()
    m0 = today.replace(day=1); p0 = (m0 - timedelta(days=1)).replace(day=1); y0 = today.replace(month=1, day=1)
    issued = (Invoice.credit_of_id.is_not(None), Invoice.status.not_in(["brouillon", "annulee"]))
    async def agg(*where):
        n, t = (await db.execute(select(func.count(), func.coalesce(func.sum(-Invoice.total), 0)).where(*where))).one()
        return {"n": n, "amount": float(t)}
    top = (await db.execute(select(Company.id, Company.name, func.count(), func.sum(-Invoice.total)).join(Company, Company.id == Invoice.company_id)
           .where(*issued, Invoice.issue_date >= y0, Invoice.issue_date <= today).group_by(Company.id, Company.name)
           .order_by(func.sum(-Invoice.total).desc()).limit(3))).all()
    return {
        "month": await agg(*issued, Invoice.issue_date >= m0, Invoice.issue_date <= today),
        "prev": await agg(*issued, Invoice.issue_date >= p0, Invoice.issue_date < m0),
        "year": await agg(*issued, Invoice.issue_date >= y0, Invoice.issue_date <= today),
        "open": await agg(*issued, Invoice.status != "payee"),
        "drafts": await agg(Invoice.credit_of_id.is_not(None), Invoice.status == "brouillon"),
        "top": [{"company_id": str(i), "name": n, "n": c, "amount": float(a)} for i, n, c, a in top],
    }


@router.get("/{invoice_id}", response_model=InvoiceOut)
async def get_invoice(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _build_out(await _get_inv(invoice_id, db), db)


class SendInvoicePayload(BaseModel):
    to_email: str | None = None
    to_emails: list[str] = []        # TASK-005.35 : plusieurs destinataires (« 2 personnes et plus »)


async def email_invoice(db: AsyncSession, inv: Invoice, to_email: str) -> None:
    """Envoie la facture par courriel et la marque transmise (brouillon -> envoyée). Partagé par le bouton « Envoyer » et
    la fermeture d'un ticket avec « ✓ Fermer » (TASK-006.48). Ne fait pas le commit. Courriel pas parti -> RuntimeError.
    TASK-005.36 (2026-12-04) : la facture elle-meme (PDF, deja « envoyée » et non « brouillon ») est jointe au courriel."""
    was_draft = inv.status == "brouillon"
    if was_draft:
        inv.status = "envoyee"                 # le PDF joint montre l'etat que recoit le client
    try:
        try:
            _inv, pdf_bytes = await _invoice_pdf_bytes(inv.id, db)
            pdf = (pdf_bytes, f"facture-{inv.number}.pdf")
        except Exception:                      # PDF impossible : le courriel part quand meme, sans piece jointe
            pdf = None
        ok = await send_invoice_email(
            to_email=to_email,
            invoice_id=str(inv.id),
            invoice_number=inv.number,
            company_name=inv.company.name,
            due_date=inv.due_date.strftime('%Y-%m-%d'),
            lines=[{"description": l.description, "qty": l.qty, "unit_price": l.unit_price, "line_total": l.line_total}
                   for l in sorted(inv.lines, key=lambda l: l.sort_order or 0)],
            total=inv.total,
            pdf=pdf,
        )
    except Exception:
        if was_draft:
            inv.status = "brouillon"
        raise
    if ok is False:
        if was_draft:
            inv.status = "brouillon"
        raise RuntimeError("Le courriel de la facture n'a pas pu partir")
    inv.transmission_status = "courriel"
    inv.transmitted_at, inv.transmitted_to = datetime.now(timezone.utc), to_email[:500]   # TASK-005.32
    if was_draft:
        await db.flush()
        from app.core.client_credit import on_issued
        await on_issued(db, inv)     # TASK-005.13 / 042.2 : l'echange (troc), puis le credit du client, paient la facture emise


@router.post("/{invoice_id}/send", response_model=InvoiceOut)
async def send_invoice(invoice_id: uuid.UUID, payload: SendInvoicePayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Envoie la facture par courriel (pixel de suivi integre -- TASK envoi facture)."""
    inv = await _get_inv(invoice_id, db)
    to = []
    for e in [payload.to_email or "", *payload.to_emails]:
        for x in e.replace(";", ",").split(","):
            x = x.strip()
            if x and x.lower() not in [t.lower() for t in to]:
                if "@" not in x or " " in x:
                    raise HTTPException(status_code=400, detail=f"Adresse invalide : {x}")
                to.append(x)
    if not to:
        raise HTTPException(status_code=400, detail="Aucune adresse")
    try:
        await email_invoice(db, inv, ", ".join(to))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    await db.commit()
    inv = await _get_inv(invoice_id, db)
    return await _build_out(inv, db)


@router.put("/{invoice_id}", response_model=InvoiceOut)
async def update_invoice(invoice_id: uuid.UUID, payload: InvoiceUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    inv = await _get_inv(invoice_id, db)
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("transmission_status") not in (None, "non_transmise", "courriel", "autre", "zoho", "autre_crm", "donnee"):
        raise HTTPException(status_code=400, detail="État de transmission invalide")
    if updates.get("transmission_status") == "non_transmise":     # remise a « non transmise » : plus de date ni destinataire
        inv.transmitted_at = inv.transmitted_to = inv.transmitted_mail_id = None
    if updates.get("barter_settlement"):
        from app.api.v1.endpoints.settings import require_barter
        await require_barter(db)
    if updates.get("status") in ("payee", "partiellement_payee") and updates.get("status") != inv.status:
        # 2026-10-15 (Philippe : « je n'accepte pas d'argent… impossible de le payer autrement qu'en le payant ») :
        # « payée » se calcule seulement par les paiements reçus et les avoirs -- jamais a la main
        raise HTTPException(status_code=400, detail="Une facture devient payée seulement par un paiement reçu ou un avoir")
    if updates.get("status") == "brouillon" and inv.status != "brouillon":
        await _check_can_revert_to_draft(inv, db)
    if updates.get("status") == "annulee" and inv.status != "annulee":
        from app.models.client_payment import CreditAllocation
        if (await db.execute(select(func.count()).select_from(CreditAllocation).where(
                (CreditAllocation.invoice_id == inv.id) | (CreditAllocation.credit_invoice_id == inv.id)))).scalar():
            raise HTTPException(status_code=400, detail="Un avoir est appliqué sur ce document : retirez l'application avant de l'annuler")
    clear_site = updates.pop("clear_site", False)
    site_id = updates.pop("site_id", None)
    if clear_site:
        inv.site_id = None
        inv.site_label_snapshot = None
        inv.site_address_snapshot = None
    elif site_id:
        site = await db.get(CompanySite, site_id)
        if not site or site.company_id != inv.company_id:
            raise HTTPException(status_code=400, detail="Succursale invalide pour cette compagnie")
        inv.site_id = site.id
        inv.site_label_snapshot = site.label
        inv.site_address_snapshot = _site_address_text(site)
    was_draft = inv.status == "brouillon"
    for field, value in updates.items():
        setattr(inv, field, value)
    if inv.status != "annulee":
        inv.offered_at = None            # une facture offerte qui change de statut n'est plus offerte
    _recalc(inv)
    if was_draft and inv.status != "brouillon" and inv.status != "annulee" and inv.credit_of_id is not None:
        # Philippe (2026-10-16) : un avoir cree depuis une facture s'applique tout seul a cette facture a l'emission
        # (jusqu'a son solde) -- elle devient payee ; ce qui depasse reste un avoir ouvert du client
        await db.flush()
        await _apply_credit_to_origin(db, inv)
    elif was_draft and inv.status != "brouillon" and inv.status != "annulee":
        await db.flush()
        from app.core.client_credit import on_issued
        await on_issued(db, inv)     # TASK-005.13 / 042.2 : l'echange (troc), puis le credit du client, paient la facture emise
    await db.commit()
    inv = await _get_inv(invoice_id, db)
    return await _build_out(inv, db)


async def _apply_credit_to_origin(db: AsyncSession, credit: Invoice) -> None:
    from app.models.client_payment import CreditAllocation
    from app.api.v1.endpoints.payments import settled_amounts, _recalculate_invoice_status, recalc_credit_status
    origin = await db.get(Invoice, credit.credit_of_id)
    if not origin or origin.status in ("brouillon", "annulee"):
        return
    due = Decimal(origin.total) - ((await settled_amounts(db, [origin.id])).get(origin.id) or Decimal("0"))
    used = (await db.execute(select(func.sum(CreditAllocation.amount)).where(CreditAllocation.credit_invoice_id == credit.id))).scalar() or Decimal("0")
    amount = min(abs(Decimal(credit.total)) - Decimal(used), due)
    if amount <= 0:
        return
    db.add(CreditAllocation(credit_invoice_id=credit.id, invoice_id=origin.id, amount=_money(amount), applied_at=clock.today()))
    await db.flush()
    await _recalculate_invoice_status(origin.id, db)
    await recalc_credit_status(credit.id, db)


@router.delete("/{invoice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_invoice(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    inv = await _get_inv(invoice_id, db)
    if inv.status != "brouillon":
        # Facture emise (2026-10-26, Philippe : « le refus de supprimer les factures, c'est seulement si elles ont ete
        # entrees dans un rapport de taxes complete ») : supprimable si elle n'est pas datee dans une periode declaree
        # (tax_lock_date) et que rien ne s'y rattache (paiement, avoir, troc : a retirer d'abord). Un avoir emis : non.
        # Avoir emis (2026-11-19, Philippe : « on supprime, je comprends pas que j'aie pas cette option ») : meme regle
        # qu'une facture emise -- hors periode declaree, applique nulle part et pas rembourse.
        if inv.credit_of_id is not None:
            await _check_can_delete_issued_credit(inv, db)
        else:
            await _check_can_delete_issued(inv, db)
    # Pas de verrou de periode declaree ici (2026-10-07, Philippe : « s'ils sont en brouillon, ils ne faisaient pas
    # partie des taxes ou impots ») : un brouillon n'entre jamais dans les rapports de taxes ; une facture emise d'une
    # periode declaree ne peut toujours pas revenir en brouillon (_check_can_revert_to_draft), donc jamais etre supprimee.
    # Supprimer le dernier avoir cree (brouillon) = « ne pas continuer » : son numero est rendu au compteur (2026-10-16)
    if inv.credit_of_id is not None:
        from sqlalchemy import text as _text
        m = re.match(r"^CN-0*(\d+)$", inv.number or "")
        if m:
            await db.execute(_text("update document_counters set next_value = :n where key = 'credit' and next_value = :n + 1"),
                             {"n": int(m.group(1))})
    await db.delete(inv)
    await db.commit()


# ── Lines ─────────────────────────────────────────────────────────────────────

@router.post("/{invoice_id}/offer", response_model=InvoiceOut)
async def offer_invoice(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-005.22 (Philippe : « un moyen de mettre donner pour ne pas que les brouillons que je veux donner pop a chaque
    semaine ») : un brouillon offert au client passe au statut annulee avec offered_at -- hors taxes, hors solde, hors
    portail, hors rappel des brouillons ; visible « Offerte » dans l'historique. Seulement un brouillon : une facture
    emise a pu etre declaree, elle se credite par un avoir."""
    inv = await _get_inv(invoice_id, db)
    if inv.status != "brouillon":
        raise HTTPException(status_code=400, detail="Seule une facture en brouillon peut être offerte (une facture émise se crédite par un avoir)")
    if inv.credit_of_id is not None:
        raise HTTPException(status_code=400, detail="Un avoir ne s'offre pas")
    inv.status, inv.offered_at = "annulee", datetime.now().astimezone()
    await db.commit()
    return await _build_out(await _get_inv(invoice_id, db), db)


@router.post("/{invoice_id}/unoffer", response_model=InvoiceOut)
async def unoffer_invoice(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Annule « Offrir » : la facture redevient un brouillon."""
    inv = await _get_inv(invoice_id, db)
    if not inv.offered_at:
        raise HTTPException(status_code=400, detail="Cette facture n'est pas offerte")
    inv.status, inv.offered_at = "brouillon", None
    await db.commit()
    return await _build_out(await _get_inv(invoice_id, db), db)


class BellIgnoreIn(BaseModel):
    ignored: bool


@router.put("/{invoice_id}/bell-ignore", response_model=InvoiceOut)
async def bell_ignore_invoice(invoice_id: uuid.UUID, p: BellIgnoreIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """TASK-047.6 : « Ignorer dans la cloche » / « Ne plus ignorer ». La facture reste en retard ; seule la cloche n'en
    parle plus (Philippe : elle sort de la cloche si elle est payée ou si je la fais ignorer)."""
    inv = await _get_inv(invoice_id, db)
    if p.ignored and inv.status != "en_retard":
        raise HTTPException(status_code=400, detail="Seule une facture en retard peut être ignorée dans la cloche")
    inv.bell_ignored_at, inv.bell_ignored_by = (datetime.now().astimezone(), user.id) if p.ignored else (None, None)
    await db.commit()
    return await _build_out(await _get_inv(invoice_id, db), db)


@router.post("/{invoice_id}/lines", response_model=InvoiceOut)
async def add_line(invoice_id: uuid.UUID, payload: LineCreate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    inv = await _get_inv(invoice_id, db)
    line = InvoiceLine(
        invoice_id=inv.id,
        catalogue_item_id=payload.catalogue_item_id,
        description=payload.description,
        qty=payload.qty,
        unit_price=payload.unit_price,
        line_total=_money(Decimal(str(payload.qty)) * Decimal(str(payload.unit_price))),
        sort_order=payload.sort_order or len(inv.lines),
        is_taxable=payload.is_taxable,
    )
    db.add(line)
    await db.flush()
    inv = await _get_inv(invoice_id, db)
    _recalc(inv)
    await db.commit()
    inv = await _get_inv(invoice_id, db)
    return await _build_out(inv, db)


@router.put("/{invoice_id}/lines/{line_id}", response_model=InvoiceOut)
async def update_line(invoice_id: uuid.UUID, line_id: uuid.UUID, payload: LineUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    inv = await _get_inv(invoice_id, db)
    line = next((l for l in inv.lines if l.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Ligne introuvable")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(line, field, value)
    line.line_total = _money(Decimal(str(line.qty)) * Decimal(str(line.unit_price)))
    _recalc(inv)
    await db.commit()
    inv = await _get_inv(invoice_id, db)
    return await _build_out(inv, db)


@router.delete("/{invoice_id}/lines/{line_id}", response_model=InvoiceOut)
async def delete_line(invoice_id: uuid.UUID, line_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    inv = await _get_inv(invoice_id, db)
    line = next((l for l in inv.lines if l.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Ligne introuvable")
    await db.delete(line)
    await db.flush()
    inv = await _get_inv(invoice_id, db)
    _recalc(inv)
    await db.commit()
    inv = await _get_inv(invoice_id, db)
    return await _build_out(inv, db)


# ── Actions ───────────────────────────────────────────────────────────────────

# ── Actions de masse (TASK-046, 2026-10-08) ──────────────────────────────────
# Lignes cochees dans une liste (case, Ctrl+clic, Maj+clic) -> barre d'actions. Ici : marquer « a regler en troc »
# et crediter le reste. Le paiement groupe passe par POST /payments/multi, l'echange par POST /barter/companies/{id}.

class BulkIdsIn(BaseModel):
    ids: list[uuid.UUID]


class BulkBarterFlagIn(BulkIdsIn):
    value: bool


async def _bulk_invoices(db: AsyncSession, ids: list) -> list[Invoice]:
    if not ids:
        raise HTTPException(status_code=400, detail="Aucune facture choisie")
    invs = (await db.execute(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id.in_(ids))
                             .order_by(Invoice.issue_date, Invoice.number))).scalars().all()
    if len(invs) != len(set(ids)):
        raise HTTPException(status_code=404, detail="Facture introuvable")
    return invs


@router.post("/bulk/barter-flag")
async def bulk_barter_flag(payload: BulkBarterFlagIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Marque (ou retire) « a regler en troc » sur les factures choisies (jamais sur un avoir ni un avis de retard)."""
    if payload.value:
        from app.api.v1.endpoints.settings import require_barter
        await require_barter(db)
    done = skipped = 0
    for inv in await _bulk_invoices(db, payload.ids):
        if inv.credit_of_id is not None or inv.late_fee_for_id is not None:
            skipped += 1
            continue
        if inv.barter_settlement != payload.value:
            inv.barter_settlement = payload.value
            done += 1
    await db.commit()
    return {"done": done, "skipped": skipped}


async def credit_remainder(db: AsyncSession, inv: Invoice, remainder: Decimal) -> Invoice:
    """Avoir emis du reste impaye d'une facture, applique aussitot. Les taxes suivent la facture : le reste (taxes
    comprises) est reparti en part taxable / non taxable au prorata, puis la base est ajustee au cent pres pour que
    l'avoir egale exactement le reste. Ne fait pas le commit."""
    from app.models.client_payment import CreditAllocation
    from app.api.v1.endpoints.payments import _recalculate_invoice_status, recalc_credit_status
    today = clock.today()
    ratio = remainder / Decimal(inv.total)
    taxable = sum((Decimal(str(l.line_total)) for l in inv.lines if l.is_taxable is not False), Decimal("0"))
    other = sum((Decimal(str(l.line_total)) for l in inv.lines if l.is_taxable is False), Decimal("0"))
    credit = Invoice(number=await _next_credit_number(db), company_id=inv.company_id, issue_date=today, due_date=today,
                     status="envoyee", transmission_status="non_transmise",
                     notes=f"Avoir du solde impayé de la facture {inv.number}", apply_tps=inv.apply_tps, apply_tvq=inv.apply_tvq,
                     tps_rate=inv.tps_rate, tvq_rate=inv.tvq_rate, is_recurring=False, credit_of_id=inv.id)
    db.add(credit)
    await db.flush()
    label = f"Crédit du solde impayé de la facture {inv.number}"
    parts = [(p, flag) for p, flag in ((_money(taxable * ratio), True), (_money(other * ratio), False)) if p]
    lines = [InvoiceLine(invoice_id=credit.id, description=label + ("" if flag or len(parts) == 1 else " (non taxable)"),
                         qty=1, unit_price=-float(p), line_total=-p, sort_order=k, is_taxable=flag) for k, (p, flag) in enumerate(parts)]
    for l in lines:
        db.add(l)
    await db.flush()
    credit = await _get_inv(credit.id, db)
    _recalc(credit)
    target = -remainder
    if credit.total != target and lines:
        first = credit.lines[0]
        base = Decimal(str(first.line_total))
        for step in sorted((Decimal(k) / 100 for k in range(-5, 6)), key=abs):
            first.line_total, first.unit_price = base + step, float(base + step)
            _recalc(credit)
            if credit.total == target:
                break
        if credit.total != target:                    # aucun montant de base ne tombe pile : ligne d'arrondi
            first.line_total, first.unit_price = base, float(base)
            _recalc(credit)
            diff = target - credit.total
            db.add(InvoiceLine(invoice_id=credit.id, description="Ajustement d'arrondi", qty=1, unit_price=float(diff),
                               line_total=diff, sort_order=9, is_taxable=False))
            await db.flush()
            credit = await _get_inv(credit.id, db)
            _recalc(credit)
    db.add(CreditAllocation(credit_invoice_id=credit.id, invoice_id=inv.id, amount=remainder, applied_at=today))
    await db.flush()
    await _recalculate_invoice_status(inv.id, db)
    await recalc_credit_status(credit.id, db)
    return credit


@router.post("/bulk/credit-remainder")
async def bulk_credit_remainder(payload: BulkIdsIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Credite le reste impaye de chaque facture choisie : un avoir emis par facture, applique aussitot."""
    from app.api.v1.endpoints.payments import settled_amounts
    invs = await _bulk_invoices(db, payload.ids)
    paid = await settled_amounts(db, [i.id for i in invs])
    out, skipped = [], 0
    for inv in invs:
        remainder = _money(Decimal(inv.total) - (paid.get(inv.id) or Decimal("0")))
        if inv.credit_of_id is not None or inv.status in ("brouillon", "annulee") or remainder <= 0:
            skipped += 1
            continue
        credit = await credit_remainder(db, inv, remainder)
        out.append({"invoice": inv.number, "credit": credit.number, "amount": float(remainder)})
    await db.commit()
    return {"credits": out, "skipped": skipped}


@router.get("/late-fees/preview")
async def late_fees_preview(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Avis de retard qui seraient crees aujourd'hui (TASK-005.14) -- rien n'est ecrit, meme si c'est eteint."""
    from app.core import late_fees
    cfg = await late_fees.config(db)
    out = []
    for c in await late_fees.candidates(db, cfg):
        out.append({"company_id": str(c["company_id"]), "company_name": c["company_name"], "base": float(c["base"]),
                    "email": await late_fees.billing_email(db, c["company_id"]),
                    "interest": float(c["interest"]), "admin": float(c["admin"]), "total": float(c["interest"] + c["admin"]),
                    "last_notice": c["last_notice"], "oldest_number": c["oldest"].number, "oldest_due": c["oldest"].due_date,
                    "invoices": [{"id": str(i.id), "number": i.number, "due_date": i.due_date, "balance": float(b),
                                  "late_fee": i.late_fee_for_id is not None} for i, b in c["invoices"]]})
    return {"enabled": cfg["enabled"], "today": clock.today(), "notices": out}


@router.post("/mark-overdue", status_code=status.HTTP_200_OK)
async def mark_overdue(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    today = clock.today()
    result = await db.execute(
        select(Invoice).where(
            and_(Invoice.status == "envoyee", Invoice.due_date < today)
        )
    )
    overdue = result.scalars().all()
    for inv in overdue:
        inv.status = "en_retard"
    await db.commit()
    return {"updated": len(overdue)}


class CreditIn(BaseModel):
    gift: bool = False          # « Donner la facture » (Philippe 2026-11-05)


@router.post("/{invoice_id}/credit-remainder", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
async def credit_invoice_remainder(invoice_id: uuid.UUID, payload: CreditIn | None = None, db: AsyncSession = Depends(get_db),
                                   _: User = Depends(get_current_user)):
    """TASK-005.33 (Philippe 2026-11-16) : créditer -- ou donner -- ce qui reste à payer sur une facture émise
    (partiellement payée, en retard ou envoyée) : avoir du solde, émis et appliqué aussitôt. « Donner » : l'avoir
    n'est pas envoyé au client. Renvoie l'avoir créé."""
    from app.api.v1.endpoints.payments import settled_amounts
    inv = await _get_inv(invoice_id, db)
    if inv.credit_of_id is not None:
        raise HTTPException(status_code=400, detail="Un avoir ne peut pas être crédité")
    if inv.status in ("brouillon", "annulee"):
        raise HTTPException(status_code=400, detail="Seule une facture émise peut être créditée")
    paid = (await settled_amounts(db, [inv.id])).get(inv.id) or Decimal("0")
    remainder = _money(Decimal(inv.total) - paid)
    if remainder <= 0:
        raise HTTPException(status_code=400, detail="Cette facture n'a plus de solde à créditer")
    credit = await credit_remainder(db, inv, remainder)
    if payload and payload.gift:
        credit.transmission_status = "donnee"
        credit.notes = f"Facture {inv.number} donnée : solde de {remainder} $ crédité"
    await db.commit()
    credit = await _get_inv(credit.id, db)
    return await _build_out(credit, db)


@router.post("/{invoice_id}/credit", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
async def create_credit(invoice_id: uuid.UUID, payload: CreditIn | None = None, db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_user)):
    original = await _get_inv(invoice_id, db)
    if original.credit_of_id is not None:
        raise HTTPException(status_code=400, detail="Un avoir ne peut pas être crédité")
    credit = Invoice(
        number=await _next_credit_number(db),
        company_id=original.company_id,
        issue_date=clock.today(),
        due_date=clock.today(),
        notes=f"Avoir pour facture {original.number}",
        apply_tps=original.apply_tps,
        apply_tvq=original.apply_tvq,
        tps_rate=original.tps_rate,
        tvq_rate=original.tvq_rate,
        is_recurring=False,
        credit_of_id=original.id,
        # « Donner » (TASK-005.32) : l'avoir d'une facture donnee n'est pas envoye ; le client recoit la facture PAYÉ
        transmission_status="donnee" if payload and payload.gift else None,
    )
    db.add(credit)
    await db.flush()
    for line in original.lines:
        db.add(InvoiceLine(
            invoice_id=credit.id,
            catalogue_item_id=line.catalogue_item_id,
            description=line.description,
            qty=line.qty,
            # Signe inverse (pas -abs) : une ligne de rabais negative redevient positive dans l'avoir
            unit_price=-line.unit_price,
            line_total=-line.line_total,
            sort_order=line.sort_order,
            is_taxable=line.is_taxable,
        ))
    await db.flush()
    credit = await _get_inv(credit.id, db)
    _recalc(credit)
    await db.commit()
    credit = await _get_inv(credit.id, db)
    return await _build_out(credit, db)


@router.post("/{invoice_id}/generate-next", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
async def generate_next(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    original = await _get_inv(invoice_id, db)
    if not original.is_recurring or not original.recurrence_frequency:
        raise HTTPException(status_code=400, detail="Facture non récurrente")
    freq_map = {"mensuel": relativedelta(months=1), "bimestriel": relativedelta(months=2), "trimestriel": relativedelta(months=3), "biannuel": relativedelta(months=6), "annuel": relativedelta(years=1)}
    delta = freq_map.get(original.recurrence_frequency)
    if not delta:
        raise HTTPException(status_code=400, detail="Fréquence inconnue")
    base = original.recurrence_next_date or original.due_date
    next_issue = base
    next_due = base + delta
    next_inv = Invoice(
        number=await _next_number(db),
        company_id=original.company_id,
        issue_date=next_issue,
        due_date=next_due,
        notes=original.notes,
        apply_tps=original.apply_tps,
        apply_tvq=original.apply_tvq,
        tps_rate=original.tps_rate,
        tvq_rate=original.tvq_rate,
        is_recurring=True,
        recurrence_frequency=original.recurrence_frequency,
        recurrence_next_date=next_due + delta,
    )
    db.add(next_inv)
    await db.flush()
    for line in original.lines:
        db.add(InvoiceLine(
            invoice_id=next_inv.id,
            catalogue_item_id=line.catalogue_item_id,
            description=line.description,
            qty=line.qty,
            unit_price=line.unit_price,
            line_total=line.line_total,
            sort_order=line.sort_order,
            is_taxable=line.is_taxable,
        ))
    original.recurrence_next_date = next_due
    await db.flush()
    next_inv = await _get_inv(next_inv.id, db)
    _recalc(next_inv)
    await db.commit()
    next_inv = await _get_inv(next_inv.id, db)
    return await _build_out(next_inv, db)


async def _invoice_pdf_bytes(invoice_id, db) -> tuple:
    """Un seul document (Philippe, 2026-10-15 : « PDF c'est tout ») : l'original de l'ancien logiciel s'il existe
    (TASK-005.23), sinon le PDF d'ERPCRM (TASK-005.20)."""
    from app.core.invoice_pdf import generate_invoice_pdf
    from app.core.invoice_originals import original_bytes
    inv = await db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Facture introuvable")
    pdf_bytes = original_bytes(inv)
    if pdf_bytes is None:
        try:
            pdf_bytes = await generate_invoice_pdf(invoice_id, db)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
    return inv, pdf_bytes


@router.get("/{invoice_id}/preview")
async def preview_invoice(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Le document affiche dans la fiche de la facture : chaque page du PDF en image (fiable partout, cellulaire compris)."""
    from app.core.pdf_preview import cached_pdf_pages
    from app.core.invoice_originals import original_bytes
    from app.core.invoice_pdf import invoice_html
    inv = await db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(status_code=404, detail="Facture introuvable")
    orig = original_bytes(inv)
    if orig is not None:                       # document d'origine : images faites une fois
        return {"pages": cached_pdf_pages(inv.original_pdf, orig)}
    return {"html": await invoice_html(invoice_id, db)}   # facture ERPCRM : la page elle-meme, sans fabriquer de PDF


@router.get("/{invoice_id}/pdf")
async def download_invoice_pdf(invoice_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """PDF d'une facture : le document d'origine s'il existe, sinon celui d'ERPCRM."""
    inv, pdf_bytes = await _invoice_pdf_bytes(invoice_id, db)
    filename = f"{'avoir' if inv and inv.credit_of_id else 'facture'}-{inv.number if inv else invoice_id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
