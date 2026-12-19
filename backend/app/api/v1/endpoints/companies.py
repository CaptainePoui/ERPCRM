import uuid
import shutil
import httpx
from decimal import Decimal
from pathlib import Path
from datetime import datetime, date
from pydantic import BaseModel, field_validator
from app.core import email_format
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core import clock, duplicates
from app.core.database import get_db
from app.core import sipv_client
from app.core.site_defaults import ensure_primary_site
from app.core import branches, company_tree, account_numbers
from app.core import vendors as vendors_core
from app.core import status_scope
from app.core.telephony_lock import acquire_telephony_lock
from app.api.v1.endpoints.auth import get_current_user
from app.models.entity import Entity, EntityType
from app.models.company import Company
from app.models.company_site import CompanySite
from app.models.status import Status, EntityStatus
from app.models.address import Address, AddressType
from app.models.communication import CommunicationChannel
from app.models.contact import Contact
from app.models.contact_company import ContactCompany, ContactCompanyFunction
from app.models.function import Function
from app.models.entity_log import EntityLog
from app.models.installation_photo import InstallationPhoto
from app.models.app_settings import AppSetting
from app.models.user import User
from app.schemas.company import CompanyCreate, CompanyUpdate, CompanyOut, CompanyListItem, ContactInCompanyOut, VendorRef
from app.schemas.contact import ContactCompanyLink, ContactCompanyUpdate

from app.schemas.common import status_out

router = APIRouter()


def _load_opts():
    return [
        selectinload(Company.entity).selectinload(Entity.statuses).selectinload(EntityStatus.status),
        selectinload(Company.entity).selectinload(Entity.addresses),
        selectinload(Company.entity).selectinload(Entity.communication_channels),
        selectinload(Company.internal_manager),
        selectinload(Company.contact_companies).selectinload(ContactCompany.contact).selectinload(Contact.entity).selectinload(Entity.communication_channels),
        selectinload(Company.contact_companies).selectinload(ContactCompany.functions).selectinload(ContactCompanyFunction.function),
        selectinload(Company.vendor),
    ]


def _build_company_out(company: Company) -> CompanyOut:
    entity = company.entity
    contacts_out = []
    for cc in company.contact_companies:
        c = cc.contact
        contacts_out.append(ContactInCompanyOut(
            contact_company_id=cc.id,
            contact_id=c.id,
            first_name=c.first_name,
            last_name=c.last_name,
            email=cc.email,
            is_primary=cc.is_primary,
            is_active=cc.is_active,
            functions=[f.function.name for f in cc.functions],
            communications=[ch for ch in c.entity.communication_channels],
        ))
    return CompanyOut(
        id=company.id,
        entity_id=entity.id,
        name=company.name,
        account_number=company.account_number,
        office_phone=company.office_phone,
        billing_email=company.billing_email,
        legal_name=company.legal_name,
        website=company.website,
        industry=company.industry,
        neq=company.neq,
        shareholder_type=company.shareholder_type,
        employee_count=company.employee_count,
        annual_revenue=company.annual_revenue,
        notes_internal=company.notes_internal,
        is_active=company.is_active,
        sipv_enabled=company.sipv_enabled,
        sipv_tenant_id=company.sipv_tenant_id,
        is_owner=bool(company.is_owner),
        no_late_fees=bool(company.no_late_fees),
        internal_manager_id=company.internal_manager_id,
        internal_manager=company.internal_manager,
        vendor_id=company.vendor_id,
        vendor=VendorRef(contact_id=company.vendor.id, first_name=company.vendor.first_name, last_name=company.vendor.last_name) if company.vendor else None,
        vendor_support=company.vendor_support,
        vendor_rate=float(company.vendor_rate) if company.vendor_rate is not None else None,
        currency=company.currency,
        is_taxable=company.is_taxable,
        tvq_applicable=company.tvq_applicable,
        created_at=entity.created_at,
        updated_at=entity.updated_at,
        statuses=[status_out(es) for es in entity.statuses],
        addresses=entity.addresses,
        communications=entity.communication_channels,
        contacts=contacts_out,
    )


def _log(db: AsyncSession, entity_id: uuid.UUID, user: User, action: str, **kwargs):
    db.add(EntityLog(entity_id=entity_id, user_id=user.id, action=action, **kwargs))


@router.post("", response_model=CompanyOut, status_code=status.HTTP_201_CREATED)
async def create_company(payload: CompanyCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    # Chaque compagnie a son numero de compte (txxxx) des sa creation, hebergee ou pas (TASK-002.7, 2026-10-14) : il ne
    # change jamais, sert aux filtres et a la Loi 25, et devient le numero du tenant si elle est hebergee.
    if not payload.allow_duplicate:       # deja dans ERPCRM ? (TASK-003.3)
        found = await duplicates.similar_companies(db, payload.name, payload.office_phone)
        if found:
            duplicates.conflict("compagnie", found)
    account_number = (payload.account_number or "").strip() or None
    if account_number:
        if (await db.execute(select(Company.id).where(Company.account_number == account_number))).first():
            raise HTTPException(status_code=409, detail=f"Le numéro de compte {account_number} est déjà utilisé")
    else:
        account_number = await account_numbers.assign(db)
    entity = Entity(entity_type=EntityType.company)
    db.add(entity)
    await db.flush()

    company = Company(
        id=entity.id,
        name=payload.name,
        account_number=account_number,
        office_phone=payload.office_phone,
        legal_name=payload.legal_name,
        website=payload.website,
        industry=payload.industry,
        neq=payload.neq,
        shareholder_type=payload.shareholder_type,
        employee_count=payload.employee_count,
        annual_revenue=payload.annual_revenue,
        notes_internal=payload.notes_internal,
        internal_manager_id=payload.internal_manager_id,
        is_taxable=payload.is_taxable,
        tvq_applicable=payload.tvq_applicable,
    )
    db.add(company)
    await db.flush()

    await status_scope.check(db, payload.status_ids, "companies")     # TASK-002.14
    for status_id in payload.status_ids:
        db.add(EntityStatus(entity_id=entity.id, status_id=status_id))
    if await vendors_core.supplier_status_id(db) in payload.status_ids:   # TASK-044.6 : fournisseur = cette compagnie
        await db.flush()
        await vendors_core.ensure_vendor(db, company)

    for addr in payload.addresses:
        db.add(Address(entity_id=entity.id, **addr))

    for comm in payload.communications:
        db.add(CommunicationChannel(entity_id=entity.id, **comm))

    _log(db, entity.id, current_user, "created", description=f"Compagnie « {payload.name} » créée")
    await db.commit()

    result = await db.execute(select(Company).where(Company.id == company.id).options(*_load_opts()))
    return _build_company_out(result.scalar_one())


@router.get("", response_model=list[CompanyListItem])
async def list_companies(limit: int | None = None, offset: int | None = None, db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_user)):
    from app.core.paging import page        # TASK-057 : 40 lignes, puis le reste
    result = await db.execute(page(
        select(Company)
        .options(*_load_opts())
        .order_by(Company.name, Company.id), limit, offset)
    )
    companies = result.scalars().all()
    items = []
    for c in companies:
        billing = next((a for a in c.entity.addresses if a.address_type.value == "billing" and a.is_active), None)
        city = billing.city if billing else None
        items.append(CompanyListItem(
            id=c.id,
            entity_id=c.entity.id,
            name=c.name,
            account_number=c.account_number,
            legal_name=c.legal_name,
            industry=c.industry,
            is_active=c.is_active,
            created_at=c.entity.created_at,
            statuses=[status_out(es) for es in c.entity.statuses],
            internal_manager=c.internal_manager,
            city=city,
            sipv_enabled=c.sipv_enabled,
            sipv_tenant_id=c.sipv_tenant_id,
        ))
    return items


@router.get("/{company_id}", response_model=CompanyOut)
async def get_company(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id).options(*_load_opts()))
    company = result.scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    return _build_company_out(company)


@router.put("/{company_id}", response_model=CompanyOut)
async def update_company(company_id: uuid.UUID, payload: CompanyUpdate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id))
    company = result.scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")

    changes = payload.model_dump(exclude_unset=True)
    if "vendor_id" in changes and changes["vendor_id"] != company.vendor_id:
        # TASK-007.3 : autre vendeur = reglages de commission de base (avec support, taux du vendeur)
        changes.setdefault("vendor_support", True)
        changes.setdefault("vendor_rate", None)
    if changes.get("vendor_support") is None and "vendor_support" in changes:
        changes.pop("vendor_support")
    if changes.get("vendor_rate") is not None and not (0 <= changes["vendor_rate"] <= 100):
        raise HTTPException(status_code=400, detail="Taux entre 0 et 100 %")
    if changes.get("vendor_rate") is not None:
        changes["vendor_rate"] = Decimal(str(changes["vendor_rate"]))
    for field, new_value in changes.items():
        old_value = getattr(company, field, None)
        if str(old_value) != str(new_value):
            _log(db, company_id, current_user, "field_change",
                 field_name=field,
                 old_value=str(old_value) if old_value is not None else None,
                 new_value=str(new_value) if new_value is not None else None)
        setattr(company, field, new_value)
    if "name" in changes:
        await vendors_core.sync_name(db, company)    # TASK-044.6 : le nom du fournisseur suit la compagnie

    await db.commit()

    result = await db.execute(select(Company).where(Company.id == company_id).options(*_load_opts()))
    return _build_company_out(result.scalar_one())


class SipvTenantToggle(BaseModel):
    enabled: bool
    # TASK-021/S032 : facturation récurrente obligatoire à l'activation --
    # défauts sensés (aujourd'hui, mensuel) si omis, mais toujours créée, pas
    # une option. Ignorés si enabled=False.
    billing_start_date: date | None = None
    billing_frequency: str = "mensuel"


# Suite des numeros de compte : app/core/account_numbers.py (TASK-002.7)
async def _peek_next_tenant_account_number(db: AsyncSession) -> str:
    return await account_numbers.peek(db)


async def _advance_next_tenant_account_number(db: AsyncSession, used: str):
    await account_numbers.advance(db, used)


@router.post("/{company_id}/sipv-tenant", response_model=CompanyOut)
async def toggle_sipv_tenant(
    company_id: uuid.UUID,
    payload: SipvTenantToggle,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Active ou desactive le tenant telephonique SIPV d'une compagnie.
    Activer = cree le tenant s'il n'existe pas encore (ou le reactive s'il existait).
    Desactiver = desactive le tenant cote SIPV (les postes ne peuvent plus s'enregistrer),
    ne le supprime pas — reversible en reactivant.
    Le numero de compte (tenant) s'auto-assigne (t1046, t1047, ...) si la
    compagnie n'en a pas deja un -- plus besoin de le saisir a la main.
    """
    result = await db.execute(select(Company).where(Company.id == company_id))
    company = result.scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")

    auto_assigned_number = None
    if payload.enabled and not company.account_number:
        auto_assigned_number = await _peek_next_tenant_account_number(db)
        company.account_number = auto_assigned_number

    try:
        sipv_result = await sipv_client.sync_company(
            account_number=company.account_number,
            company_name=company.name,
            erpcrm_company_id=str(company.id),
            is_active=payload.enabled,
        )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable ou en erreur : {e}")

    if auto_assigned_number:
        await _advance_next_tenant_account_number(db, auto_assigned_number)

    company.sipv_enabled = payload.enabled
    if sipv_result.get("tenant_id"):
        company.sipv_tenant_id = uuid.UUID(sipv_result["tenant_id"])

    # Succursales creees avant la telephonie (purement ERPCRM) : copie 911 a l'activation.
    # Bloquant comme le reste -- si SIPV echoue, rien n'est enregistre (reessayable).
    if payload.enabled and company.sipv_tenant_id:
        pending = (await db.execute(
            select(CompanySite).where(CompanySite.company_id == company_id, CompanySite.sipv_e911_address_id.is_(None))
        )).scalars().all()
        for s in pending:
            s.sipv_e911_address_id = await _sync_site_if_sipv(company_id, s.id, _site_sync_fields(s), db)

    _log(db, company_id, current_user, "field_change",
         field_name="sipv_enabled",
         old_value=str(not payload.enabled),
         new_value=str(payload.enabled))

    # TASK-021/S032 : facturation récurrente obligatoire, créée en même temps
    # que le tenant -- jamais un tenant SIPV actif sans récurrence de
    # facturation associée (pas une option, demande explicite de Philippe
    # "je veux une facturation automatique pas le choix").
    if payload.enabled and not company.is_owner:      # TASK-002.5 : pas de facturation pour le proprietaire
        from app.models.recurring_billing import CompanyRecurringBilling
        from app.api.v1.endpoints.recurring_billing import telephony_recurrence
        rb = await telephony_recurrence(db, company_id)
        if rb:
            rb.is_active = True
        else:
            db.add(CompanyRecurringBilling(
                company_id=company_id, is_telephony=True,
                start_date=payload.billing_start_date or clock.today(),
                frequency=payload.billing_frequency if payload.billing_frequency in ("mensuel", "bimestriel", "trimestriel", "biannuel", "annuel") else "mensuel",
            ))
    else:
        # Tenant désactivé -- ne jamais continuer à facturer un service coupé
        # (même risque de double-facturation que celui soulevé par Philippe,
        # juste dans l'autre sens). Réversible : réactiver le tenant remet
        # is_active=True ci-dessus, rien n'est supprimé.
        # Seulement la recurrence telephonie : les autres factures periodiques (TASK-021.1) continuent
        from app.api.v1.endpoints.recurring_billing import telephony_recurrence
        rb = await telephony_recurrence(db, company_id)
        if rb:
            rb.is_active = False

    await db.commit()

    result = await db.execute(select(Company).where(Company.id == company_id).options(*_load_opts()))
    return _build_company_out(result.scalar_one())


@router.get("/{company_id}/sip-extensions")
async def get_company_sip_extensions(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """
    Postes SIP de cette compagnie (via SIPV, proxy) avec statut d'enregistrement en
    direct. Retourne une liste vide si le tenant SIPV n'est pas actif ou si SIPV est
    injoignable — jamais d'accès direct SIPV depuis le frontend.
    """
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        extensions = await sipv_client.list_extensions(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []
    try:
        regs = await sipv_client.tenant_registrations(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        regs = []  # statut en direct indisponible -- ne doit jamais effacer la liste des postes
    reg_by_username = {r["username"]: r for r in regs}
    for ext in extensions:
        reg = reg_by_username.get(ext["username"])
        ext["registered"] = reg["registered"] if reg else False
        ext["public_ip"] = reg["public_ip"] if reg else None
        ext["private_ip"] = reg["private_ip"] if reg else None
        ext["reg_port"] = reg["port"] if reg else None
        ext["call_state"] = reg["call_state"] if reg else "idle"
        ext["config_taken_at"] = reg.get("config_taken_at") if reg else None
    return extensions


@router.get("/{company_id}/moh/available")
async def get_company_moh_available(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """MOH disponibles pour cette compagnie (globales + dédiées à son tenant)."""
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_available_moh(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.post("/{company_id}/moh", status_code=status.HTTP_201_CREATED)
async def upload_company_moh(
    company_id: uuid.UUID, name: str = Form(...), file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user),
):
    """Upload d'un fichier MOH dédié directement au tenant de cette compagnie
    (pas besoin de choisir la compagnie dans un menu -- déjà sur sa fiche)."""
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        raise HTTPException(status_code=400, detail="Cette compagnie n'a pas de tenant SIPV actif")
    try:
        content = await file.read()
        return await sipv_client.upload_moh(
            name, file.filename or "moh.wav", content, file.content_type, str(company.sipv_tenant_id),
        )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.get("/{company_id}/moh/selection")
async def get_company_moh_selection(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.get_moh_selection(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


class MohSelectionItemPayload(BaseModel):
    moh_file_id: uuid.UUID
    sort_order: int = 0


@router.put("/{company_id}/moh/selection")
async def set_company_moh_selection(company_id: uuid.UUID, items: list[MohSelectionItemPayload], db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        raise HTTPException(status_code=400, detail="Cette compagnie n'a pas de tenant SIPV actif")
    try:
        return await sipv_client.set_moh_selection(str(company.sipv_tenant_id), [i.model_dump(mode="json") for i in items])
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


# ── Internet et réseau du client (TASK-002.3) ─────────────────────────────────
# La compagnie qui fournit l'Internet / s'occupe du réseau, et son contact préféré : des liens vers leurs fiches,
# jamais une copie (téléphone, courriel lus en direct). La fiche du fournisseur montre les clients qui dépendent d'elle.
CONNECT_KINDS = {"internet": ("internet_company_id", "internet_contact_id", "Internet"),
                 "network": ("network_company_id", "network_contact_id", "Réseau")}


class ConnectivityIn(BaseModel):
    kind: str
    company_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None


async def _connect_side(db: AsyncSession, company_id, contact_id) -> dict | None:
    if not company_id:
        return None
    co = await db.get(Company, company_id)
    if not co:
        return None
    out = {"company": {"id": str(co.id), "name": co.name, "office_phone": co.office_phone}, "contact": None}
    if contact_id:
        ct = await db.get(Contact, contact_id)
        if ct:
            link = (await db.execute(select(ContactCompany).where(
                ContactCompany.company_id == company_id, ContactCompany.contact_id == contact_id))).scalar_one_or_none()
            out["contact"] = {"id": str(ct.id), "name": f"{ct.first_name} {ct.last_name}".strip(),
                              "phone": ct.phone, "extension": ct.extension, "mobile": ct.mobile,
                              "email": (link.email if link and link.email else None) or ct.email}
    return out


@router.get("/{company_id}/tabs")
async def get_company_tabs(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Onglets de la fiche selon ses pastilles, plus ceux qui ont des données (TASK-002.13, core/company_tabs.py)."""
    from app.core.company_tabs import visible_tabs
    out = await visible_tabs(db, company_id)
    if out is None:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    return out


@router.get("/{company_id}/payables")
async def get_company_payables(company_id: uuid.UUID, summary_only: bool = False, db: AsyncSession = Depends(get_db),
                               _: User = Depends(get_current_user)):
    """Comptes à payer de la fiche (TASK-002.13 étape 2) : factures de sa fiche fournisseur, paiements faits, avoirs et
    dépenses -- les mêmes données qu'Achats (rien de copié), regroupées sur la compagnie. Privilège « achats ».
    summary_only : seulement les totaux (carte « À payer » de Général), sans la liste."""
    from decimal import Decimal
    from sqlalchemy import or_
    from app.core import clock
    from app.models.purchases import Bill, Expense, Vendor, VendorCredit, VendorPayment, VendorPaymentAllocation
    from sqlalchemy.orm import noload
    from app.api.v1.endpoints.purchases import _bill_balances, _bill_out, _credit_out, _expense_out, _payments_out
    if not await db.get(Company, company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    v = (await db.execute(select(Vendor).where(Vendor.company_id == company_id))).scalar_one_or_none()
    empty = {"balance_due": 0.0, "overdue": 0.0, "overdue_count": 0, "oldest_overdue_days": 0, "credits_available": 0.0, "last_payment": None}
    if not v:
        return {"vendor": None, "summary": empty, "transactions": []}
    bills = (await db.execute(select(Bill).options(noload(Bill.lines)).where(Bill.vendor_id == v.id))).scalars().all()
    bal = await _bill_balances(db, [b.id for b in bills])
    # ses paiements, et les paiements groupés (sans fournisseur) qui règlent une de ses factures
    paid_bills = select(VendorPaymentAllocation.payment_id).where(VendorPaymentAllocation.bill_id.in_([b.id for b in bills]))
    pays = (await db.execute(select(VendorPayment).where(or_(VendorPayment.vendor_id == v.id, VendorPayment.id.in_(paid_bills))))).scalars().all()
    creds = (await db.execute(select(VendorCredit).where(VendorCredit.vendor_id == v.id))).scalars().all()
    exps = [] if summary_only else (await db.execute(select(Expense).where(Expense.vendor_id == v.id))).scalars().all()
    today = clock.today()
    rows, due, overdue, n_over, oldest = [], Decimal(0), Decimal(0), 0, 0
    for b in bills:
        o = _bill_out(b, bal.get(b.id, Decimal(0)))
        late = o["balance"] > 0.005 and bool(b.due_date) and b.due_date < today
        if o["status"] not in ("brouillon", "annulee"):
            due += Decimal(str(o["balance"]))
            if late:
                overdue += Decimal(str(o["balance"])); n_over += 1
                oldest = max(oldest, (today - b.due_date).days)
        rows.append({"kind": "bill", "id": o["id"], "date": o["bill_date"], "number": o["bill_number"], "status": o["status"],
                     "due_date": o["due_date"], "total": o["total"], "paid": o["paid"], "remaining": o["balance"], "overdue": late,
                     "recurring": bool(o["recurring_id"])})
    credits_left = Decimal(0)
    for c in creds:
        o = _credit_out(c)
        credits_left += Decimal(str(max(0.0, o["remaining"])))
        rows.append({"kind": "credit", "id": o["id"], "date": o["credit_date"], "number": o["credit_number"], "status": None,
                     "due_date": None, "total": o["total"], "paid": o["applied"], "remaining": o["remaining"], "overdue": False,
                     "description": o["description"]})
    mine = {str(b.id) for b in bills}
    for p, o in zip(pays, [] if summary_only else await _payments_out(db, pays)):
        allocs = o["allocations"] if p.vendor_id == v.id else [a for a in o["allocations"] if a["bill_id"] in mine]
        grouped = p.vendor_id != v.id         # paiement groupé : seulement la part qui règle ses factures
        amount = round(sum(a["amount"] for a in allocs), 2) if grouped else o["amount"]
        allocated = round(sum(a["amount"] for a in allocs), 2) if grouped else o["allocated"]
        rows.append({"kind": "payment", "id": o["id"], "date": o["payment_date"], "number": o["reference"], "status": o["method"],
                     "due_date": None, "total": amount, "paid": allocated, "remaining": round(amount - allocated, 2),
                     "overdue": False, "bills": [a["bill_number"] for a in allocs], "grouped": grouped,
                     "grouped_total": o["amount"] if grouped else None})
    for e in exps:
        o = _expense_out(e)
        rows.append({"kind": "expense", "id": o["id"], "date": o["expense_date"], "number": o["reference"], "status": o["paid_through"],
                     "due_date": None, "total": o["total"], "paid": o["total"], "remaining": 0.0, "overdue": False,
                     "description": o["description"] or o["category_name"]})
    rows.sort(key=lambda r: (r["date"] or today), reverse=True)
    last = max(pays, key=lambda p: p.payment_date, default=None)
    return {"vendor": {"id": str(v.id), "name": v.name, "is_active": v.is_active},
            "summary": {"balance_due": float(due), "overdue": float(overdue), "overdue_count": n_over, "oldest_overdue_days": oldest,
                        "credits_available": float(credits_left),
                        "last_payment": {"date": last.payment_date, "amount": float(last.amount), "method": last.method} if last else None},
            "transactions": [] if summary_only else rows}


@router.get("/{company_id}/email-recipients")
async def email_recipients(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Destinataires offerts quand on écrit un courriel depuis la fiche (Philippe, 2026-11-01 : « je veux que les noms
    des contacts apparaissent quand je clique sur le courriel à envoyer ») : contacts actifs de la compagnie avec leurs
    adresses (celle de travail chez cette compagnie, puis les leurs), puis les adresses générales de la compagnie."""
    from app.models.communication import ChannelType
    co = (await db.execute(select(Company).options(selectinload(Company.entity).selectinload(Entity.communication_channels))
                           .where(Company.id == company_id))).scalar_one_or_none()
    if not co:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    links = (await db.execute(select(ContactCompany).options(
        selectinload(ContactCompany.contact).selectinload(Contact.entity).selectinload(Entity.communication_channels),
        selectinload(ContactCompany.functions).selectinload(ContactCompanyFunction.function))
        .where(ContactCompany.company_id == company_id, ContactCompany.is_active.is_(True)))).scalars().all()
    out, seen = [], set()

    def add(name, email, note=None, contact_id=None):
        e = (email or "").strip()
        if not e or "@" not in e or e.lower() in seen:
            return
        seen.add(e.lower())
        out.append({"name": name, "email": e, "note": note, "contact_id": str(contact_id) if contact_id else None})

    for cc in sorted(links, key=lambda l: (not l.is_primary, (l.contact.first_name or "").lower(), (l.contact.last_name or "").lower())):
        c = cc.contact
        if not c or c.is_active is False:
            continue
        name = f"{c.first_name or ''} {c.last_name or ''}".strip()
        note = ", ".join(f.function.name for f in cc.functions) or None
        for e in [cc.email, c.email, c.email_other] + [ch.value for ch in (c.entity.communication_channels if c.entity else [])
                                                       if ch.channel_type == ChannelType.email and ch.is_active]:
            add(name, e, note, c.id)
    for ch in (co.entity.communication_channels if co.entity else []):
        if ch.channel_type == ChannelType.email and ch.is_active:
            add(co.name, ch.value, ch.label or "adresse de la compagnie")
    return out


@router.get("/{company_id}/specialties")
async def company_specialties(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Ce que les gens de la compagnie font (TASK-002.18, Philippe 2026-11-02 : « que les fonctions des contacts se voient dans
    l'entreprise, comme ça ça compléterait le profil, chaque contact ajouterait aux forces de l'entreprise sans doublon ») :
    les spécialisations de ses contacts actifs, une seule fois chacune, avec qui."""
    from app.models.function import Function
    rows = (await db.execute(select(Function, Contact).join(ContactCompanyFunction, ContactCompanyFunction.function_id == Function.id)
                             .join(ContactCompany, ContactCompany.id == ContactCompanyFunction.contact_company_id)
                             .join(Contact, Contact.id == ContactCompany.contact_id)
                             .where(ContactCompany.company_id == company_id, ContactCompany.is_active.is_not(False),
                                    Contact.is_active.is_not(False)))).all()
    out = {}
    for f, c in rows:
        e = out.setdefault(f.id, {"id": str(f.id), "name": f.name, "color": f.color, "contacts": []})
        e["contacts"].append({"id": str(c.id), "name": f"{c.first_name or ''} {c.last_name or ''}".strip()})
    return sorted(out.values(), key=lambda e: (-len(e["contacts"]), e["name"].lower()))


@router.get("/{company_id}/connectivity")
async def get_connectivity(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    co = await db.get(Company, company_id)
    if not co:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    deps = (await db.execute(select(Company).where(
        (Company.internet_company_id == company_id) | (Company.network_company_id == company_id)
    ).order_by(Company.name))).scalars().all()
    return {
        "internet": await _connect_side(db, co.internet_company_id, co.internet_contact_id),
        "network": await _connect_side(db, co.network_company_id, co.network_contact_id),
        "dependents": [{"id": str(d.id), "name": d.name, "is_active": d.is_active,
                        "roles": [k for k, (cf, _, _) in CONNECT_KINDS.items() if getattr(d, cf) == company_id]} for d in deps],
    }


@router.put("/{company_id}/connectivity")
async def set_connectivity(company_id: uuid.UUID, payload: ConnectivityIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if payload.kind not in CONNECT_KINDS:
        raise HTTPException(status_code=422, detail="Sorte inconnue (internet ou network)")
    co = await db.get(Company, company_id)
    if not co:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    company_field, contact_field, _ = CONNECT_KINDS[payload.kind]
    new_co = await db.get(Company, payload.company_id) if payload.company_id else None
    if payload.company_id and not new_co:
        raise HTTPException(status_code=422, detail="Compagnie introuvable")
    if payload.contact_id:
        if not payload.company_id:
            raise HTTPException(status_code=422, detail="Choisir d'abord la compagnie")
        if not (await db.execute(select(ContactCompany).where(
                ContactCompany.company_id == payload.company_id, ContactCompany.contact_id == payload.contact_id))).scalar_one_or_none():
            raise HTTPException(status_code=422, detail="Ce contact ne fait pas partie de cette compagnie")

    async def name_of(model, oid):
        if not oid:
            return None
        o = await db.get(model, oid)
        return (o.name if model is Company else f"{o.first_name} {o.last_name}".strip()) if o else str(oid)

    changes = [(company_field, getattr(co, company_field), payload.company_id, Company),
               (contact_field, getattr(co, contact_field), payload.contact_id, Contact)]
    for field, old, new, model in changes:
        if old == new:
            continue
        _log(db, company_id, current_user, "field_change", field_name=field,
             old_value=await name_of(model, old), new_value=await name_of(model, new))
        setattr(co, field, new)
    await db.commit()
    return await get_connectivity(company_id, db, current_user)


# ── Maison mère et succursales (TASK-002.4) ──────────────────────────────────

class GroupIn(BaseModel):
    parent_company_id: uuid.UUID | None = None     # None = pas une succursale
    bill_to_company_id: uuid.UUID | None = None    # None = facturée à elle-même
    confirm: bool = False                          # alerte de tenant acceptée


def _ref(c: Company | None) -> dict | None:
    return {"id": str(c.id), "name": c.name, "is_active": c.is_active} if c else None


@router.get("/{company_id}/group")
async def get_group(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    co = await db.get(Company, company_id)
    if not co:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    chain = await company_tree.ancestors(db, company_id)
    kids = (await db.execute(select(Company).where(Company.parent_company_id == company_id).order_by(Company.name))).scalars().all()
    holder = await company_tree.tenant_holder(db, company_id)
    out_kids = []
    for k in kids:
        sub = await company_tree.descendant_ids(db, k.id)
        out_kids.append({**_ref(k), "branches": len(sub), "own_tenant": company_tree.has_tenant(k),
                         "billed_here": k.bill_to_company_id == co.id})
    return {
        "parent": _ref(chain[0]) if chain else None,
        "ancestors": [_ref(a) for a in chain],
        "branches": out_kids,
        "bill_to": _ref(await db.get(Company, co.bill_to_company_id)) if co.bill_to_company_id else None,
        "tenant_holder": _ref(holder),
        "own_tenant": company_tree.has_tenant(co),
        "support_minutes_shared": co.support_minutes_shared,       # TASK-006.46
    }


class SupportSharingIn(BaseModel):
    shared: bool


@router.put("/{company_id}/support-sharing")
async def set_support_sharing(company_id: uuid.UUID, payload: SupportSharingIn, db: AsyncSession = Depends(get_db),
                              current_user: User = Depends(get_current_user)):
    """TASK-006.46 : partager (ou non) les minutes de support incluses avec la maison mère et les succursales."""
    co = await db.get(Company, company_id)
    if not co:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if co.support_minutes_shared != payload.shared:
        _log(db, company_id, current_user, "field_change", field_name="support_minutes_shared",
             old_value="oui" if co.support_minutes_shared else "non", new_value="oui" if payload.shared else "non")
        co.support_minutes_shared = payload.shared
        await db.commit()
    return await get_group(company_id, db, current_user)


@router.put("/{company_id}/group")
async def set_group(company_id: uuid.UUID, payload: GroupIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    co = await db.get(Company, company_id)
    if not co:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    warnings = await branches.set_parent(db, co, payload.parent_company_id, payload.bill_to_company_id, payload.confirm, current_user)
    await db.commit()
    return {**await get_group(company_id, db, current_user), "warnings": warnings}


class StatusChoiceIn(BaseModel):
    choice: str | None = None      # TASK-002.20 : choix du menu de la pastille (vide = à choisir plus tard)


@router.post("/{company_id}/statuses/{status_id}", status_code=status.HTTP_204_NO_CONTENT)
async def assign_status(company_id: uuid.UUID, status_id: uuid.UUID, payload: StatusChoiceIn | None = None,
                        db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id))
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    existing = (await db.execute(select(EntityStatus).where(EntityStatus.entity_id == company_id, EntityStatus.status_id == status_id))).scalar_one_or_none()
    st_obj = await db.get(Status, status_id)
    if not st_obj:
        raise HTTPException(status_code=404, detail="Pastille introuvable")
    choice = status_scope.check_choice(st_obj, payload.choice if payload else None)
    if existing:                     # déjà portée : changer le choix de son menu
        if payload is not None and existing.choice != choice:
            _log(db, company_id, current_user, "status_changed",
                 description=f"Pastille « {st_obj.name} » : {existing.choice or '(aucun choix)'} → {choice or '(aucun choix)'}")
            existing.choice = choice
            await db.commit()
        return
    await status_scope.check(db, [status_id], "companies")       # TASK-002.14
    db.add(EntityStatus(entity_id=company_id, status_id=status_id, choice=choice))
    _log(db, company_id, current_user, "status_added",
         description=f"Pastille « {st_obj.name}{f' · {choice}' if choice else ''} » ajoutée")
    if status_id == await vendors_core.supplier_status_id(db):    # TASK-044.6 : apparaît dans Achats -> Fournisseurs
        await db.flush()
        await vendors_core.ensure_vendor(db, await db.get(Company, company_id))
    await db.commit()


@router.delete("/{company_id}/statuses/{status_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_status(company_id: uuid.UUID, status_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(EntityStatus).where(EntityStatus.entity_id == company_id, EntityStatus.status_id == status_id))
    es = result.scalar_one_or_none()
    if es:
        st = await db.execute(select(Status).where(Status.id == status_id))
        st_obj = st.scalar_one_or_none()
        await db.delete(es)
        _log(db, company_id, current_user, "status_removed",
             description=f"Pastille « {st_obj.name if st_obj else status_id} » retirée")
        await db.commit()


@router.post("/{company_id}/addresses", status_code=status.HTTP_201_CREATED)
async def add_address(company_id: uuid.UUID, payload: dict, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id))
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    db.add(Address(entity_id=company_id, **payload))
    addr_type = payload.get("address_type", "")
    _log(db, company_id, current_user, "address_added",
         description=f"Adresse ({addr_type}) ajoutée")
    await db.flush()
    warning = None
    co = await db.get(Company, company_id)
    if co.parent_company_id or await branches.branch_site(db, company_id):   # TASK-002.4 : son adresse 911 suit
        warning = await branches.sync_branch_site(db, co)
    await db.commit()
    return {"ok": True, "warning": warning}


@router.post("/{company_id}/communications", status_code=status.HTTP_201_CREATED)
async def add_communication(company_id: uuid.UUID, payload: dict, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id))
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if payload.get("channel_type") == "email":              # TASK-003.10
        try:
            payload["value"] = email_format.valid(payload.get("value"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    db.add(CommunicationChannel(entity_id=company_id, **payload))
    channel_type = payload.get("channel_type", "")
    value = payload.get("value", "")
    _log(db, company_id, current_user, "communication_added",
         description=f"Coordonnée {channel_type} « {value} » ajoutée")
    await db.commit()
    return {"ok": True}


@router.delete("/{company_id}/communications/{comm_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_communication(company_id: uuid.UUID, comm_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(CommunicationChannel).where(
        CommunicationChannel.id == comm_id, CommunicationChannel.entity_id == company_id
    ))
    comm = result.scalar_one_or_none()
    if not comm:
        raise HTTPException(status_code=404, detail="Coordonnée introuvable")
    channel_type, value = comm.channel_type, comm.value
    await db.delete(comm)
    _log(db, company_id, current_user, "communication_removed",
         description=f"Coordonnée {channel_type} « {value} » retirée")
    await db.commit()


@router.post("/{company_id}/communications/{comm_id}/set-office-phone", response_model=CompanyOut)
async def set_office_phone(company_id: uuid.UUID, comm_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id))
    company = result.scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")

    comms = await db.execute(select(CommunicationChannel).where(
        CommunicationChannel.entity_id == company_id, CommunicationChannel.channel_type == "phone"
    ))
    channels = comms.scalars().all()
    target = next((ch for ch in channels if ch.id == comm_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Numéro introuvable")

    for ch in channels:
        ch.is_primary = (ch.id == comm_id)

    old_value = company.office_phone
    if str(old_value) != str(target.value):
        _log(db, company_id, current_user, "field_change",
             field_name="office_phone",
             old_value=old_value,
             new_value=target.value)
    company.office_phone = target.value
    await db.commit()

    result = await db.execute(select(Company).where(Company.id == company_id).options(*_load_opts()))
    return _build_company_out(result.scalar_one())


@router.post("/{company_id}/contacts", status_code=status.HTTP_201_CREATED)
async def link_contact(company_id: uuid.UUID, payload: ContactCompanyLink, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Company).where(Company.id == company_id))
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Compagnie introuvable")

    existing = await db.execute(select(ContactCompany).where(
        ContactCompany.company_id == company_id,
        ContactCompany.contact_id == payload.contact_id
    ))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Ce contact est déjà lié à cette compagnie")

    cc = ContactCompany(contact_id=payload.contact_id, company_id=company_id, email=payload.email, is_primary=payload.is_primary)
    db.add(cc)
    await db.flush()

    for fid in payload.function_ids:
        db.add(ContactCompanyFunction(contact_company_id=cc.id, function_id=fid))

    ct = await db.execute(select(Contact).where(Contact.id == payload.contact_id))
    ct_obj = ct.scalar_one_or_none()
    contact_name = f"{ct_obj.first_name} {ct_obj.last_name}" if ct_obj else str(payload.contact_id)
    _log(db, company_id, current_user, "contact_linked",
         description=f"Contact « {contact_name} » lié")
    from app.core import portal_perms                      # TASK-017.4
    await db.flush()
    await portal_perms.sync_contact(db, payload.contact_id)
    await db.commit()
    return {"ok": True, "contact_company_id": str(cc.id)}


class BillingContactIn(BaseModel):
    ajouter: list[str] = []          # adresses : pastille ajoutee (contact relie ou cree au besoin)
    enlever: list[uuid.UUID] = []    # contacts : pastille enlevee


@router.get("/{company_id}/billing-contact")
async def billing_contact_status(company_id: uuid.UUID, emails: str | None = None, db: AsyncSession = Depends(get_db),
                                 _: User = Depends(get_current_user)):
    """TASK-042.26 / 005.35 : adresses proposees pour une facture (« defauts ») et, pour les adresses donnees (separees par
    des virgules), l'etat de chacune et les contacts « comptes payables » laisses hors de la liste."""
    from app.core import billing_contact
    if not await db.get(Company, company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    return await billing_contact.check(db, company_id, [e for e in (emails or "").split(",") if e.strip()])


@router.post("/{company_id}/billing-contact")
async def billing_contact_apply(company_id: uuid.UUID, payload: BillingContactIn, db: AsyncSession = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    """TASK-042.26 / 005.35 : pastille « comptes payables » ajoutee aux adresses choisies, enlevee aux contacts choisis."""
    from app.core import billing_contact
    done = []
    try:
        for e in payload.ajouter:
            done.append(await billing_contact.apply(db, company_id, e, "ajouter"))
        for cid in payload.enlever:
            done.append(await billing_contact.remove(db, company_id, cid))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if done:
        _log(db, company_id, current_user, "billing_contact", description=("Comptes payables : " + " ; ".join(done))[:500])
    await db.commit()
    return {"ok": True, "fait": done}


@router.patch("/{company_id}/contacts/{contact_id}")
async def update_contact_link(company_id: uuid.UUID, contact_id: uuid.UUID, payload: ContactCompanyUpdate, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(ContactCompany).options(
        selectinload(ContactCompany.functions)
    ).where(ContactCompany.company_id == company_id, ContactCompany.contact_id == contact_id))
    cc = result.scalar_one_or_none()
    if not cc:
        raise HTTPException(status_code=404, detail="Lien introuvable")
    if payload.email is not None:
        cc.email = payload.email or None
    if payload.is_primary is not None:
        cc.is_primary = payload.is_primary
    if payload.is_active is not None:
        cc.is_active = payload.is_active
    if payload.function_ids is not None:
        for f in cc.functions:
            await db.delete(f)
        await db.flush()
        for fid in payload.function_ids:
            db.add(ContactCompanyFunction(contact_company_id=cc.id, function_id=fid))
    if payload.function_ids is not None or payload.is_active is not None:    # TASK-017.4 : privilèges du portail
        from app.core import portal_perms
        await db.flush()
        await portal_perms.sync_contact(db, contact_id)
    await db.commit()
    return {"ok": True}


@router.delete("/{company_id}/contacts/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_contact(company_id: uuid.UUID, contact_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(ContactCompany).where(
        ContactCompany.company_id == company_id,
        ContactCompany.contact_id == contact_id
    ))
    cc = result.scalar_one_or_none()
    if cc:
        ct = await db.execute(select(Contact).where(Contact.id == contact_id))
        ct_obj = ct.scalar_one_or_none()
        contact_name = f"{ct_obj.first_name} {ct_obj.last_name}" if ct_obj else str(contact_id)
        await db.delete(cc)
        _log(db, company_id, current_user, "contact_unlinked",
             description=f"Contact « {contact_name} » retiré")
        await db.commit()


# ── Photos d'installation (TASK-024) ────────────────────────────────────────────

PHOTO_UPLOAD_DIR = Path("/home/simpleip/erpcrm/backend/uploads/installation_photos")
PHOTO_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
PHOTO_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.heic')


class PhotoOut(BaseModel):
    id: uuid.UUID
    url: str
    caption: str | None
    uploaded_by: str | None
    created_at: datetime
    ticket_id: uuid.UUID | None = None        # TASK-024.2 : image gardée pour ce ticket (ne se retire pas ici)
    ticket_number: str | None = None

    model_config = {"from_attributes": True}


def _photo_out(p: InstallationPhoto, ticket=None) -> PhotoOut:
    return PhotoOut(
        id=p.id, url=f"/uploads/installation_photos/{p.filename}", caption=p.caption,
        uploaded_by=p.uploaded_by.full_name if p.uploaded_by else None, created_at=p.created_at,
        ticket_id=ticket[0] if ticket else None, ticket_number=ticket[1] if ticket else None,
    )


@router.get("/{company_id}/photos", response_model=list[PhotoOut])
async def list_photos(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(
        select(InstallationPhoto).options(selectinload(InstallationPhoto.uploaded_by))
        .where(InstallationPhoto.company_id == company_id).order_by(InstallationPhoto.created_at.desc())
    )
    photos = result.scalars().all()
    from app.models.ticket import Ticket, TicketAttachment, TicketMessage
    links = {f[len("photo:"):]: (tid, num) for f, tid, num in (await db.execute(
        select(TicketAttachment.filename, Ticket.id, Ticket.number).join(TicketMessage, TicketMessage.id == TicketAttachment.message_id)
        .join(Ticket, Ticket.id == TicketMessage.ticket_id).where(Ticket.company_id == company_id, TicketAttachment.filename.like("photo:%")))).all()}
    return [_photo_out(p, links.get(p.filename)) for p in photos]


@router.post("/{company_id}/photos", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
async def upload_photo(
    company_id: uuid.UUID, file: UploadFile = File(...), caption: str | None = Form(None),
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Company).where(Company.id == company_id))
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in PHOTO_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Format non supporté")
    photo_id = uuid.uuid4()
    filename = f"{photo_id}{ext}"
    dest = PHOTO_UPLOAD_DIR / filename
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    p = InstallationPhoto(id=photo_id, company_id=company_id, filename=filename, caption=caption, uploaded_by_id=current_user.id)
    db.add(p)
    _log(db, company_id, current_user, "photo_added", description=caption or "Photo d'installation ajoutée")
    await db.commit()
    result = await db.execute(select(InstallationPhoto).options(selectinload(InstallationPhoto.uploaded_by)).where(InstallationPhoto.id == photo_id))
    return _photo_out(result.scalar_one())


@router.delete("/{company_id}/photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_photo(company_id: uuid.UUID, photo_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(InstallationPhoto).where(InstallationPhoto.id == photo_id, InstallationPhoto.company_id == company_id))
    p = result.scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail="Photo introuvable")
    # TASK-024.2 : une image d'un ticket est gardée ici ; la retirer briserait le ticket -> on le dit
    from app.models.ticket import Ticket, TicketAttachment, TicketMessage
    used = (await db.execute(select(Ticket.number).join(TicketMessage, TicketMessage.ticket_id == Ticket.id)
                             .join(TicketAttachment, TicketAttachment.message_id == TicketMessage.id)
                             .where(TicketAttachment.filename == "photo:" + p.filename).limit(1))).scalar()
    if used:
        raise HTTPException(status_code=400, detail=f"Cette image est dans le ticket {used} : retire-la du ticket d'abord")
    path = PHOTO_UPLOAD_DIR / p.filename
    if path.exists():
        path.unlink()
    await db.delete(p)
    _log(db, company_id, current_user, "photo_removed", description="Photo d'installation retirée")
    await db.commit()


# ── Groupes d'appel (ring groups) — TASK-023.21 ────────────────────────────────
# Section separee dans l'onglet Telephonie de la fiche compagnie, demande explicite
# de l'utilisateur (2026-07-24) : "groupes d'appel, paging et pickup, 3 sections
# separees".

class RingGroupPayload(BaseModel):
    name: str
    extension: str
    ring_strategy: str = "simultaneous"
    ring_time: int = 20
    no_answer_destination: str | None = None
    confirm_before_answer: bool = False
    schedule_id: uuid.UUID | None = None

class RingGroupUpdatePayload(BaseModel):
    name: str | None = None
    ring_strategy: str | None = None
    ring_time: int | None = None
    no_answer_destination: str | None = None
    is_active: bool | None = None
    confirm_before_answer: bool | None = None
    schedule_id: uuid.UUID | None = None

class RingGroupMemberPayload(BaseModel):
    extension_id: uuid.UUID
    priority: int = 0
    ring_order: int = 0
    temporarily_excluded: bool = False

class RingGroupMemberUpdatePayload(BaseModel):
    priority: int | None = None
    ring_order: int | None = None
    temporarily_excluded: bool | None = None

class RingGroupFailoverStepPayload(BaseModel):
    step_order: int | None = None
    destination_type: str
    destination: str
    ring_seconds: int | None = None

class RingGroupFailoverStepUpdatePayload(BaseModel):
    step_order: int | None = None
    destination_type: str | None = None
    destination: str | None = None
    ring_seconds: int | None = None

class ParkingLotPayload(BaseModel):
    name: str
    park_extension: str = "700"
    parking_slots_start: int = 701
    parking_slots_end: int = 720
    timeout_seconds: int = 120
    return_extension: str | None = None
    timeout_return_mode: str = "parker"
    announce_slot: bool = False

class ParkingLotUpdatePayload(BaseModel):
    name: str | None = None
    park_extension: str | None = None
    parking_slots_start: int | None = None
    parking_slots_end: int | None = None
    timeout_seconds: int | None = None
    return_extension: str | None = None
    timeout_return_mode: str | None = None
    announce_slot: bool | None = None


async def _company_tenant_id(company_id: uuid.UUID, db: AsyncSession) -> str:
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        raise HTTPException(status_code=400, detail="Cette compagnie n'a pas de tenant SIPV actif")
    return str(company.sipv_tenant_id)


@router.get("/{company_id}/ivrs")
async def list_company_ivrs(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_ivrs(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.get("/{company_id}/queues")
async def list_company_queues(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_queues(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.get("/{company_id}/ring-groups")
async def list_company_ring_groups(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_ring_groups(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.post("/{company_id}/ring-groups", status_code=status.HTTP_201_CREATED)
async def create_company_ring_group(company_id: uuid.UUID, payload: RingGroupPayload, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        return await sipv_client.create_ring_group(tenant_id, members=[], **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/{company_id}/ring-groups/{rg_id}")
async def update_company_ring_group(company_id: uuid.UUID, rg_id: uuid.UUID, payload: RingGroupUpdatePayload, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    try:
        return await sipv_client.update_ring_group(str(rg_id), **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/ring-groups/{rg_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company_ring_group(company_id: uuid.UUID, rg_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    try:
        await sipv_client.delete_ring_group(str(rg_id))
    except httpx.HTTPError as e:
        raise _forward_sipv_error(e)  # TASK-S065 : refus « encore utilisé par … » affiché tel quel


def _forward_sipv_error(e: httpx.HTTPError) -> HTTPException:
    """Propage le message reel de SIPV (ex. collisions de numerotation) plutot
    qu'un generique 'SIPV injoignable' -- utile surtout pour create/update
    ParkingLot ou le validateur central donne un detail exploitable."""
    if isinstance(e, httpx.HTTPStatusError):
        detail = "SIPV injoignable"
        try:
            detail = e.response.json().get("detail", detail)
        except Exception:
            pass
        return HTTPException(status_code=e.response.status_code if e.response.status_code < 500 else 502, detail=detail)
    return HTTPException(status_code=502, detail="SIPV injoignable")


@router.get("/{company_id}/parking-lots")
async def list_company_parking_lots(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_parking_lots(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.post("/{company_id}/parking-lots", status_code=status.HTTP_201_CREATED)
async def create_company_parking_lot(company_id: uuid.UUID, payload: ParkingLotPayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        return await sipv_client.create_parking_lot(tenant_id, **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise _forward_sipv_error(e)


@router.put("/{company_id}/parking-lots/{lot_id}")
async def update_company_parking_lot(company_id: uuid.UUID, lot_id: uuid.UUID, payload: ParkingLotUpdatePayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.update_parking_lot(str(lot_id), **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError as e:
        raise _forward_sipv_error(e)


@router.delete("/{company_id}/parking-lots/{lot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company_parking_lot(company_id: uuid.UUID, lot_id: uuid.UUID, _: User = Depends(get_current_user)):
    try:
        await sipv_client.delete_parking_lot(str(lot_id))
    except httpx.HTTPError as e:
        raise _forward_sipv_error(e)  # TASK-S065


@router.post("/{company_id}/ring-groups/{rg_id}/members", status_code=status.HTTP_201_CREATED)
async def add_company_ring_group_member(company_id: uuid.UUID, rg_id: uuid.UUID, payload: RingGroupMemberPayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.add_ring_group_member(str(rg_id), **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/{company_id}/ring-groups/members/{member_id}")
async def update_company_ring_group_member(company_id: uuid.UUID, member_id: uuid.UUID, payload: RingGroupMemberUpdatePayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.update_ring_group_member(str(member_id), **payload.model_dump(exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/ring-groups/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_company_ring_group_member(company_id: uuid.UUID, member_id: uuid.UUID, _: User = Depends(get_current_user)):
    try:
        await sipv_client.remove_ring_group_member(str(member_id))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# TASK-S051 : chaine de destinations de secours illimitee (remplace no_answer_destination,
# jamais reellement cable dans le dialplan cote SIPV -- voir TASKSIPV.md TASK-S051).
@router.post("/{company_id}/ring-groups/{rg_id}/failover-steps", status_code=status.HTTP_201_CREATED)
async def add_company_ring_group_failover_step(company_id: uuid.UUID, rg_id: uuid.UUID, payload: RingGroupFailoverStepPayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.add_ring_group_failover_step(str(rg_id), **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/{company_id}/ring-groups/failover-steps/{step_id}")
async def update_company_ring_group_failover_step(company_id: uuid.UUID, step_id: uuid.UUID, payload: RingGroupFailoverStepUpdatePayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.update_ring_group_failover_step(str(step_id), **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/ring-groups/failover-steps/{step_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_company_ring_group_failover_step(company_id: uuid.UUID, step_id: uuid.UUID, _: User = Depends(get_current_user)):
    try:
        await sipv_client.remove_ring_group_failover_step(str(step_id))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Pickup group (interception) — TASK-023.22, section separee ────────────────
class PickupGroupUpdatePayload(BaseModel):
    pickup_group: str | None = None
    can_intercept_calls: bool | None = None


@router.put("/{company_id}/extensions/{extension_id}/pickup-group")
async def update_extension_pickup_group(company_id: uuid.UUID, extension_id: uuid.UUID, payload: PickupGroupUpdatePayload, _: User = Depends(get_current_user)):
    """Assigne/retire un poste d'un groupe d'interception (pickup_group, deja
    existant sur SIPExtension depuis S007.2 -- pas de nouveau modele necessaire)."""
    try:
        return await sipv_client.update_extension(str(extension_id), **payload.model_dump(exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


class ExtensionActivePayload(BaseModel):
    is_active: bool


@router.put("/{company_id}/extensions/{extension_id}/active")
async def update_extension_active(company_id: uuid.UUID, extension_id: uuid.UUID, payload: ExtensionActivePayload, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Active/desactive un poste -- meme principe que la case a cocher Actif
    d'un DID (TASK-023.31), demande Philippe 2026-08-07."""
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    try:
        return await sipv_client.update_extension(str(extension_id), is_active=payload.is_active)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Groupes de pickup nommes — TASK-023.15.1 : "+Ajouter" cree le groupe (vide),
# on assigne ensuite les postes dedans (meme principe que les groupes d'appel),
# au lieu de taper le meme nom en texte libre sur chaque poste.
class PickupGroupPayload(BaseModel):
    name: str

class PickupGroupRenamePayload(BaseModel):
    name: str | None = None
    is_active: bool | None = None


@router.get("/{company_id}/pickup-groups")
async def list_company_pickup_groups(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_pickup_groups(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.post("/{company_id}/pickup-groups", status_code=status.HTTP_201_CREATED)
async def create_company_pickup_group(company_id: uuid.UUID, payload: PickupGroupPayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        return await sipv_client.create_pickup_group(tenant_id, name=payload.name)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/{company_id}/pickup-groups/{group_id}")
async def update_company_pickup_group(company_id: uuid.UUID, group_id: uuid.UUID, payload: PickupGroupRenamePayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.update_pickup_group(str(group_id), **payload.model_dump(exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/pickup-groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company_pickup_group(company_id: uuid.UUID, group_id: uuid.UUID, _: User = Depends(get_current_user)):
    try:
        await sipv_client.delete_pickup_group(str(group_id))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Groupe de paging — TASK-023.24, 3e section separee (ring group / pickup / paging) ─
class PagingGroupPayload(BaseModel):
    name: str
    extension: str
    mode: str = "unidirectional"
    multicast_address: str | None = None
    multicast_port: int | None = None

class PagingGroupUpdatePayload(BaseModel):
    name: str | None = None
    extension: str | None = None
    mode: str | None = None
    multicast_address: str | None = None
    multicast_port: int | None = None
    is_active: bool | None = None

class PagingGroupMemberPayload(BaseModel):
    extension_id: uuid.UUID
    can_send: bool = True
    can_receive: bool = True

class PagingGroupMemberUpdatePayload(BaseModel):
    can_send: bool | None = None
    can_receive: bool | None = None


@router.get("/{company_id}/paging-groups")
async def list_company_paging_groups(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_paging_groups(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


@router.post("/{company_id}/paging-groups", status_code=status.HTTP_201_CREATED)
async def create_company_paging_group(company_id: uuid.UUID, payload: PagingGroupPayload, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        return await sipv_client.create_paging_group(tenant_id, **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/{company_id}/paging-groups/{pg_id}")
async def update_company_paging_group(company_id: uuid.UUID, pg_id: uuid.UUID, payload: PagingGroupUpdatePayload, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    try:
        return await sipv_client.update_paging_group(str(pg_id), **payload.model_dump(mode="json", exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/paging-groups/{pg_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company_paging_group(company_id: uuid.UUID, pg_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    try:
        await sipv_client.delete_paging_group(str(pg_id))
    except httpx.HTTPError as e:
        raise _forward_sipv_error(e)  # TASK-S065


@router.post("/{company_id}/paging-groups/{pg_id}/members", status_code=status.HTTP_201_CREATED)
async def add_company_paging_group_member(company_id: uuid.UUID, pg_id: uuid.UUID, payload: PagingGroupMemberPayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.add_paging_group_member(str(pg_id), **payload.model_dump(mode="json"))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")


@router.put("/{company_id}/paging-groups/members/{member_id}")
async def update_company_paging_group_member(company_id: uuid.UUID, member_id: uuid.UUID, payload: PagingGroupMemberUpdatePayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.update_paging_group_member(str(member_id), **payload.model_dump(exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/paging-groups/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_company_paging_group_member(company_id: uuid.UUID, member_id: uuid.UUID, _: User = Depends(get_current_user)):
    try:
        await sipv_client.remove_paging_group_member(str(member_id))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Modeles de provisionnement (TASK-051, 2026-10-14) — Telephonie -> Provisionnement ─────────────────────
async def _provisioning(method: str, path: str, json: dict | None = None, params: dict | None = None):
    try:
        code, data = await sipv_client.provisioning(method, path, json, params)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")
    if code in (404, 422):
        raise HTTPException(status_code=code, detail=(data or {}).get("detail") if isinstance(data, dict) else data)
    return data


async def _company_tenant(db: AsyncSession, company_id: uuid.UUID) -> str | None:
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    return str(company.sipv_tenant_id) if company.sipv_enabled and company.sipv_tenant_id else None


@router.get("/{company_id}/button-templates")
async def list_company_button_templates(company_id: uuid.UUID, phone_model_id: uuid.UUID | None = None, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _company_tenant(db, company_id)
    if not tenant_id:
        return []
    return await _provisioning("GET", f"/button-templates/tenant/{tenant_id}",
                               params={"phone_model_id": str(phone_model_id)} if phone_model_id else None)


@router.post("/{company_id}/button-templates", status_code=status.HTTP_201_CREATED)
async def create_company_button_template(company_id: uuid.UUID, payload: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _company_tenant(db, company_id)
    if not tenant_id:
        raise HTTPException(status_code=422, detail="Cette compagnie n'a pas de tenant téléphonique actif")
    return await _provisioning("POST", f"/button-templates/tenant/{tenant_id}", payload)


@router.put("/{company_id}/button-templates/{template_id}")
async def update_company_button_template(company_id: uuid.UUID, template_id: uuid.UUID, payload: dict, _: User = Depends(get_current_user)):
    return await _provisioning("PUT", f"/button-templates/{template_id}", payload)


@router.delete("/{company_id}/button-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company_button_template(company_id: uuid.UUID, template_id: uuid.UUID, _: User = Depends(get_current_user)):
    await _provisioning("DELETE", f"/button-templates/{template_id}")


@router.get("/{company_id}/key-catalog/{model_id}")
async def get_company_key_catalog(company_id: uuid.UUID, model_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Touches, modes et boutons sous l'ecran offerts pour un modele de telephone (gabarit officiel, lu de SIPV), et les
    valeurs Simple IP qui remplissent un nouveau modele de provisionnement."""
    tenant_id = await _company_tenant(db, company_id)
    return await _provisioning("GET", f"/key-catalog/{model_id}", params={"tenant_id": tenant_id} if tenant_id else None)


@router.get("/{company_id}/extensions/{extension_id}/phone")
async def get_extension_phone(company_id: uuid.UUID, extension_id: uuid.UUID, _: User = Depends(get_current_user)):
    """Telephone physique attribue a ce poste -- utilise pour resoudre un numero de
    poste vers un phone_id avant d'appliquer un template (TASK-023.26)."""
    try:
        return await sipv_client.get_phone_by_extension(str(extension_id))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Options telephonie -- defauts compagnie (TASK-S011.5) ──────────────────────
# Style "Options" UCM : seules les cles ajoutees ici apparaissent sur la fiche
# compagnie. S'applique a tous les postes de la compagnie sauf override contact
# (ProvisionedPhone.extra_config, voir contacts.py).

class PhoneOptionsPayload(BaseModel):
    phone_option_defaults: dict | None = None
    selected_tenant_template_ids: list[uuid.UUID] | None = None  # TASK-S044.2
    selected_global_template_ids: list[uuid.UUID] | None = None  # TASK-S044.2
    moh_shuffle: bool | None = None  # TASK-S033.2


def _phone_options_out(tenant: dict) -> dict:
    return {
        "phone_option_defaults": tenant.get("phone_option_defaults") or {},
        "selected_tenant_template_ids": tenant.get("selected_tenant_template_ids") or [],
        "selected_global_template_ids": tenant.get("selected_global_template_ids") or [],
        "moh_shuffle": tenant.get("moh_shuffle", True),
    }


@router.get("/{company_id}/phone-options")
async def get_company_phone_options(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return _phone_options_out({})
    try:
        tenant = await sipv_client.get_tenant(str(company.sipv_tenant_id))
        return _phone_options_out(tenant)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.put("/{company_id}/phone-options")
async def update_company_phone_options(company_id: uuid.UUID, payload: PhoneOptionsPayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _company_tenant_id(company_id, db)
    data = payload.model_dump(exclude_unset=True)
    for k in ("selected_tenant_template_ids", "selected_global_template_ids"):
        if k in data and data[k] is not None:
            data[k] = [str(x) for x in data[k]]
    try:
        tenant = await sipv_client.update_tenant(tenant_id, **data)
        return _phone_options_out(tenant)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Tenant/Tenant-Model Templates -- chaine d'heritage a 5 niveaux (TASK-S044/
# TASK-S044.1) -- "Template de tenant" est maintenant une bibliotheque PAR
# SERVEUR (creee dans Serveur, voir server.py), plus geree ici : Compagnie ne
# fait plus que LISTER les templates disponibles pour son serveur (pour le
# picker) + choisir lequel via phone-options ci-dessous
# (Tenant.selected_tenant_template_id). "Template par modele" reste par
# contre cree ICI (scope compagnie), confirme correct par Philippe.
class TemplatePayload(BaseModel):
    name: str
    description: str | None = None
    options: dict = {}
    is_default: bool = False
    is_active: bool = True

class TemplateUpdatePayload(BaseModel):
    name: str | None = None
    description: str | None = None
    options: dict | None = None
    is_default: bool | None = None
    is_active: bool | None = None


@router.get("/{company_id}/tenant-templates")
async def list_company_tenant_templates(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Bibliotheque de templates disponibles pour le serveur de cette compagnie
    (lecture seule ici -- creation/edition dans Serveur, voir server.py)."""
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        tenant = await sipv_client.get_tenant(tenant_id)
        if not tenant.get("server_id"):
            return []
        return await sipv_client.list_tenant_templates(tenant["server_id"])
    except httpx.HTTPError:
        return []


@router.get("/{company_id}/global-templates")
async def list_company_global_templates(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Global Templates du serveur de cette compagnie (TASK-S044.2) -- pour que
    la compagnie puisse en choisir des SUPPLEMENTAIRES en plus de celui
    is_default (automatique). Lecture seule ici -- creation dans Serveur."""
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        tenant = await sipv_client.get_tenant(tenant_id)
        if not tenant.get("server_id"):
            return []
        return await sipv_client.list_global_templates(tenant["server_id"])
    except httpx.HTTPError:
        return []


@router.get("/{company_id}/tenant-model-templates")
async def list_company_tenant_model_templates(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return []
    try:
        return await sipv_client.list_tenant_model_templates(str(company.sipv_tenant_id))
    except httpx.HTTPError:
        return []


class TenantModelTemplatePayload(TemplatePayload):
    phone_model_id: uuid.UUID


@router.post("/{company_id}/tenant-model-templates", status_code=status.HTTP_201_CREATED)
async def create_company_tenant_model_template(company_id: uuid.UUID, payload: TenantModelTemplatePayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _company_tenant_id(company_id, db)
    try:
        return await sipv_client.create_tenant_model_template(tenant_id=tenant_id, phone_model_id=str(payload.phone_model_id), **payload.model_dump(exclude={"phone_model_id"}))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.put("/{company_id}/tenant-model-templates/{template_id}")
async def update_company_tenant_model_template(company_id: uuid.UUID, template_id: uuid.UUID, payload: TemplateUpdatePayload, _: User = Depends(get_current_user)):
    try:
        return await sipv_client.update_tenant_model_template(str(template_id), **payload.model_dump(exclude_unset=True))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


@router.delete("/{company_id}/tenant-model-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company_tenant_model_template(company_id: uuid.UUID, template_id: uuid.UUID, _: User = Depends(get_current_user)):
    try:
        await sipv_client.delete_tenant_model_template(str(template_id))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="SIPV injoignable")


# ── Succursales (company_sites) -- ERPCRM maitre, synchronise vers SIPV
# (E911Address), TASK-S010.4. Remplace l'ancien proxy direct SIPV : la sync
# est bloquante (comme toggle_sipv_tenant/_company_tenant_id) -- si SIPV ne
# repond pas, rien n'est sauvegarde d'aucun cote, jamais d'etat divergent.
class SitePayload(BaseModel):
    label: str
    civic_number: str
    street_name: str
    unit: str | None = None
    city: str
    province: str
    postal_code: str
    country: str = "CA"
    billing_contact_id: uuid.UUID | None = None
    billing_email: str | None = None
    notes: str | None = None
    is_primary: bool = False

    check_courriel = field_validator("billing_email")(lambda cls, v: email_format.valid(v))  # TASK-003.10


class SiteUpdatePayload(BaseModel):
    label: str | None = None
    civic_number: str | None = None
    street_name: str | None = None
    unit: str | None = None
    city: str | None = None
    province: str | None = None
    postal_code: str | None = None
    billing_contact_id: uuid.UUID | None = None
    clear_billing_contact: bool = False
    billing_email: str | None = None
    notes: str | None = None
    is_active: bool | None = None
    is_primary: bool | None = None

    check_courriel = field_validator("billing_email")(lambda cls, v: email_format.valid(v))  # TASK-003.10


class SiteOut(BaseModel):
    id: uuid.UUID
    company_id: uuid.UUID
    label: str
    civic_number: str
    street_name: str
    unit: str | None
    city: str
    province: str
    postal_code: str
    country: str
    billing_contact_id: uuid.UUID | None
    billing_contact_label: str | None
    billing_email: str | None
    notes: str | None
    is_active: bool
    is_primary: bool
    branch_company_id: uuid.UUID | None = None
    branch_company_name: str | None = None


def _site_out(s: CompanySite) -> SiteOut:
    contact = s.billing_contact
    return SiteOut(id=s.id, company_id=s.company_id, label=s.label, civic_number=s.civic_number,
                   street_name=s.street_name, unit=s.unit, city=s.city, province=s.province,
                   postal_code=s.postal_code, country=s.country, billing_contact_id=s.billing_contact_id,
                   billing_contact_label=f"{contact.first_name} {contact.last_name}".strip() if contact else None,
                   billing_email=s.billing_email, notes=s.notes, is_active=s.is_active, is_primary=s.is_primary,
                   branch_company_id=s.branch_company_id,
                   branch_company_name=s.branch_company.name if s.branch_company_id and s.branch_company else None)


async def _unset_other_primaries(company_id: uuid.UUID, keep_site_id: uuid.UUID, db: AsyncSession):
    """Une seule succursale principale a la fois par compagnie."""
    result = await db.execute(select(CompanySite).where(CompanySite.company_id == company_id, CompanySite.id != keep_site_id, CompanySite.is_primary == True))
    for other in result.scalars().all():
        other.is_primary = False


async def _apply_billing_email_to_contact(contact_id: uuid.UUID | None, email: str | None, db: AsyncSession):
    """Si un courriel de facturation different de ceux deja connus est saisi
    pour un contact existant, l'ajoute dans "Autre courriel" du contact plutot
    que de le laisser seulement sur la succursale (demande Philippe 2026-08-05)."""
    if not contact_id or not email:
        return
    contact = await db.get(Contact, contact_id)
    if not contact or email == contact.email or email == contact.email_other:
        return
    contact.email_other = email


@router.get("/{company_id}/sites", response_model=list[SiteOut])
async def list_company_sites(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    await ensure_primary_site(company_id, db)
    result = await db.execute(
        select(CompanySite).options(selectinload(CompanySite.billing_contact), selectinload(CompanySite.branch_company))
        .where(CompanySite.company_id == company_id).order_by(CompanySite.label)
    )
    return [_site_out(s) for s in result.scalars().all()]


async def _sync_site_if_sipv(company_id: uuid.UUID, site_id: uuid.UUID, fields: dict, db: AsyncSession) -> uuid.UUID | None:
    """Copie 911 (E911Address SIPV) d'une succursale, seulement si la compagnie a un
    tenant SIPV actif -- bloquant dans ce cas (rien d'ecrit si SIPV ne repond pas).
    Sans SIPV, la succursale reste purement ERPCRM (facturation, multi-site) et sera
    envoyee au 911 a l'activation du tenant (voir toggle_sipv_tenant). Retourne l'id SIPV ou None."""
    company = await db.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    if not company.sipv_enabled or not company.sipv_tenant_id:
        return None
    try:
        result = await sipv_client.sync_site(
            tenant_id=str(company.sipv_tenant_id), erpcrm_site_id=str(site_id), **fields,
        )
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"SIPV injoignable : {e}")
    return uuid.UUID(result["e911_address_id"])


def _site_sync_fields(s, is_active: bool | None = None) -> dict:
    return {
        "label": s.label, "civic_number": s.civic_number, "street_name": s.street_name, "unit": s.unit,
        "city": s.city, "province": s.province, "postal_code": s.postal_code, "country": s.country,
        "is_active": s.is_active if is_active is None else is_active,
    }


@router.post("/{company_id}/sites", response_model=SiteOut, status_code=status.HTTP_201_CREATED)
async def create_company_site(company_id: uuid.UUID, payload: SitePayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    site_id = uuid.uuid4()
    e911_id = await _sync_site_if_sipv(company_id, site_id, _site_sync_fields(payload, is_active=True), db)

    site = CompanySite(id=site_id, company_id=company_id, sipv_e911_address_id=e911_id, **payload.model_dump())
    db.add(site)
    if payload.is_primary:
        await _unset_other_primaries(company_id, site_id, db)
    await _apply_billing_email_to_contact(payload.billing_contact_id, payload.billing_email, db)
    await db.commit()
    result = await db.execute(select(CompanySite).options(selectinload(CompanySite.billing_contact), selectinload(CompanySite.branch_company)).where(CompanySite.id == site.id))
    return _site_out(result.scalar_one())


@router.put("/{company_id}/sites/{site_id}", response_model=SiteOut)
async def update_company_site(company_id: uuid.UUID, site_id: uuid.UUID, payload: SiteUpdatePayload, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    site = await db.get(CompanySite, site_id)
    if not site or site.company_id != company_id:
        raise HTTPException(status_code=404, detail="Succursale introuvable")

    updates = payload.model_dump(exclude_unset=True)
    clear_billing_contact = updates.pop("clear_billing_contact", False)
    new_billing_contact_id = updates.pop("billing_contact_id", site.billing_contact_id)
    billing_contact_id = None if clear_billing_contact else new_billing_contact_id
    merged = {
        "label": updates.get("label", site.label),
        "civic_number": updates.get("civic_number", site.civic_number),
        "street_name": updates.get("street_name", site.street_name),
        "unit": updates.get("unit", site.unit),
        "city": updates.get("city", site.city),
        "province": updates.get("province", site.province),
        "postal_code": updates.get("postal_code", site.postal_code),
        "is_active": updates.get("is_active", site.is_active),
    }
    e911_id = await _sync_site_if_sipv(company_id, site.id, {"country": site.country, **merged}, db)
    if e911_id:
        site.sipv_e911_address_id = e911_id

    for k, v in updates.items():
        setattr(site, k, v)
    site.billing_contact_id = billing_contact_id
    if updates.get("is_primary"):
        await _unset_other_primaries(company_id, site.id, db)
    await _apply_billing_email_to_contact(billing_contact_id, updates.get("billing_email", site.billing_email), db)
    await db.commit()
    result = await db.execute(select(CompanySite).options(selectinload(CompanySite.billing_contact), selectinload(CompanySite.branch_company)).where(CompanySite.id == site.id))
    return _site_out(result.scalar_one())


@router.delete("/{company_id}/sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_company_site(company_id: uuid.UUID, site_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Desactive la succursale -- jamais de suppression reelle, toujours
    reactivable via PUT is_active=true (meme philosophie que le reste du
    projet : toute donnee creee reste modifiable)."""
    site = await db.get(CompanySite, site_id)
    if not site or site.company_id != company_id:
        raise HTTPException(status_code=404, detail="Succursale introuvable")
    await _sync_site_if_sipv(company_id, site.id, _site_sync_fields(site, is_active=False), db)
    site.is_active = False
    await db.commit()


# ── Vue financiere (TASK-002.2) ──────────────────────────────────────────────

# ── État de compte (TASK-005.31) ─────────────────────────────────────────────────────────────────────────────────

class StatementSendIn(BaseModel):
    to: str
    start: date | None = None
    end: date | None = None


@router.get("/{company_id}/statement")
async def company_statement(company_id: uuid.UUID, start: date | None = None, end: date | None = None,
                            db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import statement
    if not await db.get(Company, company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    return await statement.build(db, company_id, start, end)


@router.get("/{company_id}/statement/pdf")
async def company_statement_pdf(company_id: uuid.UUID, start: date | None = None, end: date | None = None,
                                db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from fastapi.responses import Response
    from app.core import statement
    if not await db.get(Company, company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    content, name = await statement.pdf(db, await statement.build(db, company_id, start, end))
    return Response(content, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


@router.post("/{company_id}/statement/send")
async def company_statement_send(company_id: uuid.UUID, p: StatementSendIn, db: AsyncSession = Depends(get_db),
                                 user: User = Depends(get_current_user)):
    """Envoie l'état de compte en PDF (boîte des factures) ; inscrit au journal de la fiche."""
    from app.core import mail_send, statement
    from app.core.email import _send
    if not await db.get(Company, company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    try:
        to = mail_send.addresses(p.to)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not to:
        raise HTTPException(status_code=422, detail="Indique l'adresse du client")
    data = await statement.build(db, company_id, p.start, p.end)
    content, name = await statement.pdf(db, data)
    html = (f"<p>Bonjour,</p><p>Voici l'état de compte de {data['company']['name']} au {data['date']} : solde de "
            f"<b>{data['balance']:,.2f} $</b>".replace(",", " ").replace(".", ",") + ".</p><p>Le détail est dans le PDF joint.</p>")
    sent = [a for _, a in to if await _send(a, f"État de compte — {data['company']['name']}", html,
                                            attachment=(name, content, "pdf"), function="invoices",
                                            tracking_entity_type="statement", tracking_entity_id=company_id)]   # ouverture suivie (2026-12-04)
    if not sent:
        raise HTTPException(status_code=502, detail="Envoi impossible (boîte des factures ou serveur de courriel)")
    _log(db, company_id, user, "statement_sent", description=f"État de compte envoyé à {', '.join(sent)} (solde {data['balance']:.2f} $)")
    await db.commit()
    return {"sent": sent, "balance": data["balance"]}


@router.get("/{company_id}/finance")
async def company_finance(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Vue d'ensemble (solde, retard, avoirs disponibles, annee fiscale, dernier paiement) et
    transactions (factures + avoirs) de la compagnie. Montant regle = paiements confirmes + avoirs
    appliques, meme calcul que le statut des factures (settled_amounts)."""
    from decimal import Decimal
    from sqlalchemy import func
    from app.models.invoice import Invoice
    from app.models.client_payment import ClientPayment, PaymentAllocation, CreditAllocation
    from app.api.v1.endpoints.payments import settled_amounts
    from app.api.v1.endpoints.settings import get_setting

    if not await db.get(Company, company_id):
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    invs = (await db.execute(select(Invoice).where(Invoice.company_id == company_id)
                             .order_by(Invoice.issue_date.desc(), Invoice.number.desc()))).scalars().all()
    ids = [i.id for i in invs]
    settled = await settled_amounts(db, ids)
    applied = dict((await db.execute(
        select(CreditAllocation.credit_invoice_id, func.sum(CreditAllocation.amount))
        .where(CreditAllocation.credit_invoice_id.in_(ids)).group_by(CreditAllocation.credit_invoice_id))).all()) if ids else {}
    credited = dict((await db.execute(
        select(CreditAllocation.invoice_id, func.sum(CreditAllocation.amount))
        .where(CreditAllocation.invoice_id.in_(ids)).group_by(CreditAllocation.invoice_id))).all()) if ids else {}
    # Avoir et facture sur la meme ligne (2026-10-26) : quels avoirs paient quelle facture
    numbers = {i.id: i.number for i in invs}
    links_inv, links_cr = {}, {}
    if ids:
        for inv_id, cr_id, amt in (await db.execute(select(CreditAllocation.invoice_id, CreditAllocation.credit_invoice_id, CreditAllocation.amount)
                                                   .where(CreditAllocation.invoice_id.in_(ids) | CreditAllocation.credit_invoice_id.in_(ids)))).all():
            links_inv.setdefault(inv_id, []).append({"id": str(cr_id), "number": numbers.get(cr_id), "amount": float(amt)})
            links_cr.setdefault(cr_id, []).append({"id": str(inv_id), "number": numbers.get(inv_id), "amount": float(amt)})

    today = clock.today()
    month = int(await get_setting(db, "fiscal_year_start_month") or 1)
    fy_start = date(today.year if today.month >= month else today.year - 1, month, 1)
    zero = Decimal("0.00")
    balance_due = overdue = credits_available = billed_fy = zero
    overdue_count, oldest_days = 0, 0
    from app.core import barter as bt
    troc_cos = await bt.troc_company_ids(db)
    rows = []
    for i in invs:
        is_credit = i.credit_of_id is not None
        troc = not is_credit and bt.is_troc(i, troc_cos)     # TASK-005.41 : une dette en troc n'est jamais en retard
        live = i.status not in ("brouillon", "annulee")
        if is_credit:
            paid = Decimal(applied.get(i.id) or 0)          # montant deja applique
            remaining = (abs(i.total) - paid) if live else zero
            if live:
                credits_available += remaining
        else:
            paid = settled.get(i.id, zero)
            remaining = max(zero, i.total - paid) if live else zero
            if live and remaining > 0:
                balance_due += remaining
                if i.due_date and i.due_date < today and not troc:
                    overdue += remaining
                    overdue_count += 1
                    oldest_days = max(oldest_days, (today - i.due_date).days)
        if live and i.issue_date >= fy_start:
            billed_fy += i.total
        rows.append({"id": str(i.id), "kind": "credit" if is_credit else "invoice", "number": i.number,
                     "issue_date": i.issue_date, "due_date": i.due_date, "status": i.status,
                     "total": float(i.total), "paid": float(paid),
                     "credited": float(credited.get(i.id) or 0) if not is_credit else 0.0, "remaining": float(remaining),
                     "overdue": (not is_credit and not troc and live and remaining > 0 and bool(i.due_date and i.due_date < today)),
                     "site_label": i.site_label_snapshot, "barter_settlement": i.barter_settlement, "troc": troc,
                     "late_fee": i.late_fee_for_id is not None, "offered": i.offered_at is not None,
                     "transmission_status": i.transmission_status,
                     "credits": links_inv.get(i.id, []) if not is_credit else [], "applied_to": links_cr.get(i.id, []) if is_credit else []})

    # TASK-005.24 : paiements de factures perdues de l'ancien logiciel (pas de facture dans ERPCRM, hors totaux)
    from app.models.client_payment import PaymentDocument
    lost = (await db.execute(select(ClientPayment).where(ClientPayment.company_id == company_id, ClientPayment.lost_invoice.is_(True),
                                                         ClientPayment.status == "confirmed"))).scalars().all()
    ndocs = dict((await db.execute(select(PaymentDocument.payment_id, func.count()).where(PaymentDocument.payment_id.in_([p.id for p in lost]))
                                   .group_by(PaymentDocument.payment_id))).all()) if lost else {}
    for p in lost:
        rows.append({"id": str(p.id), "kind": "lost", "number": p.lost_invoice_number, "issue_date": p.received_at,
                     "due_date": None, "status": "payee", "total": float(p.amount), "paid": float(p.amount), "credited": 0.0,
                     "remaining": 0.0, "overdue": False, "site_label": None, "barter_settlement": False, "late_fee": False,
                     "offered": False, "document_count": ndocs.get(p.id, 0)})
    rows.sort(key=lambda r: (r["issue_date"] or date.min), reverse=True)

    from app.core import client_credit
    paid_fy = (await db.execute(
        select(func.sum(ClientPayment.amount)).where(ClientPayment.company_id == company_id,
            ClientPayment.status == "confirmed", ClientPayment.received_at >= fy_start))).scalar() or zero
    last = (await db.execute(
        select(ClientPayment).where(ClientPayment.company_id == company_id, ClientPayment.status == "confirmed")
        .order_by(ClientPayment.received_at.desc()).limit(1))).scalar_one_or_none()
    return {
        "summary": {
            "balance_due": float(balance_due), "overdue": float(overdue), "overdue_count": overdue_count,
            "oldest_overdue_days": oldest_days, "credits_available": float(credits_available),
            "payment_credit": float(await client_credit.balance(db, company_id)),   # argent recu en trop (2026-10-08)
            "fiscal_year_start": fy_start, "billed_fiscal_year": float(billed_fy), "paid_fiscal_year": float(paid_fy),
            "last_payment": {"date": last.received_at, "amount": float(last.amount), "method": last.method_name} if last else None,
        },
        "transactions": rows,
    }


# ── Fusion (TASK-003.4) ──────────────────────────────────────────────────────

class MergeIn(BaseModel):
    other_id: uuid.UUID
    choices: dict[str, str] = {}       # champ -> "garde" (cette fiche) | "autre"


@router.get("/{company_id}/merge-suggestions")
async def company_merge_suggestions(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    c = await db.get(Company, company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    found = await duplicates.similar_companies(db, c.name, c.office_phone)
    return [m for m in found if m["id"] != str(company_id)]


@router.get("/{company_id}/merge/{other_id}")
async def company_merge_preview(company_id: uuid.UUID, other_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import merge
    return await merge.company_preview(db, company_id, other_id)


@router.post("/{company_id}/merge")
async def company_merge(company_id: uuid.UUID, payload: MergeIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Garde cette fiche ; l'autre disparait et tout ce qui la concernait (factures, paiements, tickets...) passe ici."""
    from app.core import merge
    keep = await merge.merge_companies(db, company_id, payload.other_id, payload.choices, user)
    return {"id": str(keep.id)}
