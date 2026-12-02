import re
import uuid
from collections import Counter
from decimal import Decimal
from datetime import datetime, date, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, delete, or_
from pydantic import BaseModel, field_validator
from app.core import clock
from app.core.database import get_db
from app.core.bank_statement_parser import parse_statement, StatementParseError
from app.core.bank_chart import GRANULARITIES, AccountSeries, build_chart
from app.api.v1.endpoints.settings import get_setting
from app.api.v1.endpoints.auth import get_current_user
from app.models.bank_account import BankAccount, BankStatementImport, BankTransaction, BankPayeeRule
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.models.company import Company
from app.models.invoice import Invoice
from app.models.payment import PaymentMethod
from app.core import bank_matching as bm
from app.api.v1.endpoints.payments import _recalculate_invoice_status
from app.models.user import User
from app.models.purchases import Vendor, VendorCredit

router = APIRouter()

# Releves originaux : hors du dossier /uploads (servi publiquement), jamais commites
STATEMENTS_DIR = Path(__file__).resolve().parents[4] / "storage" / "bank_statements"
MAX_STATEMENT_BYTES = 5 * 1024 * 1024

ACCOUNT_TYPES = ("bank", "credit_card", "petty_cash", "reimbursement")   # reimbursement : 2026-11-14, ce que l'entreprise doit a Philippe


# ── Schemas ──────────────────────────────────────────────────────────────────

class BankAccountOut(BaseModel):
    id: uuid.UUID
    account_type: str
    name: str
    institution: str | None
    account_last4: str | None
    notes: str | None
    repayment_payee: str | None = None      # TASK-044.10 : carte -- beneficiaire des retraits qui la remboursent
    to_repay: float | None = None           # TASK-044.10 : carte -- achats pas encore rembourses
    feed_connected: bool
    last_synced_at: datetime | None
    is_active: bool
    # Calcules depuis les releves importes
    unclassified_count: int = 0
    bank_balance: float | None = None
    bank_balance_date: date | None = None
    last_feed_date: date | None = None
    model_config = {"from_attributes": True}


class StatementImportOut(BaseModel):
    id: uuid.UUID
    filename: str
    file_format: str
    period_start: date | None
    period_end: date | None
    rows_total: int
    rows_new: int
    rows_duplicate: int
    ledger_balance: float | None
    ledger_balance_date: date | None
    created_at: datetime
    model_config = {"from_attributes": True}


class TransactionOut(BaseModel):
    id: uuid.UUID
    posted_date: date
    amount: float
    description: str
    payee: str | None
    reference: str | None
    status: str
    import_id: uuid.UUID | None
    company_id: uuid.UUID | None = None
    company_name: str | None = None
    company_source: str | None = None
    client_payment_id: uuid.UUID | None = None
    payment_created: bool = False
    matched_at: datetime | None = None
    invoice_numbers: list[str] = []
    invoices: list[dict] = []       # {id, number} : liens vers les factures (TASK-054)
    credit_left: float = 0          # partie du depot encore en credit au dossier du client (2026-10-08)
    lost_invoice: bool = False      # paiement d'une facture perdue de l'ancien logiciel (TASK-005.24)
    lost_invoice_number: str | None = None
    suggestion: dict | None = None  # onglet « Reconnu » : suggestion sure pour « Valider »
    auto_matched: bool = False      # associee automatiquement a l'import (TASK-042.2)
    ai_status: str | None = None
    ai_company_id: uuid.UUID | None = None
    ai_company_name: str | None = None
    ai_confidence: int | None = None
    ai_note: str | None = None
    vendor_id: uuid.UUID | None = None      # retraits (TASK-042.4)
    vendor_name: str | None = None
    vendor_source: str | None = None        # manual | rule | name (name = proposition a accepter)
    expense_id: uuid.UUID | None = None
    vendor_payment_id: uuid.UUID | None = None
    vendor_credit_id: uuid.UUID | None = None   # TASK-042.16 : depot venant d'un fournisseur (avoir rembourse)
    card_account_id: uuid.UUID | None = None    # TASK-044.10 : retrait qui rembourse une carte de credit
    withdrawal_label: str | None = None     # ce qui explique le retrait associe
    ai_queue_position: int | None = None    # place dans la file de l'IA (1 = la prochaine)
    ai_eta_seconds: int | None = None       # attente estimee
    model_config = {"from_attributes": True}


class AllocIn(BaseModel):
    invoice_id: uuid.UUID
    amount: float


class MatchIn(BaseModel):
    """Soit lier un encaissement existant (client_payment_id), soit repartir le depot sur des factures."""
    client_payment_id: uuid.UUID | None = None
    allocations: list[AllocIn] = []
    # Ce qui n'est reparti sur aucune facture va en credit au dossier du client (core/client_credit.py) ; sans
    # aucune facture, le depot entier va en credit de cette compagnie (2026-10-08)
    company_id: uuid.UUID | None = None
    method_code: str | None = None
    remember_payee: bool = True


class CompanyAssignIn(BaseModel):
    company_id: uuid.UUID | None = None
    remember: bool = True
    auto_match: bool = True     # « Accepter » va jusqu'au bout : associe aussitot si c'est sur
    forget: bool = False        # retrait du client (company_id vide) : oublier aussi la regle de ce beneficiaire
    restore_source: str | None = None   # 2026-11-13 : « Fermer » sans OK remet la transaction exactement comme a l'ouverture


class RuleUpdate(BaseModel):
    company_id: uuid.UUID


class BulkIn(BaseModel):
    ids: list[uuid.UUID]
    action: str  # exclude | restore | validate


def _check_type(v: str | None) -> str | None:
    if v is not None and v not in ACCOUNT_TYPES:
        raise ValueError(f"Type de compte invalide (attendu : {', '.join(ACCOUNT_TYPES)})")
    return v


def _check_last4(v: str | None) -> str | None:
    if v in (None, ""):
        return None
    if not (v.isdigit() and len(v) == 4):
        raise ValueError("Le numero de compte doit etre les 4 derniers chiffres")
    return v


class BankAccountCreate(BaseModel):
    account_type: str = "bank"
    name: str
    institution: str | None = None
    account_last4: str | None = None
    notes: str | None = None
    repayment_payee: str | None = None

    _type = field_validator("account_type")(_check_type)
    _last4 = field_validator("account_last4")(_check_last4)


class BankAccountUpdate(BaseModel):
    account_type: str | None = None
    name: str | None = None
    institution: str | None = None
    account_last4: str | None = None
    notes: str | None = None
    repayment_payee: str | None = None
    is_active: bool | None = None

    _type = field_validator("account_type")(_check_type)
    _last4 = field_validator("account_last4")(_check_last4)


# ── Comptes ──────────────────────────────────────────────────────────────────

async def _account_out(acc: BankAccount, db: AsyncSession) -> BankAccountOut:
    out = BankAccountOut.model_validate(acc)
    out.unclassified_count = (await db.execute(
        select(func.count()).where(BankTransaction.account_id == acc.id, BankTransaction.status == "unclassified")
    )).scalar() or 0
    out.last_feed_date = (await db.execute(
        select(func.max(BankTransaction.posted_date)).where(BankTransaction.account_id == acc.id)
    )).scalar()
    # Solde du releve le plus recent qui en fournit un (OFX) ; un CSV n'en donne pas
    last = (await db.execute(
        select(BankStatementImport)
        .where(BankStatementImport.account_id == acc.id, BankStatementImport.ledger_balance.is_not(None))
        .order_by(BankStatementImport.ledger_balance_date.desc().nulls_last(), BankStatementImport.created_at.desc())
        .limit(1)
    )).scalar_one_or_none()
    if last:
        out.bank_balance = float(last.ledger_balance)
        out.bank_balance_date = last.ledger_balance_date
    if acc.account_type in ("credit_card", "reimbursement"):       # TASK-044.10 (+ compte de remboursement, 2026-11-14)
        from app.core import card_account
        out.to_repay = (await card_account.summary(db, acc))["to_repay"]
    return out


async def _get_account(account_id: uuid.UUID, db: AsyncSession) -> BankAccount:
    acc = await db.get(BankAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Compte introuvable")
    return acc


@router.get("/accounts", response_model=list[BankAccountOut])
async def list_accounts(include_inactive: bool = False, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    q = select(BankAccount).order_by(BankAccount.name)
    if not include_inactive:
        q = q.where(BankAccount.is_active == True)
    result = await db.execute(q)
    return [await _account_out(a, db) for a in result.scalars().all()]


@router.post("/accounts", response_model=BankAccountOut, status_code=status.HTTP_201_CREATED)
async def create_account(payload: BankAccountCreate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Nom requis")
    acc = BankAccount(**payload.model_dump())
    db.add(acc)
    await db.commit()
    await db.refresh(acc)
    return await _account_out(acc, db)


@router.put("/accounts/{account_id}", response_model=BankAccountOut)
async def update_account(account_id: uuid.UUID, payload: BankAccountUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    acc = await db.get(BankAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Compte introuvable")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and not (data["name"] or "").strip():
        raise HTTPException(status_code=400, detail="Nom requis")
    for field, value in data.items():
        setattr(acc, field, value)
    await db.commit()
    await db.refresh(acc)
    return await _account_out(acc, db)


# ── Releves bancaires ────────────────────────────────────────────────────────

@router.post("/accounts/{account_id}/statements")
async def import_statement(
    account_id: uuid.UUID,
    file: UploadFile = File(...),
    dry_run: bool = Form(True),
    include_probable: bool = Form(False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lit un releve OFX/QFX/QBO ou CSV. dry_run=true : apercu sans rien enregistrer
    (nouvelles lignes vs deja importees) ; dry_run=false : importe les nouvelles lignes.

    TASK-042.2 : en plus des doublons exacts (meme FITID ou meme cle), les « doublons probables »
    -- meme date et meme montant qu'une transaction deja importee depuis un AUTRE fichier ou format
    (ex. CSV depose a la main + releve recu par SFTP) -- sont ecartes, sauf include_probable. Compte
    par compte : deux frais identiques le meme jour restent deux lignes. Apres l'import, les depots
    dont l'association est sure (bm.best_exact) sont associes automatiquement ; les depots non
    reconnus sont confies a l'IA locale, qui propose un client sans jamais confirmer."""
    acc = await _get_account(account_id, db)
    if acc.account_type == "petty_cash":
        raise HTTPException(status_code=400, detail="Une petite caisse n'a pas de relevé bancaire")
    raw = await file.read()
    if len(raw) > MAX_STATEMENT_BYTES:
        raise HTTPException(status_code=400, detail="Fichier trop volumineux (5 Mo maximum)")
    filename = file.filename or "releve"
    try:
        st = parse_statement(raw, filename)
    except StatementParseError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Lignes a 0,00 $ (avis de frais nuls) : aucun argent n'a bouge, rien a classer -- ignorees
    zero_count = sum(1 for l in st.lines if l.amount == 0)
    st.lines = [l for l in st.lines if l.amount != 0]
    if not st.lines:
        raise HTTPException(status_code=400, detail="Le fichier ne contient que des lignes à 0,00 $")

    keys = [l.dedup_key for l in st.lines]
    existing = set((await db.execute(
        select(BankTransaction.dedup_key).where(BankTransaction.account_id == acc.id, BankTransaction.dedup_key.in_(keys))
    )).scalars().all())
    new_lines, seen = [], set()
    for l in st.lines:
        if l.dedup_key in existing or l.dedup_key in seen:
            continue
        seen.add(l.dedup_key)
        new_lines.append(l)

    # Doublons probables : meme date + meme montant qu'une ligne deja en base, en surplus des doublons exacts
    probable = []
    if new_lines:
        dates = [l.posted_date for l in st.lines]
        in_db = Counter((d, Decimal(a)) for d, a in (await db.execute(
            select(BankTransaction.posted_date, BankTransaction.amount).where(
                BankTransaction.account_id == acc.id, BankTransaction.posted_date >= min(dates), BankTransaction.posted_date <= max(dates))
        )).all())
        explained = Counter((l.posted_date, l.amount) for l in st.lines if l.dedup_key in existing)
        avail = in_db - explained
        kept = []
        for l in new_lines:
            k = (l.posted_date, l.amount)
            if avail[k] > 0:
                avail[k] -= 1
                probable.append(l)
            else:
                kept.append(l)
        if not include_probable:
            new_lines = kept

    # Le numero du fichier doit finir par les 4 chiffres du compte choisi -- avertissement seulement
    file_digits = re.sub(r"\D", "", st.account_number or "")
    mismatch = bool(acc.account_last4 and file_digits and not file_digits.endswith(acc.account_last4))

    # TASK-042.25 : suivi des transactions (Philippe, 2026-11-27). Le fichier doit se raccrocher a ce qui est deja
    # dans le compte, des deux cotes ou il y a deja quelque chose : en bas, une ligne deja importee datee au plus tard
    # le jour de la 1re nouvelle ; en haut, une ligne deja importee datee au plus tot le jour de la derniere nouvelle.
    # nothing_new = tout le fichier est deja la (verification d'un vieux releve) ; filled = trou comble des deux cotes.
    gap_before = gap_after = None
    if not new_lines:
        continuity = "nothing_new"
    elif not (await db.execute(select(BankTransaction.id).where(BankTransaction.account_id == acc.id).limit(1))).first():
        continuity = "first"
    else:
        known = [l.posted_date for l in st.lines if l.dedup_key in existing] + [l.posted_date for l in probable]
        nmin, nmax = min(l.posted_date for l in new_lines), max(l.posted_date for l in new_lines)
        has_before = (await db.execute(select(BankTransaction.id).where(
            BankTransaction.account_id == acc.id, BankTransaction.posted_date < nmin).limit(1))).first() is not None
        has_after = (await db.execute(select(BankTransaction.id).where(
            BankTransaction.account_id == acc.id, BankTransaction.posted_date > nmax).limit(1))).first() is not None
        if has_before and not any(d <= nmin for d in known):
            gap_before = nmin
        if has_after and not any(d >= nmax for d in known):
            gap_after = nmax
        if gap_before or gap_after:
            continuity = "gap"
        else:
            continuity = "filled" if has_before and has_after else "confirmed"

    result = {
        "continuity": continuity,
        "gap_before": gap_before,
        "gap_after": gap_after,
        "file_format": st.file_format,
        "period_start": st.period_start,
        "period_end": st.period_end,
        "rows_total": len(st.lines),
        "rows_new": len(new_lines),
        "rows_duplicate": len(st.lines) - len(new_lines) - (0 if include_probable else len(probable)),
        "rows_probable_duplicate": len(probable),
        "probable_duplicates": [{"posted_date": l.posted_date, "amount": float(l.amount), "description": l.description} for l in probable[:20]],
        "rows_zero_skipped": zero_count,
        "ledger_balance": float(st.ledger_balance) if st.ledger_balance is not None else None,
        "ledger_balance_date": st.ledger_balance_date,
        "file_account_last4": file_digits[-4:] if file_digits else None,
        "account_mismatch": mismatch,
        "preview": [
            {"posted_date": l.posted_date, "amount": float(l.amount), "description": l.description, "new": l in new_lines}
            for l in sorted(st.lines, key=lambda x: x.posted_date, reverse=True)[:10]
        ],
        "import_id": None,
    }
    if dry_run:
        return result
    if not new_lines:
        raise HTTPException(status_code=400, detail="Toutes les transactions de ce fichier sont déjà importées")

    imp = BankStatementImport(
        account_id=acc.id, filename=filename[:255], file_format=st.file_format,
        period_start=st.period_start, period_end=st.period_end,
        rows_total=len(st.lines), rows_new=len(new_lines), rows_duplicate=len(st.lines) - len(new_lines),
        ledger_balance=st.ledger_balance, ledger_balance_date=st.ledger_balance_date,
        imported_by=current_user.id,
    )
    db.add(imp)
    await db.flush()
    for l in new_lines:
        db.add(BankTransaction(
            account_id=acc.id, import_id=imp.id, posted_date=l.posted_date, amount=l.amount,
            description=l.description, payee=l.payee, reference=(l.reference or None) and l.reference[:100],
            fitid=l.fitid and l.fitid[:255], dedup_key=l.dedup_key,
        ))

    STATEMENTS_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)[-100:]
    path = STATEMENTS_DIR / f"{imp.id}_{safe}"
    path.write_bytes(raw)
    imp.stored_path = str(path)

    await db.flush()
    result["rows_recognized"] = await bm.apply_rules(db, account_id=acc.id)
    await db.flush()
    new_tx_ids = list((await db.execute(select(BankTransaction.id).where(BankTransaction.import_id == imp.id))).scalars().all())
    result["rows_vendor_recognized"] = await bm.propose_vendors(db, new_tx_ids)
    await db.commit()
    result["import_id"] = imp.id
    new_ids = list((await db.execute(select(BankTransaction.id).where(BankTransaction.import_id == imp.id))).scalars().all())
    result["rows_auto_matched"] = await _auto_associate(db, new_ids)
    result["rows_sent_to_ai"] = await _queue_for_ai(db, new_ids)
    return result


def _match_body(sug: dict) -> "MatchIn":
    """Suggestion sure -> association : paiement a lier, ou factures (les plus vieilles d'abord)."""
    if sug["kind"] == "payment":
        return MatchIn(client_payment_id=sug["id"], remember_payee=False)
    if sug["kind"] == "credit":
        return MatchIn(company_id=sug["company_id"], remember_payee=False)
    allocs = sug.get("allocations") or [{"invoice_id": sug["id"], "amount": sug["balance"]}]
    # 2026-11-13 : une association automatique ne reecrit jamais les regles de beneficiaire (elle les suit)
    return MatchIn(allocations=[AllocIn(invoice_id=a["invoice_id"], amount=a["amount"]) for a in allocs], remember_payee=False)


def _desc_key(desc: str | None) -> str:
    """Libelle du releve sans chiffres ni ponctuation (« FACTURATION MENSUELLE 09/2026 » -> « facturation mensuelle »)."""
    return re.sub(r"\s+", " ", re.sub(r"[0-9#/.\-]+", " ", (desc or "").lower())).strip()


async def _expense_by_example(db: AsyncSession, tx: BankTransaction) -> "NewExpenseIn | None":
    """Classement automatique d'un retrait reconnu (Philippe, 2026-10-21 : « classe automatiquement ce qui est sûr ») :
    sur seulement si ce fournisseur, avec ce meme libelle de releve, a deja AU MOINS 3 retraits classes en depense, et
    tous de la meme facon (meme compte de depense, meme mode et meme code de taxes). On recopie alors ce traitement.
    Le gouvernement, les paiements de factures fournisseurs et les historiques melanges ne passent jamais ici."""
    from app.models.purchases import Expense
    if not tx.vendor_id or tx.vendor_source == "name":
        return None
    key = _desc_key(tx.description)
    rows = (await db.execute(select(BankTransaction.description, Expense).join(Expense, Expense.id == BankTransaction.expense_id)
                             .where(BankTransaction.vendor_id == tx.vendor_id, BankTransaction.status == "matched",
                                    BankTransaction.amount < 0).order_by(Expense.expense_date.desc()))).all()
    same = [e for d, e in rows if _desc_key(d) == key]
    if len(same) < 3 or len({(e.category_id, e.tax_mode, e.tax_code) for e in same}) != 1 or not same[0].category_id:
        return None
    e = same[0]
    return NewExpenseIn(vendor_id=tx.vendor_id, category_id=e.category_id, tax_mode=e.tax_mode, tax_code=e.tax_code,
                        description=(tx.description or "")[:255])


async def _expense_by_rule(db: AsyncSession, tx: BankTransaction) -> "NewExpenseIn | None":
    """TASK-042.19 (Philippe 2026-11-13 : « si c'est reconnu pourquoi il le laisse dans non classé » ; « s'il y a des
    taxes fais-les automatiques ») : retrait reconnu par une regle qui connait le fournisseur ET son compte de depense
    -> depense dans ce compte. Les taxes viennent des depenses deja enregistrees pour ce fournisseur (toutes, Zoho
    compris), seulement si elles ont TOUTES le meme code de taxes ; sinon (aucune ou melangees) : pas tout seul.
    Jamais pour un fournisseur qui a des factures fournisseurs (le retrait paie sans doute une facture), ni pour un
    fournisseur dont un retrait a deja ete autre chose qu'une depense (versement au gouvernement, paiement, salaire),
    ni pour un compte d'impot, de taxes, de RQAP ou de salaires (TASK-043 : ces versements ont leur propre chemin)."""
    from app.models.purchases import Bill, Expense, ExpenseCategory
    if not tx.vendor_id or tx.vendor_source != "rule" or bm.generic_transfer(tx):
        return None
    rule = (await db.execute(select(BankPayeeRule).where(BankPayeeRule.payee_key == bm.payee_key(tx.payee or tx.description),
                                                         BankPayeeRule.vendor_id == tx.vendor_id))).scalar_one_or_none()
    if not rule or not rule.category_id:
        return None
    cat = await db.get(ExpenseCategory, rule.category_id)
    if not cat or re.search(r"imp[oô]t|taxe|rqap|salaire|r[ée]mun[ée]ration|retenue|das\b", cat.name, re.I):
        return None
    if (await db.execute(select(Bill.id).where(Bill.vendor_id == tx.vendor_id).limit(1))).first():
        return None
    past = (await db.execute(select(BankTransaction.expense_id).where(
        BankTransaction.vendor_id == tx.vendor_id, BankTransaction.amount < 0, BankTransaction.status == "matched",
        BankTransaction.id != tx.id))).scalars().all()
    if not past or any(e is None for e in past):
        return None
    codes = set((await db.execute(select(Expense.tax_code).where(Expense.vendor_id == tx.vendor_id))).scalars().all())
    if len(codes) != 1:
        return None
    return NewExpenseIn(vendor_id=tx.vendor_id, category_id=rule.category_id, tax_mode="inclusive", tax_code=codes.pop(),
                        description=(tx.description or "")[:255])


async def _auto_associate(db: AsyncSession, tx_ids: list) -> int:
    """Associe les depots dont la suggestion est unique et exacte (compagnie reconnue par une regle
    ou attribuee, ET un seul paiement en attente ou une seule facture ouverte au solde exact).
    Rien d'approximatif, rien venant de l'IA ; chaque association reste annulable."""
    n = 0
    for tid in tx_ids:
        tx = await db.get(BankTransaction, tid)
        if not tx or tx.status != "unclassified":
            continue
        if tx.amount < 0:
            from app.core import card_account          # TASK-044.10 : remboursement de la carte de credit
            card = await card_account.card_for_withdrawal(db, tx)
            if card:
                await card_account.link_repayment(db, tx, card)
                tx.auto_matched = True
                await db.commit()
                n += 1
                continue
            gov = await bm.best_government(db, tx)        # versement TPS/TVQ a Revenu Quebec (2026-11-05)
            if gov:
                try:
                    await _create_government_payment(db, tx, GovernmentMatchIn(**gov), None)
                except HTTPException:
                    await db.rollback()
                    continue
                tx = await db.get(BankTransaction, tid)
                tx.auto_matched = True
                await db.commit()
                n += 1
                continue
            sug = await bm.best_exact_withdrawal(db, tx)
            body = _withdrawal_body(sug) if sug else None
            if not body:
                ex = await _expense_by_example(db, tx) or await _expense_by_rule(db, tx)
                body = WithdrawalMatchIn(new_expense=ex, remember_payee=False) if ex else None
            if not body:
                continue
            try:
                await match_withdrawal(tx.id, body, db)
            except HTTPException:
                await db.rollback()
                continue
            tx = await db.get(BankTransaction, tid)
            tx.auto_matched = True
            await db.commit()
            n += 1
            continue
        if tx.amount <= 0 or not tx.company_id:
            continue
        sug = await bm.best_exact(db, tx)
        if not sug:
            continue
        body = _match_body(sug)
        try:
            await match_transaction(tx.id, body, db)
        except HTTPException:
            await db.rollback()
            continue
        tx = await db.get(BankTransaction, tid)
        tx.auto_matched = True
        await db.commit()
        n += 1
    return n


async def _queue_for_ai(db: AsyncSession, tx_ids: list) -> int:
    """Depots encore non reconnus -> file de Zeko (services/bank_ai_poller.py)."""
    from app.core import zeko
    if not await zeko.enabled():
        return 0
    n = 0
    for tid in tx_ids:
        tx = await db.get(BankTransaction, tid)
        if tx and tx.status == "unclassified" and tx.amount > 0 and not tx.company_id and tx.ai_status is None:
            tx.ai_status = "pending"
            n += 1
    await db.commit()
    return n


@router.post("/accounts/{account_id}/auto-associate")
async def auto_associate_account(account_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """« Associer ce qui est sûr » sur toutes les lignes non classees du compte, puis confie a l'IA
    les depots encore non reconnus."""
    await _get_account(account_id, db)
    ids = list((await db.execute(select(BankTransaction.id).where(
        BankTransaction.account_id == account_id, BankTransaction.status == "unclassified"))).scalars().all())
    await bm.propose_vendors(db, ids)
    await db.commit()
    return {"auto_matched": await _auto_associate(db, ids), "sent_to_ai": await _queue_for_ai(db, ids)}


@router.get("/accounts/{account_id}/statements", response_model=list[StatementImportOut])
async def list_statements(account_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _get_account(account_id, db)
    result = await db.execute(
        select(BankStatementImport).where(BankStatementImport.account_id == account_id).order_by(BankStatementImport.created_at.desc())
    )
    return result.scalars().all()


@router.delete("/statements/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_statement(import_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Annule un import (mauvais fichier, mauvais compte) : retire ses lignes encore non traitees."""
    imp = await db.get(BankStatementImport, import_id)
    if not imp:
        raise HTTPException(status_code=404, detail="Import introuvable")
    treated = (await db.execute(
        select(func.count()).where(BankTransaction.import_id == imp.id, BankTransaction.status.not_in(["unclassified", "excluded"]))
    )).scalar() or 0
    if treated:
        raise HTTPException(status_code=400, detail=f"{treated} transaction(s) de ce relevé sont déjà traitées : impossible d'annuler l'import")
    await db.execute(delete(BankTransaction).where(BankTransaction.import_id == imp.id))
    stored = imp.stored_path
    await db.delete(imp)
    await db.commit()
    if stored:
        Path(stored).unlink(missing_ok=True)


# ── Transactions recues de la banque ─────────────────────────────────────────

@router.get("/accounts/{account_id}/transactions", response_model=list[TransactionOut])
async def list_transactions(account_id: uuid.UUID, status_filter: str = "unclassified", db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await _get_account(account_id, db)
    q = select(BankTransaction).where(BankTransaction.account_id == account_id)
    if status_filter != "all":
        q = q.where(BankTransaction.status == status_filter)
    txs = (await db.execute(q.order_by(BankTransaction.posted_date.desc(), BankTransaction.created_at.desc()))).scalars().all()
    # Liste rapide (Philippe, 2026-10-21 : « pourquoi la banque est si longue à loader ») : fiches montees en quelques
    # requetes groupees ; les suggestions viennent a part, seulement pour les lignes affichees (POST /transactions/suggestions)
    out = await _tx_out_bulk(txs, db)
    # Decompte de la file de l'IA (meme ordre que services/bank_ai_poller.py, tous comptes confondus)
    from app.services.bank_ai_poller import QUEUE_ORDER, SECONDS_PER_DEPOSIT
    queue = list((await db.execute(select(BankTransaction.id).where(BankTransaction.ai_status == "pending").order_by(*QUEUE_ORDER))).scalars().all())
    pos = {tid: k + 1 for k, tid in enumerate(queue)}
    for o in out:
        if o.id in pos:
            o.ai_queue_position, o.ai_eta_seconds = pos[o.id], pos[o.id] * SECONDS_PER_DEPOSIT
    return out


async def _tx_out_bulk(txs: list[BankTransaction], db: AsyncSession) -> list[TransactionOut]:
    """Meme contenu que _tx_out (sans les suggestions), mais charge en lot : ~10 requetes pour tout un compte au lieu
    de plusieurs par ligne (2 274 lignes : 9,8 s -> moins d'une seconde)."""
    from app.models.purchases import Expense, VendorPayment
    from app.models.tax import TaxPayment
    from app.core.government import KINDS

    def ids(attr):
        return {getattr(t, attr) for t in txs if getattr(t, attr)}
    comp_ids = ids("company_id") | ids("ai_company_id")
    companies = dict((await db.execute(select(Company.id, Company.name).where(Company.id.in_(comp_ids)))).all()) if comp_ids else {}
    pay_ids = ids("client_payment_id")
    numbers: dict = {}
    payments: dict = {}
    spread: dict = {}
    if pay_ids:
        for pid, num, iid in (await db.execute(select(PaymentAllocation.payment_id, Invoice.number, Invoice.id).join(Invoice, Invoice.id == PaymentAllocation.invoice_id)
                                               .where(PaymentAllocation.payment_id.in_(pay_ids)).order_by(Invoice.number))).all():
            numbers.setdefault(pid, []).append((num, iid))
        payments = {p.id: p for p in (await db.execute(select(ClientPayment).where(ClientPayment.id.in_(pay_ids)))).scalars().all()}
        spread = dict((await db.execute(select(PaymentAllocation.payment_id, func.sum(PaymentAllocation.amount_allocated))
                                        .where(PaymentAllocation.payment_id.in_(pay_ids)).group_by(PaymentAllocation.payment_id))).all())
    vendor_ids = ids("vendor_id")
    vendors = dict((await db.execute(select(Vendor.id, Vendor.name).where(Vendor.id.in_(vendor_ids)))).all()) if vendor_ids else {}
    exp_ids, tax_ids, vp_ids = ids("expense_id"), ids("tax_payment_id"), ids("vendor_payment_id")
    expenses = {e.id: e for e in (await db.execute(select(Expense).where(Expense.id.in_(exp_ids)))).scalars().all()} if exp_ids else {}
    taxes = {x.id: x for x in (await db.execute(select(TaxPayment).where(TaxPayment.id.in_(tax_ids)))).scalars().all()} if tax_ids else {}
    tax_lines: dict = {}                    # TASK-043.7 : toutes les periodes d'un retrait reparti
    if tax_ids:
        for x in (await db.execute(select(TaxPayment).where(TaxPayment.bank_transaction_id.in_([t.id for t in txs if t.tax_payment_id])))).scalars().all():
            tax_lines.setdefault(x.bank_transaction_id, []).append(x)
    tax_credits = await _gov_credits(db, [t.id for t in txs if t.tax_payment_id])      # TASK-043.8
    vpays = {x.id: x for x in (await db.execute(select(VendorPayment).where(VendorPayment.id.in_(vp_ids)))).scalars().all()} if vp_ids else {}
    vc_ids = ids("vendor_credit_id")
    vcreds = {x.id: x for x in (await db.execute(select(VendorCredit).where(VendorCredit.id.in_(vc_ids)))).scalars().all()} if vc_ids else {}

    # TASK-042.22 : depots de plusieurs clients -> noms des clients et factures de toutes les parts
    from app.models.bank_account import BankDepositSplit
    split_rows = (await db.execute(select(BankDepositSplit, Company.name).join(Company, Company.id == BankDepositSplit.company_id)
                                   .where(BankDepositSplit.bank_transaction_id.in_([t.id for t in txs])))).all() if txs else []
    splits: dict = {}
    for sp, cname in split_rows:
        splits.setdefault(sp.bank_transaction_id, []).append((sp, cname))
    split_inv: dict = {}
    if split_rows:
        for pid, num, iid in (await db.execute(select(PaymentAllocation.payment_id, Invoice.number, Invoice.id).join(Invoice, Invoice.id == PaymentAllocation.invoice_id)
                                               .where(PaymentAllocation.payment_id.in_([sp.client_payment_id for sp, _ in split_rows])))).all():
            split_inv.setdefault(pid, []).append((num, iid))
    from app.models.bank_account import ClientRefund
    refunded_tx = set((await db.execute(select(ClientRefund.bank_transaction_id).where(ClientRefund.bank_transaction_id.in_([t.id for t in txs if t.amount < 0])))).scalars().all()) if txs else set()
    out = []
    for t in txs:
        o = TransactionOut.model_validate(t)
        if t.company_id:
            o.company_name = companies.get(t.company_id)
        if t.id in splits:
            o.company_name = " + ".join(dict.fromkeys(c for _, c in splits[t.id]))
        if t.ai_company_id:
            o.ai_company_name = companies.get(t.ai_company_id)
        if t.client_payment_id:
            o.invoice_numbers = [n for n, _ in numbers.get(t.client_payment_id, [])]
            o.invoices = [{"id": str(i), "number": n} for n, i in numbers.get(t.client_payment_id, [])]
        if t.id in splits:
            parts = [x for sp, _ in splits[t.id] for x in split_inv.get(sp.client_payment_id, [])]
            o.invoice_numbers = [n for n, _ in parts]
            o.invoices = [{"id": str(i), "number": n} for n, i in parts]
            cp = payments.get(t.client_payment_id)
            if cp and cp.lost_invoice:
                o.lost_invoice, o.lost_invoice_number = True, cp.lost_invoice_number
            else:
                o.credit_left = float(Decimal(cp.amount) - Decimal(spread.get(t.client_payment_id) or 0)) if cp else 0
        if t.vendor_id:
            o.vendor_name = vendors.get(t.vendor_id)
        if t.expense_id:
            e = expenses.get(t.expense_id)
            if e:
                o.withdrawal_label = "Dépense" + (f" — {e.category.name}" if e.category else "") + (f" · {e.vendor.name}" if e.vendor else "")
        elif t.tax_payment_id:
            tp = taxes.get(t.tax_payment_id)
            if tp:
                o.withdrawal_label = _gov_label(tax_lines.get(t.id) or [tp], tax_credits.get(t.id))
        elif t.vendor_payment_id:
            p = vpays.get(t.vendor_payment_id)
            if p:
                o.withdrawal_label = "Paiement fournisseur — " + (p.vendor.name if p.vendor else (p.payee_label or ""))
        elif t.vendor_credit_id:
            c = vcreds.get(t.vendor_credit_id)
            if c:
                o.withdrawal_label = _refund_label(c)
        elif t.card_account_id:
            o.withdrawal_label = await _card_label(db, t)
        elif t.amount < 0 and t.status == "matched" and t.company_id and t.id in refunded_tx:     # TASK-042.23
            o.withdrawal_label = f"Remboursement au client — {companies.get(t.company_id) or ''}"
        out.append(o)
    return out


class SuggestionsIn(BaseModel):
    ids: list[uuid.UUID]


@router.post("/transactions/suggestions")
async def transactions_suggestions(payload: SuggestionsIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Suggestions sures pour les lignes affichees seulement (une page de 25), au lieu de toute la liste."""
    out = {}
    for tid in payload.ids[:300]:
        t = await db.get(BankTransaction, tid)
        if not t or t.status != "unclassified":
            continue
        if t.amount < 0:
            out[str(t.id)] = await bm.best_exact_withdrawal(db, t)
        elif t.company_id:
            out[str(t.id)] = await bm.best_exact(db, t)
    return out


async def _tx_out(t: BankTransaction, db: AsyncSession, with_suggestion: bool = True) -> TransactionOut:
    out = TransactionOut.model_validate(t)
    if t.company_id:
        out.company_name = (await db.get(Company, t.company_id)).name
    if t.client_payment_id and not t.company_id:   # TASK-042.22 : depot de plusieurs clients
        from app.models.bank_account import BankDepositSplit
        rows = (await db.execute(select(Company.name, BankDepositSplit.client_payment_id).join(BankDepositSplit, BankDepositSplit.company_id == Company.id)
                                 .where(BankDepositSplit.bank_transaction_id == t.id))).all()
        if rows:
            out.company_name = " + ".join(dict.fromkeys(n for n, _ in rows))
    if t.ai_company_id:
        c = await db.get(Company, t.ai_company_id)
        out.ai_company_name = c.name if c else None
    if t.client_payment_id:
        refs = (await db.execute(
            select(Invoice.number, Invoice.id).join(PaymentAllocation, PaymentAllocation.invoice_id == Invoice.id)
            .where(PaymentAllocation.payment_id == t.client_payment_id).order_by(Invoice.number)
        )).all()
        out.invoice_numbers = [n for n, _ in refs]
        out.invoices = [{"id": str(i), "number": n} for n, i in refs]
        cp = await db.get(ClientPayment, t.client_payment_id)
        spread = (await db.execute(select(func.sum(PaymentAllocation.amount_allocated))
                                   .where(PaymentAllocation.payment_id == t.client_payment_id))).scalar() or 0
        if cp and cp.lost_invoice:          # TASK-005.24 : paie une facture hors ERPCRM, jamais du credit
            out.lost_invoice, out.lost_invoice_number = True, cp.lost_invoice_number
        else:
            out.credit_left = float(Decimal(cp.amount) - Decimal(spread)) if cp else 0
    if with_suggestion and t.status == "unclassified" and t.company_id:
        out.suggestion = await bm.best_exact(db, t)
    if t.vendor_id:
        v = (await db.execute(select(Vendor).where(Vendor.id == t.vendor_id).execution_options(populate_existing=True))).scalar_one_or_none()
        out.vendor_name = v.name if v else None
    if t.expense_id:
        from app.models.purchases import Expense
        e = (await db.execute(select(Expense).where(Expense.id == t.expense_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if e:
            out.withdrawal_label = "Dépense" + (f" — {e.category.name}" if e.category else "") + (f" · {e.vendor.name}" if e.vendor else "")
    elif t.tax_payment_id:
        from app.models.tax import TaxPayment
        from app.core.government import KINDS
        tp = await db.get(TaxPayment, t.tax_payment_id)
        if tp:
            out.withdrawal_label = _gov_label(await _gov_lines(db, t, tp), (await _gov_credits(db, [t.id])).get(t.id))
    elif t.vendor_payment_id:
        from app.models.purchases import VendorPayment
        p = (await db.execute(select(VendorPayment).where(VendorPayment.id == t.vendor_payment_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if p:
            out.withdrawal_label = "Paiement fournisseur — " + (p.vendor.name if p.vendor else (p.payee_label or ""))
    elif t.vendor_credit_id:
        from app.models.purchases import VendorCredit
        c = (await db.execute(select(VendorCredit).where(VendorCredit.id == t.vendor_credit_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if c:
            out.withdrawal_label = _refund_label(c)
    elif t.card_account_id:
        out.withdrawal_label = await _card_label(db, t)
    elif t.amount < 0 and t.status == "matched" and t.company_id:     # TASK-042.23 : remboursement au client
        from app.models.bank_account import ClientRefund
        if (await db.execute(select(ClientRefund.id).where(ClientRefund.bank_transaction_id == t.id))).first():
            out.withdrawal_label = f"Remboursement au client — {out.company_name or ''}"
    if with_suggestion and t.status == "unclassified" and t.amount < 0:
        out.suggestion = await bm.best_exact_withdrawal(db, t)
    return out


async def _card_label(db: AsyncSession, t: BankTransaction) -> str:
    """TASK-044.10 : « Remboursement de Mastercard World Elite ****3364 — 13 achats »."""
    from app.models.bank_account import CardRepaymentAllocation
    card = await db.get(BankAccount, t.card_account_id)
    n = (await db.execute(select(func.count()).select_from(CardRepaymentAllocation)
                          .where(CardRepaymentAllocation.bank_transaction_id == t.id))).scalar_one()
    if card and card.account_type == "reimbursement":       # 2026-11-14 : « Remboursement à Philippe — 26 dépenses »
        return f"{card.name} — remboursement de {n} dépense{'s' if n > 1 else ''}"
    return f"Remboursement de {card.name if card else 'la carte'} — {n} achat{'s' if n > 1 else ''}"


async def _get_tx(tx_id: uuid.UUID, db: AsyncSession) -> BankTransaction:
    tx = await db.get(BankTransaction, tx_id)
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction introuvable")
    return tx


async def rule_forget_client(db: AsyncSession, rule: BankPayeeRule) -> None:
    """Retire le client d'une regle (le fournisseur et la categorie des retraits restent) ; les depots non classes
    qu'elle reconnaissait redeviennent sans client (2026-10-22 : « ELAVON MRCH SVC -> HB Architectes » etait faux)."""
    old = rule.company_id
    if rule.vendor_id or rule.category_id:
        rule.company_id = None
    else:
        await db.delete(rule)
    if old:
        for t in (await db.execute(select(BankTransaction).where(
                BankTransaction.status == "unclassified", BankTransaction.company_source == "rule",
                BankTransaction.company_id == old))).scalars().all():
            if bm.payee_key(t.payee) == rule.payee_key:
                t.company_id, t.company_source = None, None


async def rule_delete(db: AsyncSession, rule: BankPayeeRule) -> None:
    """Supprime la regle ; les lignes non classees reconnues par elle redeviennent sans compagnie / sans fournisseur."""
    for t in (await db.execute(select(BankTransaction).where(
        BankTransaction.status == "unclassified", BankTransaction.company_source == "rule"))).scalars().all():
        if bm.payee_key(t.payee) == rule.payee_key:
            t.company_id, t.company_source = None, None
    for t in (await db.execute(select(BankTransaction).where(   # retraits reconnus par elle : redeviennent sans fournisseur
            BankTransaction.status == "unclassified", BankTransaction.vendor_source == "rule"))).scalars().all():
        if bm.payee_key(t.payee or t.description) == rule.payee_key:
            t.vendor_id, t.vendor_source = None, None
    await db.delete(rule)


async def _forget_company_rule(db: AsyncSession, payee: str, company_id: uuid.UUID) -> None:
    """Desassociation par erreur (Philippe, 2026-10-21) : la regle « beneficiaire -> ce client » est oubliee (le fournisseur
    retenu pour les retraits du meme beneficiaire reste), et les autres depots reconnus par elle redeviennent sans client."""
    rule = (await db.execute(select(BankPayeeRule).where(BankPayeeRule.payee_key == bm.payee_key(payee)))).scalar_one_or_none()
    if rule and rule.company_id == company_id:
        await rule_forget_client(db, rule)


async def _remember(db: AsyncSession, payee: str | None, company_id: uuid.UUID) -> None:
    """Mode 3 : cree ou met a jour la regle beneficiaire -> compagnie, puis l'applique."""
    key = bm.payee_key(payee)
    if not key or bm.card_processor(payee):     # 2026-11-13 : Elavon, GBL… versent les cartes de tous les clients
        return
    rule = (await db.execute(select(BankPayeeRule).where(BankPayeeRule.payee_key == key))).scalar_one_or_none()
    if rule and rule.company_id is None:
        rule.company_id = company_id        # meme beneficiaire deja connu comme fournisseur (retraits)
    elif rule:
        if rule.company_id != company_id:
            rule.company_id = company_id
            # Les lignes deja reconnues par l'ancienne regle suivent la nouvelle compagnie
            for t in (await db.execute(select(BankTransaction).where(
                BankTransaction.status == "unclassified", BankTransaction.company_source == "rule"))).scalars().all():
                if bm.payee_key(t.payee) == key:
                    t.company_id = company_id
    else:
        db.add(BankPayeeRule(payee_key=key, payee_label=payee.strip(), company_id=company_id))
    await db.flush()
    await bm.apply_rules(db, only_key=key)


# ── Attribution (3 modes) ────────────────────────────────────────────────────

@router.get("/transactions/{tx_id}/period-plan")
async def tx_period_plan(tx_id: uuid.UUID, company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-042.21 : proposition de la fenetre manuelle pour la compagnie choisie (meme regle que l'association
    automatique, regle de la periode) ; rien n'est enregistre. ambiguous = plusieurs comptes exacts : a choisir."""
    tx = await _get_tx(tx_id, db)
    if tx.amount <= 0:
        raise HTTPException(status_code=400, detail="Seulement pour un dépôt")
    plan = await bm.period_plan(db, tx, company_id)
    return {"ambiguous": True} if plan is None else plan


@router.get("/transactions/{tx_id}/suggestions")
async def tx_suggestions(tx_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Mode 1 : paiements a lier, factures probables, combinaisons de factures."""
    tx = await _get_tx(tx_id, db)
    out = await bm.suggestions(db, tx)
    out["method_code"] = bm.guess_method(tx.description)
    return out


@router.get("/companies/{company_id}/invoices")
async def company_invoices(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Mode 2 : toutes les factures emises de la compagnie, avec paye / solde (les plus recentes d'abord)."""
    comp = await db.get(Company, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    from app.core.company_tree import family_ids
    fam = await family_ids(db, company_id)            # TASK-002.4 : avec les factures de ses succursales
    names = dict((await db.execute(select(Company.id, Company.name).where(Company.id.in_(fam)))).all())
    invs = (await db.execute(
        select(Invoice).where(Invoice.company_id.in_(fam), Invoice.status.not_in(["brouillon", "annulee"]))
        .order_by(Invoice.issue_date.desc(), Invoice.number.desc())
    )).scalars().all()
    paid = await bm.invoice_balances(db, [i.id for i in invs])
    return [bm.invoice_dict(i, paid.get(i.id) or Decimal("0"), names.get(i.company_id, comp.name)) for i in invs]


@router.post("/transactions/{tx_id}/match", response_model=TransactionOut)
async def match_transaction(tx_id: uuid.UUID, payload: MatchIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Associe un depot : lie un encaissement existant (le confirme s'il etait en attente)
    ou cree un encaissement confirme reparti sur les factures choisies."""
    tx = await _get_tx(tx_id, db)
    if tx.status != "unclassified":
        raise HTTPException(status_code=400, detail="Transaction déjà traitée")
    if tx.amount <= 0:
        raise HTTPException(status_code=400, detail="Seuls les dépôts s'associent à des paiements clients")

    if payload.client_payment_id:
        cp = await db.get(ClientPayment, payload.client_payment_id)
        if not cp:
            raise HTTPException(status_code=404, detail="Paiement introuvable")
        if cp.method_code == "troc":
            raise HTTPException(status_code=400, detail="Un paiement par échange (troc) n'entre pas à la banque")
        if cp.id in await bm.linked_payment_ids(db):
            raise HTTPException(status_code=400, detail="Ce paiement est déjà associé à une autre transaction bancaire")
        if cp.amount != tx.amount:
            raise HTTPException(status_code=400, detail="Le montant du paiement ne correspond pas au dépôt")
        if cp.status != "confirmed":
            cp.status = "confirmed"
            cp.received_at = tx.posted_date
            await db.flush()
            for iid in (await db.execute(select(PaymentAllocation.invoice_id).where(PaymentAllocation.payment_id == cp.id))).scalars().all():
                await _recalculate_invoice_status(iid, db)
        tx.client_payment_id, tx.payment_created, company_id = cp.id, False, cp.company_id
    else:
        if not payload.allocations and not payload.company_id:
            raise HTTPException(status_code=400, detail="Choisissez au moins une facture")
        total = sum((Decimal(str(a.amount)) for a in payload.allocations), Decimal("0"))
        if any(a.amount <= 0 for a in payload.allocations) or total > Decimal(tx.amount):
            raise HTTPException(status_code=400, detail="Montants invalides : la répartition dépasse le dépôt")
        invs = [await db.get(Invoice, a.invoice_id) for a in payload.allocations]
        if any(i is None for i in invs):
            raise HTTPException(status_code=404, detail="Facture introuvable")
        # TASK-002.4 : le depot d'une maison mere peut payer les factures de ses succursales (paiement a son nom)
        from app.core.company_tree import payer_for
        inv_companies = {i.company_id for i in invs}
        company_id = await payer_for(db, inv_companies, payload.company_id) if inv_companies else payload.company_id
        if not company_id:
            raise HTTPException(status_code=400, detail="Les factures doivent être celles d'une même compagnie ou de ses succursales")
        if any(i.status in ("brouillon", "annulee") for i in invs):
            raise HTTPException(status_code=400, detail="Impossible d'associer un brouillon ou une facture annulée")
        if not await db.get(Company, company_id):
            raise HTTPException(status_code=404, detail="Compagnie introuvable")
        code = payload.method_code or bm.guess_method(tx.description)
        method = (await db.execute(select(PaymentMethod).where(PaymentMethod.code == code))).scalar_one_or_none()
        if not method:
            raise HTTPException(status_code=400, detail="Mode de paiement inconnu")
        # TASK-042.17 (Philippe 2026-11-05) : le depot paie une facture que le credit du client avait payee -> la part du
        # credit est retiree et redevient disponible (meme encaissement, aucun nouveau paiement)
        from app.core import client_credit
        released = [inv for inv in invs if await client_credit.release(db, inv.id) > 0]
        cp = ClientPayment(
            company_id=company_id, status="confirmed", source="bank_import",
            method_code=method.code, method_name=method.name, amount=Decimal(tx.amount),
            received_at=tx.posted_date,
            notes=f"Dépôt bancaire du {tx.posted_date} : {tx.description}" + (f" — {tx.payee}" if tx.payee else ""),
        )
        db.add(cp)
        await db.flush()
        for a, inv in zip(payload.allocations, invs):
            db.add(PaymentAllocation(payment_id=cp.id, invoice_id=inv.id, amount_allocated=Decimal(str(a.amount))))
        await db.flush()
        for inv in invs:
            await _recalculate_invoice_status(inv.id, db)
        for inv in released:                # ce que le depot ne couvre pas, le credit le reprend (filet)
            await client_credit.pay_invoice(db, inv)
        tx.client_payment_id, tx.payment_created = cp.id, True

    tx.status, tx.matched_at = "matched", datetime.now(timezone.utc)
    tx.company_id, tx.company_source = company_id, "manual"
    if payload.remember_payee and tx.payee:
        await _remember(db, tx.payee, company_id)
    await db.commit()
    return await _tx_out(tx, db, with_suggestion=False)


class SplitPartIn(BaseModel):
    company_id: uuid.UUID
    amount: float
    allocations: list[AllocIn] | None = None    # vide = regle de la periode pour ce client et ce montant
    proof: str | None = None                    # recu de carte, historique de paiement, a la main


class SplitIn(BaseModel):
    parts: list[SplitPartIn]
    method_code: str | None = None


async def create_split(db: AsyncSession, tx: BankTransaction, parts: list[SplitPartIn], method_code: str | None) -> None:
    """TASK-042.22 : un depot reparti entre plusieurs clients ; chaque part = un encaissement de ce client, reparti par les
    factures donnees (recu) ou par la regle de la periode ; ce qui reste d'une part = credit de ce client."""
    from types import SimpleNamespace
    from app.models.bank_account import BankDepositSplit
    from app.core.company_tree import family_ids
    from app.core import client_credit
    if tx.status != "unclassified" or tx.amount <= 0:
        raise HTTPException(status_code=400, detail="Seul un dépôt non classé se répartit entre plusieurs clients")
    D2 = lambda v: Decimal(str(v)).quantize(Decimal("0.01"))
    if not parts or any(D2(p.amount) <= 0 for p in parts) or sum(D2(p.amount) for p in parts) != Decimal(tx.amount):
        raise HTTPException(status_code=400, detail=f"Les parts doivent faire exactement le dépôt ({tx.amount} $)")
    code = method_code or bm.guess_method(tx.description)
    method = (await db.execute(select(PaymentMethod).where(PaymentMethod.code == code))).scalar_one_or_none()
    if not method:
        raise HTTPException(status_code=400, detail="Mode de paiement inconnu")
    plans = []
    for p in parts:
        comp = await db.get(Company, p.company_id)
        if not comp:
            raise HTTPException(status_code=404, detail="Compagnie introuvable")
        amt = D2(p.amount)
        if p.allocations:
            allocs = [(a.invoice_id, D2(a.amount)) for a in p.allocations if a.amount > 0]
        else:
            plan = await bm.period_plan(db, SimpleNamespace(amount=amt, posted_date=tx.posted_date, company_id=p.company_id), p.company_id)
            if plan is None:
                raise HTTPException(status_code=400, detail=f"{comp.name} : plusieurs combinaisons de factures possibles, coche les factures payées")
            allocs = [(uuid.UUID(a["invoice_id"]), D2(a["amount"])) for a in plan["allocations"]]
        if sum(v for _, v in allocs) > amt:
            raise HTTPException(status_code=400, detail=f"{comp.name} : la répartition dépasse sa part")
        fam = set(await family_ids(db, p.company_id))
        invs = [await db.get(Invoice, i) for i, _ in allocs]
        if any(i is None or i.company_id not in fam or i.status in ("brouillon", "annulee") for i in invs):
            raise HTTPException(status_code=400, detail=f"{comp.name} : facture invalide pour ce client")
        plans.append((p, comp, amt, allocs, invs))
    first = None
    for p, comp, amt, allocs, invs in plans:
        released = [inv for inv in invs if await client_credit.release(db, inv.id) > 0]
        cp = ClientPayment(company_id=comp.id, status="confirmed", source="bank_import", method_code=method.code, method_name=method.name,
                           amount=amt, received_at=tx.posted_date,
                           notes=f"Part de {amt} $ du dépôt bancaire du {tx.posted_date} ({tx.amount} $) : {tx.description}"
                                 + (f" — {tx.payee}" if tx.payee else "") + (f" — preuve : {p.proof}" if p.proof else ""))
        db.add(cp)
        await db.flush()
        for (iid, v), inv in zip(allocs, invs):
            db.add(PaymentAllocation(payment_id=cp.id, invoice_id=iid, amount_allocated=v))
        db.add(BankDepositSplit(bank_transaction_id=tx.id, client_payment_id=cp.id, company_id=comp.id, amount=amt, proof=p.proof))
        await db.flush()
        for inv in invs:
            await _recalculate_invoice_status(inv.id, db)
        for inv in released:
            await client_credit.pay_invoice(db, inv)
        first = first or cp
    tx.client_payment_id, tx.payment_created = first.id, True
    tx.status, tx.matched_at = "matched", datetime.now(timezone.utc)
    tx.company_id, tx.company_source = (plans[0][1].id, "manual") if len({x[1].id for x in plans}) == 1 else (None, None)
    await db.commit()


@router.post("/transactions/{tx_id}/match-split", response_model=TransactionOut)
async def match_split(tx_id: uuid.UUID, payload: SplitIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-042.22 : depot reparti entre plusieurs clients (lot de cartes de credit…)."""
    tx = await _get_tx(tx_id, db)
    await create_split(db, tx, payload.parts, payload.method_code)
    return await _tx_out(tx, db, with_suggestion=False)


@router.get("/transactions/{tx_id}/split-plan")
async def split_plan(tx_id: uuid.UUID, company_id: uuid.UUID, amount: float, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Proposition pour une part (regle de la periode) : rien n'est enregistre."""
    from types import SimpleNamespace
    tx = await _get_tx(tx_id, db)
    plan = await bm.period_plan(db, SimpleNamespace(amount=Decimal(str(amount)).quantize(Decimal("0.01")), posted_date=tx.posted_date,
                                                    company_id=company_id), company_id)
    return {"ambiguous": True} if plan is None else plan


class ClientRefundIn(BaseModel):
    company_id: uuid.UUID


async def _refundable(db: AsyncSession, company_id) -> dict:
    """Ce qu'on peut rembourser a un client : ses avoirs non appliques (reste) et son credit (argent recu en trop)."""
    from app.core import client_credit
    from app.api.v1.endpoints.payments import _credit_summary
    avoirs = []
    for c in (await db.execute(select(Invoice).where(Invoice.company_id == company_id, Invoice.credit_of_id.is_not(None),
                                                     Invoice.status.not_in(["brouillon", "annulee"])).order_by(Invoice.issue_date))).scalars().all():
        sm = await _credit_summary(db, c)
        if sm["remaining"] > 0.004:
            avoirs.append({"id": str(c.id), "number": c.number, "date": c.issue_date, "remaining": sm["remaining"]})
    credits = await client_credit.credits(db, company_id)
    return {"avoirs": avoirs, "credit": float(sum((left for _cp, left in credits), Decimal("0"))),
            "credits": [(cp, left) for cp, left in credits]}


@router.get("/companies/{company_id}/refundable")
async def company_refundable(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-042.23 : avoirs non appliques et credit d'un client, remboursables par un retrait."""
    r = await _refundable(db, company_id)
    return {"avoirs": r["avoirs"], "credit": r["credit"], "total": round(r["credit"] + sum(a["remaining"] for a in r["avoirs"]), 2)}


@router.post("/transactions/{tx_id}/client-refund", response_model=TransactionOut)
async def match_client_refund(tx_id: uuid.UUID, p: ClientRefundIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-042.23 (Philippe 2026-11-14) : un retrait rembourse un client -- d'abord ses avoirs non appliques (plus vieux
    d'abord), puis son credit (argent recu en trop, plus vieux d'abord). Refuse au-dela de ce qui est remboursable."""
    from app.models.bank_account import ClientRefund
    from app.api.v1.endpoints.payments import recalc_credit_status
    tx = await _get_tx(tx_id, db)
    if tx.status != "unclassified" or tx.amount >= 0:
        raise HTTPException(status_code=400, detail="Seul un retrait non classé peut rembourser un client")
    comp = await db.get(Company, p.company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    r = await _refundable(db, p.company_id)
    left = -Decimal(tx.amount)
    avail = Decimal(str(r["credit"])) + sum((Decimal(str(a["remaining"])) for a in r["avoirs"]), Decimal("0"))
    if left > avail + Decimal("0.004"):
        raise HTTPException(status_code=400, detail=f"{comp.name} n'a que {avail} $ à rembourser (avoirs et crédit), pas {left} $")
    touched = []
    for a in r["avoirs"]:
        if left <= 0:
            break
        take = min(left, Decimal(str(a["remaining"])))
        db.add(ClientRefund(bank_transaction_id=tx.id, company_id=comp.id, credit_invoice_id=uuid.UUID(a["id"]), amount=take))
        touched.append(uuid.UUID(a["id"]))
        left -= take
    for cp, c_left in r["credits"]:
        if left <= 0:
            break
        take = min(left, c_left)
        db.add(ClientRefund(bank_transaction_id=tx.id, company_id=comp.id, client_payment_id=cp.id, amount=take))
        left -= take
    tx.status, tx.matched_at, tx.payment_created = "matched", datetime.now(timezone.utc), True
    tx.company_id, tx.company_source = comp.id, "manual"
    await db.flush()
    for c in touched:
        await recalc_credit_status(c, db)
    await db.commit()
    return await _tx_out(tx, db, with_suggestion=False)


class LostInvoiceIn(BaseModel):
    company_id: uuid.UUID
    invoice_number: str | None = None
    note: str | None = None


LOST_NOTE = "Paiement d'une facture de l'ancien logiciel dont le document n'a pas été conservé"


@router.post("/transactions/{tx_id}/lost-invoice", response_model=TransactionOut)
async def match_lost_invoice(tx_id: uuid.UUID, payload: LostInvoiceIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-005.24 : le depot paie une facture de l'ancien logiciel dont le document est perdu (Philippe, 2026-10-15 :
    « dans le portail client avec facture perdue pour ceux qu'on connaît… sans exclure »). Encaissement confirme du
    client, relie au depot, sans repartition : jamais du credit, aucun effet sur ventes/taxes. « Annuler » le retire."""
    tx = await _get_tx(tx_id, db)
    if tx.status != "unclassified":
        raise HTTPException(status_code=400, detail="Transaction déjà traitée")
    if tx.amount <= 0:
        raise HTTPException(status_code=400, detail="Seuls les dépôts paient une facture")
    if not await db.get(Company, payload.company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    code = "cheque" if "depot mobile" in bm.payee_key(tx.description) else bm.guess_method(tx.description)
    method = (await db.execute(select(PaymentMethod).where(PaymentMethod.code == code))).scalar_one_or_none()
    if not method:
        raise HTTPException(status_code=400, detail="Mode de paiement inconnu")
    num = (payload.invoice_number or "").strip().lstrip("#") or None
    cp = ClientPayment(company_id=payload.company_id, status="confirmed", source="bank_import", method_code=method.code,
                       method_name=method.name, amount=Decimal(tx.amount), received_at=tx.posted_date,
                       lost_invoice=True, lost_invoice_number=num,
                       notes=(payload.note or "").strip() or f"{LOST_NOTE} — dépôt du {tx.posted_date} : {tx.description}"
                             + (f" — {tx.payee}" if tx.payee else ""))
    db.add(cp)
    await db.flush()
    tx.client_payment_id, tx.payment_created = cp.id, True
    tx.status, tx.matched_at = "matched", datetime.now(timezone.utc)
    tx.company_id, tx.company_source = payload.company_id, "manual"
    await db.commit()
    return await _tx_out(tx, db, with_suggestion=False)


@router.post("/transactions/{tx_id}/unmatch", response_model=TransactionOut)
async def unmatch_transaction(tx_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Annule une association : supprime l'encaissement s'il a ete cree par l'association,
    sinon le delie (un paiement declare au portail redevient en attente)."""
    tx = await _get_tx(tx_id, db)
    if tx.status == "matched" and tx.tax_payment_id:
        from app.models.tax import TaxPayment
        # TASK-043.7 : un retrait reparti sur plusieurs periodes = plusieurs versements, tous defaits
        tps = (await db.execute(select(TaxPayment).where(or_(TaxPayment.id == tx.tax_payment_id,
                                                             TaxPayment.bank_transaction_id == tx.id)))).scalars().all()
        await _drop_gov_credits(db, tx)         # TASK-043.8 : refuse si le credit cree ici est deja utilise
        tx.tax_payment_id = None
        for tp in tps:
            await db.delete(tp)
        tx.status, tx.matched_at, tx.payment_created, tx.auto_matched = "unclassified", None, False, False
        await db.commit()
        from app.api.v1.endpoints.taxes import undeclare_from_payment
        for tp in sorted(tps, key=lambda x: x.period_end, reverse=True):
            await undeclare_from_payment(db, tp.id)
        return await _tx_out(tx, db)
    if tx.status == "matched" and tx.card_account_id:      # TASK-044.10 : remboursement de carte
        from app.core import card_account
        await card_account.unlink_repayment(db, tx)
        tx.status, tx.matched_at, tx.payment_created, tx.auto_matched = "unclassified", None, False, False
        await db.commit()
        return await _tx_out(tx, db)
    from app.models.bank_account import ClientRefund
    refs = (await db.execute(select(ClientRefund).where(ClientRefund.bank_transaction_id == tx.id))).scalars().all()
    if tx.status == "matched" and refs:           # TASK-042.23 : remboursement au client annule (credit ou avoir rendu)
        cns = {x.credit_invoice_id for x in refs if x.credit_invoice_id}
        for x in refs:
            await db.delete(x)
        tx.status, tx.matched_at, tx.payment_created, tx.auto_matched = "unclassified", None, False, False
        await db.flush()
        from app.api.v1.endpoints.payments import recalc_credit_status
        for c in cns:
            await recalc_credit_status(c, db)
        await db.commit()
        return await _tx_out(tx, db)
    if tx.status == "matched" and (tx.expense_id or tx.vendor_payment_id or tx.vendor_credit_id):
        return await _unmatch_withdrawal(tx, db)
    if tx.status != "matched" or not tx.client_payment_id:
        raise HTTPException(status_code=400, detail="Transaction non associée")
    from app.models.bank_account import BankDepositSplit
    splits = (await db.execute(select(BankDepositSplit).where(BankDepositSplit.bank_transaction_id == tx.id))).scalars().all()
    if splits:                                  # TASK-042.22 : depot de plusieurs clients -> toutes les parts retirees
        pids = [x.client_payment_id for x in splits]
        invoice_ids = list((await db.execute(select(PaymentAllocation.invoice_id).where(PaymentAllocation.payment_id.in_(pids)))).scalars().all())
        tx.client_payment_id, tx.status, tx.matched_at, tx.payment_created, tx.auto_matched = None, "unclassified", None, False, False
        for x in splits:
            await db.delete(x)
        await db.flush()
        for pid in pids:
            cp = await db.get(ClientPayment, pid)
            if cp:
                await db.delete(cp)
        await db.flush()
        for iid in set(invoice_ids):
            await _recalculate_invoice_status(iid, db)
        await db.commit()
        return await _tx_out(tx, db)
    cp = await db.get(ClientPayment, tx.client_payment_id)
    if cp and tx.payment_created:
        from app.models.client_payment import PaymentDocument
        if (await db.execute(select(func.count()).select_from(PaymentDocument).where(PaymentDocument.payment_id == cp.id))).scalar_one():
            # l'encaissement serait supprime avec son cheque numerise (TASK-005.24) -- on ne perd jamais une piece
            raise HTTPException(status_code=400, detail="Ce paiement a un chèque attaché : modifiez le paiement (client, facture) "
                                                        "ou retirez d'abord le chèque avant d'annuler l'association")
    invoice_ids = list((await db.execute(select(PaymentAllocation.invoice_id).where(PaymentAllocation.payment_id == cp.id))).scalars().all()) if cp else []
    tx.client_payment_id, tx.status, tx.matched_at = None, "unclassified", None
    if cp and tx.payment_created:
        await db.delete(cp)
    elif cp and cp.source in ("portal", "interac_email"):     # TASK-042.26 : l'avis Interac redevient en attente
        cp.status = "pending"
    tx.payment_created = False
    await db.flush()
    for iid in invoice_ids:
        await _recalculate_invoice_status(iid, db)
    await db.commit()
    return await _tx_out(tx, db)


@router.put("/transactions/{tx_id}/company", response_model=TransactionOut)
async def set_transaction_company(tx_id: uuid.UUID, payload: CompanyAssignIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Mode 3 : attribue le beneficiaire (ou la ligne) a une compagnie ; avec remember,
    toutes les lignes non classees de ce beneficiaire sont reconnues, et les prochaines aussi."""
    tx = await _get_tx(tx_id, db)
    if tx.status == "matched":
        raise HTTPException(status_code=400, detail="Annulez d'abord l'association")
    if payload.company_id and not await db.get(Company, payload.company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    old_company = tx.company_id
    if not payload.company_id and payload.forget and old_company and tx.payee:
        await _forget_company_rule(db, tx.payee, old_company)
    tx.company_id = payload.company_id
    tx.company_source = "manual" if payload.company_id else None
    if payload.restore_source is not None:      # annulation de la fenetre : source d'origine, proposition de l'IA rouverte
        tx.company_source = payload.restore_source or None
        if tx.ai_status == "accepted" and tx.ai_company_id != payload.company_id:
            tx.ai_status = "done"
    elif payload.company_id and tx.ai_company_id == payload.company_id:
        tx.ai_status = "accepted"
    if payload.company_id and payload.remember and tx.payee:
        await _remember(db, tx.payee, payload.company_id)
    await db.commit()
    if payload.company_id and payload.auto_match and tx.amount > 0 and tx.status == "unclassified":
        sug = await bm.best_exact(db, tx)
        if sug:
            try:
                await match_transaction(tx.id, _match_body(sug), db)
                tx = await _get_tx(tx_id, db)
                tx.auto_matched = True
                await db.commit()
            except HTTPException:
                await db.rollback()
                tx = await _get_tx(tx_id, db)
    return await _tx_out(tx, db)


@router.post("/transactions/bulk")
async def bulk_transactions(payload: BulkIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Actions groupees : exclure, restaurer, ou valider les suggestions sures (onglet Reconnu)."""
    if payload.action not in ("exclude", "restore", "validate"):
        raise HTTPException(status_code=400, detail="Action inconnue")
    done, skipped = 0, 0
    for tid in payload.ids:
        tx = await db.get(BankTransaction, tid)
        if not tx:
            skipped += 1
            continue
        if payload.action == "exclude" and tx.status == "unclassified":
            tx.status = "excluded"; done += 1
        elif payload.action == "restore" and tx.status == "excluded":
            tx.status = "unclassified"; done += 1
        elif payload.action == "validate" and tx.status == "unclassified":
            sug = await (bm.best_exact_withdrawal(db, tx) if tx.amount < 0 else bm.best_exact(db, tx))
            if not sug:
                skipped += 1
                continue
            await db.commit()
            if tx.amount < 0:
                await match_withdrawal(tx.id, _withdrawal_body(sug), db)
            else:
                await match_transaction(tx.id, _match_body(sug), db)
            done += 1
        else:
            skipped += 1
    await db.commit()
    return {"done": done, "skipped": skipped}


# ── Retraits (TASK-042.4) ────────────────────────────────────────────────────

class BillAllocIn(BaseModel):
    bill_id: uuid.UUID
    amount: float


class NewExpenseIn(BaseModel):
    vendor_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    line_class: str | None = None   # une des classes de ligne (Materiel taxable, Assurance...) -- TASK-044.1
    description: str | None = None
    tax_mode: str = "inclusive"     # le montant du releve contient deja les taxes
    tax_code: str = "tps_tvq"


class WithdrawalMatchIn(BaseModel):
    """Une seule option : lier une depense ou un paiement deja enregistre, payer des factures
    fournisseurs (cree le paiement), ou enregistrer une nouvelle depense."""
    expense_id: uuid.UUID | None = None
    vendor_payment_id: uuid.UUID | None = None
    bill_allocations: list[BillAllocIn] = []
    payee_label: str | None = None  # paiement groupe sans fournisseur unique (ex. carte de credit)
    new_expense: NewExpenseIn | None = None
    remember_payee: bool = True


class VendorAssignIn(BaseModel):
    vendor_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    remember: bool = True
    auto_match: bool = True
    restore_source: str | None = None   # 2026-11-13 : « Fermer » sans OK remet la transaction comme a l'ouverture


def _withdrawal_body(sug: dict) -> WithdrawalMatchIn:
    if sug["kind"] == "expense":
        return WithdrawalMatchIn(expense_id=sug["id"])
    if sug["kind"] == "vendor_payment":
        return WithdrawalMatchIn(vendor_payment_id=sug["id"])
    return WithdrawalMatchIn(bill_allocations=[BillAllocIn(**a) for a in sug["allocations"]],
                             remember_payee=not sug.get("by_amount"))


async def _remember_vendor(db: AsyncSession, payee: str | None, vendor_id: uuid.UUID, category_id: uuid.UUID | None) -> None:
    """Regle beneficiaire -> fournisseur (+ compte de depense habituel), appliquee aux autres retraits."""
    key = bm.payee_key(payee)
    if not key:
        return
    rule = (await db.execute(select(BankPayeeRule).where(BankPayeeRule.payee_key == key))).scalar_one_or_none()
    if rule:
        rule.vendor_id = vendor_id
        if category_id:
            rule.category_id = category_id
    else:
        db.add(BankPayeeRule(payee_key=key, payee_label=payee.strip(), vendor_id=vendor_id, category_id=category_id))
    await db.flush()
    for t in (await db.execute(select(BankTransaction).where(BankTransaction.amount < 0, BankTransaction.status == "unclassified"))).scalars().all():
        if bm.payee_key(t.payee or t.description) == key and t.vendor_source != "manual":
            t.vendor_id, t.vendor_source = vendor_id, "rule"


@router.post("/transactions/{tx_id}/match-withdrawal", response_model=TransactionOut)
async def match_withdrawal(tx_id: uuid.UUID, payload: WithdrawalMatchIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.purchases import Expense, VendorPayment, Vendor
    from app.api.v1.endpoints.purchases import ExpenseIn, VendorPaymentIn, AllocIn as BillAlloc, _apply_expense, _save_payment
    tx = await _get_tx(tx_id, db)
    if tx.status != "unclassified":
        raise HTTPException(status_code=400, detail="Transaction déjà traitée")
    if tx.amount >= 0:
        raise HTTPException(status_code=400, detail="Seuls les retraits se lient à une dépense ou à un paiement fournisseur")
    amount = -Decimal(tx.amount)
    options = sum(bool(x) for x in (payload.expense_id, payload.vendor_payment_id, payload.bill_allocations, payload.new_expense))
    if options != 1:
        raise HTTPException(status_code=400, detail="Choisissez une seule façon d'expliquer ce retrait")
    linked_e, linked_p = await bm.linked_withdrawal_ids(db)
    acc = await db.get(BankAccount, tx.account_id)
    vendor_id, category_id, created = tx.vendor_id, None, False

    if payload.expense_id:
        e = await db.get(Expense, payload.expense_id)
        if not e:
            raise HTTPException(status_code=404, detail="Dépense introuvable")
        if e.id in linked_e:
            raise HTTPException(status_code=400, detail="Cette dépense est déjà liée à une autre transaction bancaire")
        if e.total != amount:
            raise HTTPException(status_code=400, detail="Le montant de la dépense ne correspond pas au retrait")
        tx.expense_id, vendor_id, category_id = e.id, e.vendor_id or vendor_id, e.category_id
    elif payload.vendor_payment_id:
        p = await db.get(VendorPayment, payload.vendor_payment_id)
        if not p:
            raise HTTPException(status_code=404, detail="Paiement introuvable")
        if p.id in linked_p:
            raise HTTPException(status_code=400, detail="Ce paiement est déjà lié à une autre transaction bancaire")
        if p.amount != amount:
            raise HTTPException(status_code=400, detail="Le montant du paiement ne correspond pas au retrait")
        tx.vendor_payment_id, vendor_id = p.id, p.vendor_id or vendor_id
    elif payload.bill_allocations:
        from app.models.purchases import Bill
        bills = [await db.get(Bill, a.bill_id) for a in payload.bill_allocations]
        if any(b is None for b in bills):
            raise HTTPException(status_code=404, detail="Facture fournisseur introuvable")
        vendors = {b.vendor_id for b in bills}
        pay_vendor = vendors.pop() if len(vendors) == 1 else None
        label = payload.payee_label or (None if pay_vendor else (tx.payee or tx.description or "Paiement groupé"))
        vp = await _save_payment(db, VendorPaymentIn(
            payment_date=tx.posted_date, vendor_id=pay_vendor, payee_label=label, amount=float(amount), method="Banque",
            reference=tx.reference, bank_account_id=tx.account_id,
            notes=f"Retrait bancaire du {tx.posted_date} : {tx.description}" + (f" — {tx.payee}" if tx.payee else ""),
            allocations=[BillAlloc(bill_id=a.bill_id, amount=a.amount) for a in payload.bill_allocations]), None)
        vp = await db.get(VendorPayment, vp.id)
        vp.source = "bank_import"
        tx = await _get_tx(tx_id, db)
        tx.vendor_payment_id, vendor_id, created = vp.id, pay_vendor or vendor_id, True
    else:
        ne = payload.new_expense
        e = Expense(source="bank_import")
        _apply_expense(e, ExpenseIn(expense_date=tx.posted_date, vendor_id=ne.vendor_id or tx.vendor_id, category_id=ne.category_id,
                                    description=ne.description or tx.payee or tx.description, tax_mode=ne.tax_mode, tax_code=ne.tax_code,
                                    amount=float(amount), paid_through=acc.name if acc else None, bank_account_id=tx.account_id,
                                    reference=tx.reference))
        if e.total != amount:
            raise HTTPException(status_code=400, detail="Le montant « taxes incluses » doit égaler le retrait")
        if ne.line_class:
            from app.models.purchases import ExpenseLine, LINE_CLASSES
            if ne.line_class not in LINE_CLASSES:
                raise HTTPException(status_code=400, detail="Classe inconnue")
            e.lines = [ExpenseLine(line_class=ne.line_class, description=ne.description or tx.payee or tx.description,
                                   amount=amount, tax_code=ne.tax_code, category_id=ne.category_id, sort_order=0)]
        db.add(e)
        await db.flush()
        tx.expense_id, vendor_id, category_id, created = e.id, e.vendor_id, e.category_id, True

    tx.status, tx.matched_at, tx.payment_created = "matched", datetime.now(timezone.utc), created
    if vendor_id:
        # « match » = fournisseur venu de l'association : retire si on annule (un fournisseur choisi a la main reste)
        if tx.vendor_id != vendor_id or tx.vendor_source not in ("manual", "rule"):
            tx.vendor_id, tx.vendor_source = vendor_id, "match"
        if payload.remember_payee and (tx.payee or tx.description) and not bm.generic_transfer(tx):
            await _remember_vendor(db, tx.payee or tx.description, vendor_id, category_id)
    await db.commit()
    return await _tx_out(tx, db, with_suggestion=False)


class CardRepaymentIn(BaseModel):
    card_account_id: uuid.UUID


@router.post("/transactions/{tx_id}/card-repayment", response_model=TransactionOut)
async def match_card_repayment(tx_id: uuid.UUID, payload: CardRepaymentIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """TASK-044.10 : ce retrait rembourse la carte de credit -- reparti sur les achats non rembourses, plus vieux d'abord."""
    from app.core import card_account
    tx = await _get_tx(tx_id, db)
    if tx.status != "unclassified":
        raise HTTPException(status_code=400, detail="Transaction déjà traitée")
    if tx.amount >= 0:
        raise HTTPException(status_code=400, detail="Seul un retrait peut rembourser une carte")
    card = await db.get(BankAccount, payload.card_account_id)
    if not card or card.account_type not in ("credit_card", "reimbursement"):
        raise HTTPException(status_code=400, detail="Choisissez une carte de crédit ou un compte de remboursement")
    await card_account.link_repayment(db, tx, card)
    await db.commit()
    return await _tx_out(tx, db, with_suggestion=False)


@router.get("/cards")
async def list_cards(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    return [{"id": str(c.id), "name": c.name, "to_repay": (await card_account.summary(db, c))["to_repay"]} for c in await card_account.card_accounts(db) if c.is_active]


@router.get("/cards/{card_id}")
async def card_detail(card_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Compte de la carte : a rembourser (achats non rembourses), remboursements et ce que chacun couvre."""
    from app.core import card_account
    card = await db.get(BankAccount, card_id)
    if not card or card.account_type not in ("credit_card", "reimbursement"):
        raise HTTPException(status_code=404, detail="Carte introuvable")
    out = await card_account.summary(db, card)
    out.update({"id": str(card.id), "name": card.name, "repayment_payee": card.repayment_payee})
    return out


@router.get("/cards/{card_id}/repayments/{tx_id}")
async def card_repayment_detail(card_id: uuid.UUID, tx_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import card_account
    tx = await _get_tx(tx_id, db)
    if tx.card_account_id != card_id:
        raise HTTPException(status_code=404, detail="Remboursement introuvable")
    return await card_account.repayment_detail(db, tx)


def _refund_label(c) -> str:
    return "Remboursement fournisseur — " + (c.vendor.name if c.vendor else "") + (f" (avoir {c.credit_number})" if c.credit_number else "")


class VendorRefundIn(BaseModel):
    """TASK-042.16 (GO de Philippe 2026-11-06) : depot venant d'un fournisseur (essai PayPal, remboursement). Soit il
    rembourse un avoir deja saisi (credit_id), soit un avoir est cree, rembourse en entier par ce depot."""
    vendor_id: uuid.UUID | None = None
    credit_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    tax_code: str = "aucune"            # le depot contient deja les taxes rendues (tax_mode inclusive)
    description: str | None = None


@router.post("/transactions/{tx_id}/vendor-refund", response_model=TransactionOut)
async def match_vendor_refund(tx_id: uuid.UUID, p: VendorRefundIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.purchases import VendorCredit
    from app.api.v1.endpoints.purchases import _check_tax
    from app.api.v1.endpoints.purchases import compute_taxes
    tx = await _get_tx(tx_id, db)
    if tx.status != "unclassified":
        raise HTTPException(status_code=400, detail="Transaction déjà traitée")
    if tx.amount <= 0:
        raise HTTPException(status_code=400, detail="Seul un dépôt peut venir d'un fournisseur")
    amount = Decimal(tx.amount)
    if p.credit_id:
        c = await db.get(VendorCredit, p.credit_id)
        if not c:
            raise HTTPException(status_code=404, detail="Avoir introuvable")
        left = c.total - sum((a.amount for a in c.allocations), Decimal("0")) - Decimal(c.refunded or 0)
        if amount > left:
            raise HTTPException(status_code=400, detail=f"Il ne reste que {left} $ à rembourser sur cet avoir")
        c.refunded = Decimal(c.refunded or 0) + amount
        created = False
    else:
        if not p.vendor_id or not await db.get(Vendor, p.vendor_id):
            raise HTTPException(status_code=400, detail="Choisis le fournisseur")
        _check_tax("inclusive", p.tax_code)
        t = compute_taxes([(amount, p.tax_code)], "inclusive")
        c = VendorCredit(vendor_id=p.vendor_id, credit_number=None, credit_date=tx.posted_date, tax_mode="inclusive",
                         tax_code=p.tax_code, amount=amount, subtotal=t["subtotal"], tps_amount=t["tps_amount"],
                         tvq_amount=t["tvq_amount"], total=t["total"], category_id=p.category_id, refunded=t["total"], allocations=[],
                         description=(p.description or "").strip() or f"Remboursé par le dépôt du {tx.posted_date} : {tx.description}"
                                     + (f" — {tx.payee}" if tx.payee else ""))
        db.add(c)
        created = True
    await db.flush()
    tx.vendor_credit_id, tx.payment_created = c.id, created
    tx.status, tx.matched_at = "matched", datetime.now(timezone.utc)
    if not tx.vendor_id:
        tx.vendor_id, tx.vendor_source = c.vendor_id, "match"
    await db.commit()
    return await _tx_out(tx, db, with_suggestion=False)


async def _unmatch_withdrawal(tx: BankTransaction, db: AsyncSession) -> TransactionOut:
    """Supprime la depense / le paiement cree par l'association, sinon le delie seulement."""
    from app.models.purchases import Expense, VendorPayment
    from app.api.v1.endpoints.purchases import recalc_bill_status
    if tx.expense_id:
        e = await db.get(Expense, tx.expense_id)
        tx.expense_id = None
        if e and tx.payment_created:
            await db.delete(e)
    if tx.vendor_credit_id:                     # TASK-042.16 : depot venant d'un fournisseur
        from app.models.purchases import VendorCredit
        c = await db.get(VendorCredit, tx.vendor_credit_id)
        tx.vendor_credit_id = None
        if c and tx.payment_created:
            await db.delete(c)
        elif c:
            c.refunded = max(Decimal("0"), Decimal(c.refunded) - Decimal(tx.amount))
    if tx.vendor_payment_id:
        p = await db.get(VendorPayment, tx.vendor_payment_id)
        tx.vendor_payment_id = None
        if p and tx.payment_created:
            bills = [a.bill_id for a in p.allocations]
            await db.delete(p)
            await db.flush()
            for bid in bills:
                await recalc_bill_status(db, bid)
    tx.status, tx.matched_at, tx.payment_created, tx.auto_matched = "unclassified", None, False, False
    if tx.vendor_source == "match":
        tx.vendor_id, tx.vendor_source = None, None
        await db.flush()
        await bm.propose_vendors(db, [tx.id])   # regle ou nom, comme avant l'association
    await db.commit()
    return await _tx_out(tx, db)


@router.get("/transactions/{tx_id}/detail")
async def transaction_detail(tx_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Fiche complete d'une transaction (clic sur la ligne) : infos du releve, client/fournisseur,
    proposition de l'IA, ce qui est lie, suggestions avec leur pertinence (%)."""
    from app.models.purchases import Expense, VendorPayment, Bill
    tx = await _get_tx(tx_id, db)
    out = (await _tx_out(tx, db)).model_dump()
    imp = await db.get(BankStatementImport, tx.import_id) if tx.import_id else None
    acc = await db.get(BankAccount, tx.account_id)
    out.update({"account_name": acc.name if acc else None, "statement_file": imp.filename if imp else None,
                "statement_imported_at": imp.created_at if imp else None, "fitid": tx.fitid, "linked": None, "suggestions": None})
    from app.models.bank_account import BankDepositSplit
    split_parts = (await db.execute(select(BankDepositSplit).where(BankDepositSplit.bank_transaction_id == tx.id))).scalars().all() if tx.client_payment_id else []
    if split_parts:                             # TASK-042.22 : depot de plusieurs clients
        parts = []
        for sp in split_parts:
            allocs = (await db.execute(select(PaymentAllocation, Invoice).join(Invoice, Invoice.id == PaymentAllocation.invoice_id)
                                       .where(PaymentAllocation.payment_id == sp.client_payment_id).order_by(Invoice.issue_date))).all()
            comp = await db.get(Company, sp.company_id)
            parts.append({"company_id": str(sp.company_id), "company": comp.name if comp else "", "amount": float(sp.amount), "proof": sp.proof,
                          "payment_id": str(sp.client_payment_id), "credit": float(sp.amount - sum(a.amount_allocated for a, _ in allocs)),
                          "items": [{"id": str(i.id), "number": i.number, "date": i.issue_date, "total": float(i.total), "amount": float(a.amount_allocated)} for a, i in allocs]})
        out["linked"] = {"kind": "split", "created_by_link": True, "amount": float(tx.amount), "parts": parts}
    elif tx.client_payment_id:
        cp = await db.get(ClientPayment, tx.client_payment_id)
        if cp:
            allocs = (await db.execute(select(PaymentAllocation, Invoice).join(Invoice, Invoice.id == PaymentAllocation.invoice_id)
                                       .where(PaymentAllocation.payment_id == cp.id).order_by(Invoice.issue_date))).all()
            out["linked"] = {"kind": "client_payment", "created_by_link": tx.payment_created, "method": cp.method_name, "source": cp.source,
                             "received_at": cp.received_at, "amount": float(cp.amount), "payment_id": str(cp.id),
                             "lost_invoice": cp.lost_invoice, "lost_invoice_number": cp.lost_invoice_number,
                             "items": [{"id": str(i.id), "number": i.number, "date": i.issue_date, "total": float(i.total), "amount": float(a.amount_allocated)} for a, i in allocs]}
    elif tx.expense_id:
        e = (await db.execute(select(Expense).where(Expense.id == tx.expense_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if e:
            out["linked"] = {"kind": "expense", "created_by_link": tx.payment_created, "date": e.expense_date, "amount": float(e.total),
                             "vendor": e.vendor.name if e.vendor else None, "category": e.category.name if e.category else None,
                             "description": e.description, "tps": float(e.tps_amount), "tvq": float(e.tvq_amount), "id": str(e.id)}
    elif tx.tax_payment_id:
        from app.models.tax import TaxPayment
        from app.core.government import KINDS
        tp = await db.get(TaxPayment, tx.tax_payment_id)
        if tp:
            out["linked"] = {"kind": "government", "created_by_link": True, "type": KINDS.get(tp.kind, tp.kind),
                             "period_start": tp.period_start, "period_end": tp.period_end, "date": tp.payment_date,
                             "amount": float(-tx.amount), "tps": float(tp.tps_amount), "tvq": float(tp.tvq_amount),
                             "applied": float(tp.tps_amount + tp.tvq_amount + tp.amount), "penalty": float(tp.penalty_amount), "notes": tp.notes}
            rows = await _gov_lines(db, tx, tp)
            from app.core.government import credit_label
            creds = (await _gov_credits(db, [tx.id])).get(tx.id) or []
            if creds:                           # TASK-043.8 : credit au dossier
                out["linked"]["credits"] = [{"dossier": credit_label(c.kind, c.part), "amount": float(abs(c.amount))} for c in creds]
            if len(rows) > 1:                   # TASK-043.7 : retrait reparti sur plusieurs periodes
                out["linked"].update(
                    tps=float(sum(r.tps_amount for r in rows)), tvq=float(sum(r.tvq_amount for r in rows)),
                    applied=float(sum(r.tps_amount + r.tvq_amount + r.amount for r in rows)), penalty=float(sum(r.penalty_amount for r in rows)),
                    lines=[{"kind": KINDS.get(r.kind, r.kind), "period_start": r.period_start, "period_end": r.period_end, "tps": float(r.tps_amount), "tvq": float(r.tvq_amount),
                            "amount": float(r.amount), "penalty": float(r.penalty_amount)} for r in rows])
    elif tx.vendor_payment_id:
        p = (await db.execute(select(VendorPayment).where(VendorPayment.id == tx.vendor_payment_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if p:
            bills = {b.id: b for b in (await db.execute(select(Bill).where(Bill.id.in_([a.bill_id for a in p.allocations])))).scalars().all()} if p.allocations else {}
            out["linked"] = {"kind": "vendor_payment", "created_by_link": tx.payment_created, "date": p.payment_date, "amount": float(p.amount),
                             "payee": p.vendor.name if p.vendor else p.payee_label,
                             "items": [{"id": str(a.bill_id), "number": bills[a.bill_id].bill_number, "date": bills[a.bill_id].bill_date,
                                        "vendor": bills[a.bill_id].vendor.name, "total": float(bills[a.bill_id].total),
                                        "amount": float(a.amount)} for a in p.allocations if a.bill_id in bills]}
    elif tx.vendor_credit_id:
        from app.models.purchases import VendorCredit
        c = (await db.execute(select(VendorCredit).where(VendorCredit.id == tx.vendor_credit_id).execution_options(populate_existing=True))).scalar_one_or_none()
        if c:
            out["linked"] = {"kind": "vendor_credit", "created_by_link": tx.payment_created, "date": c.credit_date, "amount": float(tx.amount),
                             "vendor": c.vendor.name if c.vendor else None, "number": c.credit_number, "total": float(c.total),
                             "tps": float(c.tps_amount), "tvq": float(c.tvq_amount), "category": c.category.name if getattr(c, "category", None) else None,
                             "description": c.description, "id": str(c.id)}
    if not out.get("linked") and tx.status == "matched" and tx.amount < 0:      # TASK-042.23 : remboursement au client
        from app.models.bank_account import ClientRefund
        refs = (await db.execute(select(ClientRefund).where(ClientRefund.bank_transaction_id == tx.id))).scalars().all()
        if refs:
            comp = await db.get(Company, refs[0].company_id)
            items = []
            for x in refs:
                if x.credit_invoice_id:
                    cn = await db.get(Invoice, x.credit_invoice_id)
                    items.append({"what": f"avoir {cn.number if cn else ''}", "amount": float(x.amount)})
                else:
                    cp = await db.get(ClientPayment, x.client_payment_id)
                    items.append({"what": f"crédit du paiement du {cp.received_at if cp else ''}", "amount": float(x.amount)})
            out["linked"] = {"kind": "client_refund", "created_by_link": True, "company": comp.name if comp else "", "company_id": str(refs[0].company_id),
                             "amount": float(-tx.amount), "items": items}
    if tx.status == "unclassified":
        if tx.amount > 0:
            sg = await bm.suggestions(db, tx)
            sg["method_code"] = bm.guess_method(tx.description)
        else:
            sg = await bm.withdrawal_suggestions(db, tx)
        out["suggestions"] = sg
    return out


def _gov_sign_ok(tx: BankTransaction, kind: str) -> None:
    """Un retrait = versement ; un depot = remboursement de TPS/TVQ seulement (TASK-043.3)."""
    if tx.amount > 0 and kind != "tps_tvq":
        raise HTTPException(status_code=400, detail="Un dépôt ne peut être qu'un remboursement de TPS/TVQ")
    if tx.amount == 0:
        raise HTTPException(status_code=400, detail="Transaction de 0 $")


async def _gov_lines(db: AsyncSession, tx: BankTransaction, tp) -> list:
    """Versements d'un retrait (plusieurs si reparti sur plusieurs periodes, TASK-043.7), plus vieille periode d'abord."""
    from app.models.tax import TaxPayment
    rows = (await db.execute(select(TaxPayment).where(TaxPayment.bank_transaction_id == tx.id))).scalars().all()
    return sorted(rows or [tp], key=lambda r: r.period_start)


async def _drop_gov_credits(db: AsyncSession, tx: BankTransaction) -> None:
    """TASK-043.8 : le credit au dossier cree (ou rembourse) par ce retrait disparait avec l'association ; refuse si ce
    credit a deja servi (le solde du dossier deviendrait negatif)."""
    from app.models.tax import GovCredit
    from app.core.government import credit_balance, credit_label
    mine = (await db.execute(select(GovCredit).where(GovCredit.bank_transaction_id == tx.id))).scalars().all()
    for c in mine:
        if c.amount > 0 and await credit_balance(db, c.kind, c.part, exclude_ids=[x.id for x in mine if (x.kind, x.part) == (c.kind, c.part)]) < 0:
            raise HTTPException(status_code=400, detail=f"Le crédit {credit_label(c.kind, c.part)} de ce versement a déjà servi : "
                                                        "retire d'abord son utilisation (Impôts › Paiements, crédits au dossier)")
    for c in mine:
        await db.delete(c)


async def _gov_credits(db: AsyncSession, tx_ids: list) -> dict:
    from app.models.tax import GovCredit
    out: dict = {}
    if tx_ids:
        for c in (await db.execute(select(GovCredit).where(GovCredit.bank_transaction_id.in_(tx_ids)))).scalars().all():
            out.setdefault(c.bank_transaction_id, []).append(c)
    return out


def _gov_label(rows: list, credits: list | None = None) -> str:
    from app.core.government import KINDS, credit_label
    rows = sorted(rows, key=lambda r: r.period_start)
    tp, pen = rows[0], sum(r.penalty_amount for r in rows)
    cred = "".join(f" + crédit au dossier {credit_label(c.kind, c.part)} {abs(c.amount)} $" for c in credits or [])
    what = " + ".join(dict.fromkeys(KINDS.get(r.kind, r.kind) for r in rows))       # TASK-043.7 : plusieurs dossiers
    when = f"{tp.period_start} au {tp.period_end}" if len(rows) == 1 else f"{len(rows)} périodes, du {tp.period_start} au {rows[-1].period_end}"
    if sum(r.tps_amount + r.tvq_amount + r.amount + r.penalty_amount for r in rows) < 0:   # remboursement (depot)
        return f"Remboursement — {what} ({when})" + (f" dont {-pen} $ d'intérêts" if pen else "") + cred
    return f"Versement — {what} ({when})" + (f" dont {pen} $ de pénalités et intérêts" if pen else "") + cred


class GovernmentMatchIn(BaseModel):
    kind: str
    period_start: date
    period_end: date
    # TASK-043.7 : versement de TPS seule (dossier FP0001) ou de TVQ seule (TQ0001) -- sinon partage TPS/TVQ
    part: str | None = None
    # TASK-043.7 (Philippe 2026-11-06 : « comme pour les paiements de facture, je peux payer plusieurs taxes en un coup ») :
    # un retrait reparti sur plusieurs periodes ; period_start/period_end ci-dessus ignores quand lines est donne
    lines: list["GovLineIn"] | None = None
    # TASK-043.8 : part du retrait gardee en credit au dossier par le gouvernement (depot : credit rembourse)
    credits: list["GovCreditLineIn"] | None = None
    note: str | None = None     # ajoutee a la note du versement (ex. texte de l'ancienne depense Zoho remplacee)


class GovLineIn(BaseModel):
    kind: str | None = None     # TASK-043.7 : un meme retrait paie plusieurs dossiers (TPS/TVQ, impot, retenues, 911) ; vide = kind du versement
    period_start: date
    period_end: date
    tps: float = 0
    tvq: float = 0
    amount: float = 0           # impot, retenues, autre (pas TPS/TVQ)
    penalty: float = 0          # penalites, interets et frais de cette periode


class GovCreditLineIn(BaseModel):
    kind: str                   # dossier : tps_tvq (+ part tps/tvq), impot_societe, das, autre
    part: str | None = None
    amount: float


GovernmentMatchIn.model_rebuild()


async def _government_preview(db: AsyncSession, tx: BankTransaction, p: GovernmentMatchIn) -> dict:
    from app.core.government import KINDS, obligation_status, split
    if p.kind not in KINDS or p.period_end < p.period_start:
        raise HTTPException(status_code=400, detail="Type ou période invalide")
    st = await obligation_status(db, p.kind, p.period_start, p.period_end)
    ratio = None
    if p.kind == "tps_tvq" and not st["declared"]:      # sans montant declare : proportion TPS/TVQ calculee par ERPCRM
        from app.api.v1.endpoints.taxes import _summary
        sm = await _summary(db, p.period_start, p.period_end)
        if sm["tps_net"] + sm["tvq_net"] != 0:          # != : un remboursement (taxe nette negative) aussi
            ratio = Decimal(str(sm["tps_net"])) / Decimal(str(sm["tps_net"] + sm["tvq_net"]))
    if p.kind == "tps_tvq" and p.part in ("tps", "tvq"):
        return {**st, **await _split_one_tax(db, -Decimal(tx.amount), p), "kind_label": KINDS[p.kind]}
    return {**st, **split(-Decimal(tx.amount), st, p.kind, ratio), "kind_label": KINDS[p.kind]}


async def _split_one_tax(db: AsyncSession, amount: Decimal, p: GovernmentMatchIn) -> dict:
    """TASK-043.7 (Philippe 2026-11-05, « repartis toi-meme ») : un versement d'une seule taxe paie le reste du de cette
    taxe pour la periode (montant declare moins ce qui en est deja paye) ; ce qui depasse = penalites et interets."""
    from app.models.tax import TaxObligation, TaxPayment
    ob = (await db.execute(select(TaxObligation).where(TaxObligation.kind == "tps_tvq", TaxObligation.period_start == p.period_start,
                                                       TaxObligation.period_end == p.period_end))).scalar_one_or_none()
    col = TaxPayment.tps_amount if p.part == "tps" else TaxPayment.tvq_amount
    paid = Decimal((await db.execute(select(func.coalesce(func.sum(col), 0)).where(
        TaxPayment.kind == "tps_tvq", TaxPayment.period_start == p.period_start, TaxPayment.period_end == p.period_end))).scalar())
    if ob is None:
        applied = amount
    else:
        due = ob.tps_due if p.part == "tps" else ob.tvq_due
        applied = min(amount, max(Decimal("0"), Decimal(due) - paid))
    return {"applied": float(applied), "penalty": float(amount - applied), "amount": 0.0,
            "tps": float(applied) if p.part == "tps" else 0.0, "tvq": float(applied) if p.part == "tvq" else 0.0}


@router.post("/transactions/{tx_id}/government-preview")
async def government_preview(tx_id: uuid.UUID, p: GovernmentMatchIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tx = await _get_tx(tx_id, db)
    _gov_sign_ok(tx, p.kind)
    return await _government_preview(db, tx, p)


@router.post("/transactions/{tx_id}/match-government", response_model=TransactionOut)
async def match_government(tx_id: uuid.UUID, p: GovernmentMatchIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Rattache un retrait a une obligation : paiement de taxe/impot cree (TPS/TVQ : alimente la colonne
    « Payé » de la declaration), avec la part penalites et interets si le versement depasse le du."""
    tx = await _get_tx(tx_id, db)
    await _create_government_payment(db, tx, p, user.id)
    return await _tx_out(tx, db, with_suggestion=False)


async def _create_government_lines(db: AsyncSession, tx: BankTransaction, p: GovernmentMatchIn, user_id) -> None:
    """TASK-043.7 : un retrait = un versement par periode (meme bank_transaction_id) ; la somme des lignes (taxe + penalites)
    doit egaler le retrait au cent pres. tx.tax_payment_id pointe la premiere ligne. Chaque ligne a son type (un meme retrait
    paie TVQ + retenues + 911…). Un depot = remboursement (ou credit rendu) : lignes saisies en positif, gardees en negatif ;
    ses « penalites » = interets verses par le gouvernement."""
    from app.core.government import KINDS
    from app.models.tax import TaxPayment
    if p.kind not in KINDS:
        raise HTTPException(status_code=400, detail="Type de versement inconnu")
    D = lambda v: Decimal(str(v)).quantize(Decimal("0.01"))
    sign = Decimal("-1") if tx.amount > 0 else Decimal("1")
    rows, total, seen = [], Decimal("0"), set()
    for ln in sorted(p.lines, key=lambda l: l.period_start):
        kind = ln.kind or p.kind
        if kind not in KINDS:
            raise HTTPException(status_code=400, detail="Type de versement inconnu")
        if ln.period_end < ln.period_start:
            raise HTTPException(status_code=400, detail="Période invalide")
        if (kind, ln.period_start, ln.period_end) in seen:
            raise HTTPException(status_code=400, detail=f"{KINDS[kind]} : période du {ln.period_start} en double")
        seen.add((kind, ln.period_start, ln.period_end))
        tps, tvq, amt, pen = D(ln.tps), D(ln.tvq), D(ln.amount), D(ln.penalty)
        if min(tps, tvq, amt, pen) < 0:
            raise HTTPException(status_code=400, detail="Montants négatifs refusés")
        if kind == "tps_tvq" and amt:
            raise HTTPException(status_code=400, detail="TPS/TVQ : utilisez les colonnes TPS et TVQ")
        if kind != "tps_tvq" and (tps or tvq):
            raise HTTPException(status_code=400, detail="TPS et TVQ : seulement pour un versement de TPS/TVQ")
        if not (tps + tvq + amt + pen):
            continue
        rows.append((ln, kind, tps * sign, tvq * sign, amt * sign, pen * sign))
        total += tps + tvq + amt + pen
    from app.core.government import credit_dossier, credit_balance, credit_label
    credits = []                                # TASK-043.8 : credit au dossier
    for c in p.credits or []:
        amt = D(c.amount)
        if amt < 0:
            raise HTTPException(status_code=400, detail="Montants négatifs refusés")
        if not amt:
            continue
        try:
            ck, cp = credit_dossier(c.kind, c.part)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if tx.amount > 0 and amt > await credit_balance(db, ck, cp):
            raise HTTPException(status_code=400, detail=f"Crédit {credit_label(ck, cp)} : il reste {await credit_balance(db, ck, cp)} $, pas {amt} $")
        credits.append((ck, cp, amt))
        total += amt
    if not rows:
        raise HTTPException(status_code=400, detail="Aucune période saisie : un versement doit payer au moins une période (le crédit s'ajoute à côté)")
    if total != abs(Decimal(tx.amount)):
        raise HTTPException(status_code=400, detail=f"Les lignes font {total} $, la transaction {abs(Decimal(tx.amount))} $")
    note = f"Retrait bancaire du {tx.posted_date} : {tx.description}" + (f" — {tx.payee}" if tx.payee else "") + (
        f" (réparti sur {len(rows)} périodes)" if len(rows) > 1 else "") + (f" — {p.note}" if p.note else "")
    tps_rows = []
    for ln, kind, tps, tvq, amt, pen in rows:
        tp = TaxPayment(kind=kind, payment_date=tx.posted_date, period_start=ln.period_start, period_end=ln.period_end,
                        tps_amount=tps, tvq_amount=tvq, amount=amt, penalty_amount=pen, method="Banque", reference=tx.reference,
                        notes=note, bank_transaction_id=tx.id, created_by=user_id)
        db.add(tp)
        tps_rows.append(tp)
    from app.models.tax import GovCredit
    for ck, cp, amt in credits:                 # retrait : le credit entre ; depot : il est rembourse (sort)
        db.add(GovCredit(kind=ck, part=cp, entry_date=tx.posted_date, amount=amt if tx.amount < 0 else -amt, bank_transaction_id=tx.id,
                         note=(f"Trop-payé gardé au dossier — retrait du {tx.posted_date}" if tx.amount < 0 else f"Crédit remboursé — dépôt du {tx.posted_date}"),
                         created_by=user_id))
    await db.flush()
    tx.tax_payment_id, tx.status, tx.matched_at, tx.payment_created = tps_rows[0].id, "matched", datetime.now(timezone.utc), True
    await db.commit()
    from app.api.v1.endpoints.taxes import declare_from_payment
    from app.api.v1.endpoints.settings import set_setting
    before = (await get_setting(db, "tax_lock_date") or "").strip()
    moved = False
    for tp in tps_rows:                         # plus vieille periode d'abord : la date « declare jusqu'au » avance pas a pas
        moved = bool(await declare_from_payment(db, tp)) or moved
    if moved:                                   # annuler l'association remet la date d'avant le retrait, pas d'avant la derniere ligne
        await set_setting(db, "tax_lock_auto", f"{tps_rows[-1].id}|{before}")
        await db.commit()


async def _create_government_payment(db: AsyncSession, tx: BankTransaction, p: GovernmentMatchIn, user_id) -> None:
    """Versement cree depuis un retrait : a la main (match_government) ou automatiquement (_auto_associate, sans
    utilisateur -- created_by vide)."""
    from app.models.tax import TaxPayment
    if tx.status != "unclassified":
        raise HTTPException(status_code=400, detail="Seule une transaction non classée peut devenir un versement")
    if p.lines or p.credits:
        return await _create_government_lines(db, tx, p, user_id)
    _gov_sign_ok(tx, p.kind)
    pv = await _government_preview(db, tx, p)
    tp = TaxPayment(kind=p.kind, payment_date=tx.posted_date, period_start=p.period_start, period_end=p.period_end,
                    tps_amount=Decimal(str(pv["tps"])), tvq_amount=Decimal(str(pv["tvq"])), amount=Decimal(str(pv["amount"])),
                    penalty_amount=Decimal(str(pv["penalty"])), method="Banque", reference=tx.reference,
                    notes=f"Retrait bancaire du {tx.posted_date} : {tx.description}" + (f" — {tx.payee}" if tx.payee else "")
                    + ("" if pv["declared"] else " (montant déclaré non saisi)") + (f" — {p.note}" if p.note else ""),
                    bank_transaction_id=tx.id, created_by=user_id)
    db.add(tp)
    await db.flush()
    tx.tax_payment_id, tx.status, tx.matched_at, tx.payment_created = tp.id, "matched", datetime.now(timezone.utc), True
    await db.commit()
    from app.api.v1.endpoints.taxes import declare_from_payment
    await declare_from_payment(db, tp)          # TASK-043.3 : le versement (ou le remboursement) marque la periode declaree


@router.get("/transactions/{tx_id}/withdrawal-suggestions")
async def tx_withdrawal_suggestions(tx_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await bm.withdrawal_suggestions(db, await _get_tx(tx_id, db))


@router.get("/vendors/{vendor_id}/open-bills")
async def vendor_open_bills(vendor_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await bm.open_bills_oldest_first(db, vendor_id)


@router.put("/transactions/{tx_id}/vendor", response_model=TransactionOut)
async def set_transaction_vendor(tx_id: uuid.UUID, payload: VendorAssignIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Attribue le fournisseur d'un retrait ; avec remember, les autres retraits du meme beneficiaire suivent."""
    tx = await _get_tx(tx_id, db)
    if tx.status == "matched":
        raise HTTPException(status_code=400, detail="Annulez d'abord l'association")
    tx.vendor_id = payload.vendor_id
    tx.vendor_source = "manual" if payload.vendor_id else None
    if payload.restore_source is not None:      # annulation de la fenetre : source d'origine (regle, nom probable...)
        tx.vendor_source = payload.restore_source or None
    if payload.vendor_id and payload.remember:
        await _remember_vendor(db, tx.payee or tx.description, payload.vendor_id, payload.category_id)
    await db.commit()
    if payload.vendor_id and payload.auto_match and tx.amount < 0 and tx.status == "unclassified":
        sug = await bm.best_exact_withdrawal(db, tx)
        if sug:
            try:
                await match_withdrawal(tx.id, _withdrawal_body(sug), db)
                tx = await _get_tx(tx_id, db)
                tx.auto_matched = True
                await db.commit()
            except HTTPException:
                await db.rollback()
                tx = await _get_tx(tx_id, db)
    return await _tx_out(tx, db)


# ── Regles beneficiaire -> compagnie ─────────────────────────────────────────

@router.get("/rules")
async def list_rules(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rules = (await db.execute(select(BankPayeeRule).order_by(BankPayeeRule.payee_label))).scalars().all()
    names = dict((await db.execute(select(Company.id, Company.name))).all())
    out = []
    for r in rules:
        n = 0
        col, val = (BankTransaction.company_id, r.company_id) if r.company_id else (BankTransaction.vendor_id, r.vendor_id)
        for t in (await db.execute(select(BankTransaction.payee).where(col == val))).scalars().all():
            n += bm.payee_key(t) == r.payee_key
        vendor = await db.get(Vendor, r.vendor_id) if r.vendor_id else None
        out.append({"id": str(r.id), "payee": r.payee_label, "company_id": str(r.company_id) if r.company_id else None,
                    "company_name": names.get(r.company_id, ""), "vendor_id": str(r.vendor_id) if r.vendor_id else None,
                    "vendor_name": vendor.name if vendor else None, "transactions": n, "created_at": r.created_at})
    return out


@router.put("/rules/{rule_id}")
async def update_rule(rule_id: uuid.UUID, payload: RuleUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rule = await db.get(BankPayeeRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Règle introuvable")
    await _remember(db, rule.payee_label, payload.company_id)
    await db.commit()
    return {"ok": True}


@router.post("/rules/{rule_id}/forget-client")
async def forget_rule_client(rule_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rule = await db.get(BankPayeeRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Règle introuvable")
    await rule_forget_client(db, rule)
    await db.commit()
    return {"ok": True}


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(rule_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Supprime la regle ; les lignes non classees reconnues par elle redeviennent sans compagnie."""
    rule = await db.get(BankPayeeRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Règle introuvable")
    await rule_delete(db, rule)
    await db.commit()


# ── Graphique (entrees / sorties / solde) ────────────────────────────────────

@router.get("/chart")
async def bank_chart(
    granularity: str = "month",
    offset: int = 0,
    account_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Entrees, sorties et solde regroupes par periode. Sans account_id : tous les comptes
    bancaires actifs (pas les cartes de credit ni la petite caisse, comme le Solde bancaire)."""
    if granularity not in GRANULARITIES:
        raise HTTPException(status_code=400, detail=f"Regroupement invalide (attendu : {', '.join(GRANULARITIES)})")
    if offset < 0:
        raise HTTPException(status_code=400, detail="offset doit etre positif")
    if account_id:
        accounts = [await _get_account(account_id, db)]
    else:
        accounts = (await db.execute(
            select(BankAccount).where(BankAccount.is_active == True, BankAccount.account_type == "bank")
        )).scalars().all()

    series = []
    for acc in accounts:
        tx = (await db.execute(
            select(BankTransaction.posted_date, BankTransaction.amount)
            .where(BankTransaction.account_id == acc.id, BankTransaction.status != "excluded")
        )).all()
        out = await _account_out(acc, db)
        series.append(AccountSeries(
            transactions=[(d, a) for d, a in tx],
            balance=Decimal(str(out.bank_balance)) if out.bank_balance is not None else None,
            balance_date=out.bank_balance_date,
        ))

    fiscal_start = int(await get_setting(db, "fiscal_year_start_month") or 1)
    return build_chart(series, granularity, clock.today(), offset, fiscal_start)
