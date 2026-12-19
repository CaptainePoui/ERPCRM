from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, Field
from app.core.database import get_db
from app.api.v1.endpoints.auth import get_current_user
from app.models.app_settings import AppSetting
from app.models.catalogue import CatalogueItem
from app.models.user import User

router = APIRouter()

DEFAULTS = {
    "hourly_rate": "145.00",
    "labour_round_minutes": "15",
    # TASK-006.80 : client SANS facture récurrente = bloc labour_round_minutes ; tolérance : les N premières minutes
    # après un bloc complet sont facturées à la minute avant de passer au bloc suivant. Client récurrent = à la minute.
    "labour_tolerance_enabled": "true",
    "labour_tolerance_minutes": "5",
    "commission_rate": "10.0",
    "default_vendor_contact_id": "",
    # Rappels de chrono de ticket actif (TASK-006.5, 2026-10-17 ; remplace le seuil de confirmation TASK-015.12) :
    # toutes les N minutes (nombre libre, 0 = aucun rappel) « Ticket #X -- client -- actif depuis X h Y ».
    # Le rappel n'arrete jamais le chrono.
    "ticket_reminder_minutes": "30",
    "ticket_reminder_sound": "true",
    "ticket_reminder_volume": "60",       # 0 a 100
    "ticket_reminder_visual": "true",     # notification du navigateur (en plus du message dans l'ecran)
    # TASK-006.44 : minutes de support incluses chaque mois par service coche « donne des minutes » au catalogue
    "support_minutes_per_service": "5",
    # TASK-006.72 : une réponse courriel à un ticket fermé depuis plus de N jours (ou facturé) ouvre un nouveau ticket
    # « Suite du Ticket-… » au lieu de rouvrir l'ancien (Philippe, 2026-12-16 : 30 jours)
    "ticket_reopen_days": "30",
    # TASK-006.74 : ticket « En attente d'une réponse » sans réponse depuis N jours -> cloche du technicien (0 = aucune)
    "ticket_wait_reminder_days": "7",
    # TASK-006.73 : section « Tâches liées » dans les tickets (un ticket qui a déjà des tâches les montre toujours)
    "ticket_tasks_enabled": "false",
    # TASK-006.76 : après N minutes sans souris ni clavier, le ticket demande s'il faut mettre la pause à ce moment-là
    # (le chrono continue en attendant ; 0 = ne jamais demander)
    "ticket_idle_minutes": "2",
    # Conditions de paiement des factures (jours apres la date de facture), Administration -> Configuration generale
    # (Philippe, 2026-10-16 : « pour tout le monde c'est 30 jours net »)
    "payment_terms_days": "30",
    # TASK-005.37 : validite des devis (jours apres la date du devis), Administration -> Configuration generale -> General
    # (Philippe, 2026-12-04 : « on va mettre une date d'échéance de 30 jours dans nos devis »)
    "devis_valid_days": "30",
    # TASK-042 : mois de debut de l'exercice financier (1 = janvier ; Simple IP inc. = 7, 1er juillet au 30 juin)
    "fiscal_year_start_month": "1",
    # TASK-005.8 : fin de la derniere periode de taxes declaree (AAAA-MM-JJ, vide = aucune) --
    # une facture datee avant ne peut plus etre supprimee ni remise en brouillon (seulement creditee)
    "tax_lock_date": "",
    "tax_lock_auto": "",             # TASK-043.3 : « versement|date d'avant » quand un versement TPS/TVQ a avance la date
    # TASK-043.3 : portail ouvert pour produire la declaration (configurable : logiciel vendu a d'autres entreprises)
    "tax_portal_url": "https://www.revenuquebec.ca/fr/entreprises/mon-dossier-pour-les-entreprises/",   # Philippe, 2026-11-01
    # Rappels de declaration TPS/TVQ (core/tax_reminders.py) : vide = desactive
    "tax_filing_frequency": "trimestrielle",  # mensuelle | trimestrielle | annuelle (vide = pas de rappel)
    "tax_reminder_user_id": "",      # utilisateur qui recoit la tache et les rappels
    # Creation automatique des periodiques (services/recurring_poller.py, 2026-10-04)
    "recurring_auto_sales": "false",      # factures clients : emises « non transmises », jamais envoyees seules
    "recurring_auto_purchases": "true",   # factures fournisseurs et depenses periodiques
    "business_timezone": "America/Toronto",
    # Factures de frais de retard (TASK-005.14, core/late_fees.py) -- eteintes au depart
    "late_fees_enabled": "false",
    "late_fee_monthly_rate": "2",
    "late_fee_admin": "9.95",
    "late_fee_grace_days": "15",
    # Reponses de Zeko aux clients (TASK-026.9) -- eteintes au depart
    "zeko_client_replies_enabled": "false",
    "late_fee_interval_days": "30",   # fuseau de l'entreprise (Montreal) : quel jour on est (core/clock.py)
    # Option Echanges (troc), Administration -> Integrations (2026-10-08) : decochee par defaut pour un acheteur du
    # logiciel ; decochee, toutes les options d'echange disparaissent de l'ecran (les echanges deja faits s'appliquent)
    "barter_enabled": "false",
    # Avis Interac lus dans toutes les boites de courriel (TASK-047.1, Administration -> Integrations)
    "interac_mail_enabled": "true",
    "interac_mail_since": "",
    # Journal des actions (TASK-049) : noter aussi qui a ouvert telle fiche -- eteint au depart
    "audit_views_enabled": "false",
    # Apparence de l'ecran pour tout le monde (TASK-050) : jour (par defaut) | nuit
    "ui_theme": "jour",
    # Zeko, l'IA unique (core/zeko.py, TASK-006.5 etape 2) : adresse du modele (API compatible OpenAI) et modeles ;
    # vide = valeur de la configuration du serveur (LOCAL_AI_URL / LOCAL_AI_MODEL)
    "zeko_enabled": "true",
    "zeko_url": "",
    "zeko_model_tasks": "",
    "zeko_model_chat": "",
    "zeko_model_vision": "",            # TASK-006.18 : modele qui lit les images collees dans Zeko
    "zeko_auto_statements": "true",     # TASK-006.20 : releve dont le compte est reconnu par son numero = importe sans question
    "zeko_auto_drops": "true",          # TASK-006.26 : facture, carte d'affaires, photo/document d'un client connu = place sans question
    "zeko_url_backup": "",              # TASK-006.14 : serveur de secours si le principal ne repond pas
    "zeko_model_tasks_backup": "",
    "zeko_model_chat_backup": "",
    # IA externe d'appoint (etape 4) : eteinte au depart ; la cle est chiffree (jamais renvoyee a l'ecran)
    "zeko_ext_enabled": "false",
    "zeko_ext_provider": "gemini",
    "zeko_ext_url": "",
    "zeko_ext_model": "",
    "zeko_ext_key_enc": "",
    # Boites ou Zeko cherche les avis de paiement des clients (TASK-042.13), separees par des virgules
    "zeko_scan_boxes": "facturation@simpleip.tel",
}


async def get_setting(db: AsyncSession, key: str) -> str:
    r = await db.execute(select(AppSetting).where(AppSetting.key == key))
    s = r.scalar_one_or_none()
    return s.value if s else DEFAULTS.get(key, "")


async def ticket_reopen_days(db: AsyncSession) -> int:
    """TASK-006.72 : au-delà de N jours après sa fermeture, une réponse courriel ouvre un nouveau ticket (0 = toujours)."""
    try:
        return max(0, int(await get_setting(db, "ticket_reopen_days")))
    except ValueError:
        return 30


async def devis_valid_days(db: AsyncSession) -> int:
    """Validite des devis : « Valide jusqu'au » = date du devis + N jours (30 par defaut) -- TASK-005.37."""
    try:
        return max(1, int(await get_setting(db, "devis_valid_days")))
    except ValueError:
        return 30


async def payment_terms_days(db: AsyncSession) -> int:
    """Conditions de paiement generales : la facture est due N jours apres sa date (30 net par defaut)."""
    try:
        return int(await get_setting(db, "payment_terms_days"))
    except ValueError:
        return 30


async def set_setting(db: AsyncSession, key: str, value: str):
    r = await db.execute(select(AppSetting).where(AppSetting.key == key))
    s = r.scalar_one_or_none()
    if s:
        s.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    await db.commit()


async def barter_enabled(db: AsyncSession) -> bool:
    return (await get_setting(db, "barter_enabled")) == "true"


async def require_barter(db: AsyncSession) -> None:
    if not await barter_enabled(db):
        raise HTTPException(status_code=400, detail="Les échanges (troc) ne sont pas activés (Administration → Intégrations)")


class SettingsOut(BaseModel):
    payment_terms_days: int = 30
    devis_valid_days: int = 30
    hourly_rate: float
    labour_round_minutes: int
    labour_tolerance_enabled: bool = True
    labour_tolerance_minutes: int = 5
    commission_rate: float
    default_vendor_contact_id: str
    ticket_reminder_minutes: int
    ticket_reminder_sound: bool
    ticket_reminder_volume: int
    ticket_reminder_visual: bool
    support_minutes_per_service: int = 5
    ticket_reopen_days: int = 30
    ticket_wait_reminder_days: int = 7
    ticket_tasks_enabled: bool = False
    ticket_idle_minutes: int = 2
    fiscal_year_start_month: int
    tax_lock_date: str
    tax_portal_url: str = ""
    tax_filing_frequency: str
    tax_reminder_user_id: str
    recurring_auto_sales: bool
    recurring_auto_purchases: bool
    business_timezone: str
    late_fees_enabled: bool
    zeko_client_replies_enabled: bool = False
    late_fee_monthly_rate: float
    late_fee_admin: float
    late_fee_grace_days: int
    late_fee_interval_days: int
    barter_enabled: bool
    ui_theme: str
    zeko_enabled: bool = True
    zeko_url: str = ""
    zeko_model_tasks: str = ""
    zeko_model_chat: str = ""
    zeko_model_vision: str = ""
    zeko_auto_statements: bool = True
    zeko_auto_drops: bool = True
    zeko_url_backup: str = ""
    zeko_model_tasks_backup: str = ""
    zeko_model_chat_backup: str = ""
    zeko_ext_enabled: bool = False
    zeko_ext_provider: str = "gemini"
    zeko_ext_url: str = ""
    zeko_ext_model: str = ""
    zeko_ext_key_set: bool = False


class SettingsIn(BaseModel):
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    devis_valid_days: int | None = Field(default=None, ge=1, le=365)
    hourly_rate: float | None = None
    labour_round_minutes: int | None = Field(default=None, ge=1, le=480)
    labour_tolerance_enabled: bool | None = None
    labour_tolerance_minutes: int | None = Field(default=None, ge=0, le=120)
    commission_rate: float | None = None
    default_vendor_contact_id: str | None = None
    ticket_reminder_minutes: int | None = Field(default=None, ge=0, le=1440)
    ticket_reminder_sound: bool | None = None
    ticket_reminder_volume: int | None = Field(default=None, ge=0, le=100)
    ticket_reminder_visual: bool | None = None
    support_minutes_per_service: int | None = Field(default=None, ge=0, le=600)
    ticket_reopen_days: int | None = Field(default=None, ge=0, le=3650)
    ticket_wait_reminder_days: int | None = Field(default=None, ge=0, le=365)
    ticket_tasks_enabled: bool | None = None
    ticket_idle_minutes: int | None = Field(default=None, ge=0, le=240)
    fiscal_year_start_month: int | None = Field(default=None, ge=1, le=12)
    tax_lock_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    tax_portal_url: str | None = Field(default=None, pattern=r"^(https://\S+)?$")
    tax_filing_frequency: str | None = Field(default=None, pattern=r"^(|mensuelle|trimestrielle|annuelle)$")
    tax_reminder_user_id: str | None = None
    recurring_auto_sales: bool | None = None
    recurring_auto_purchases: bool | None = None
    business_timezone: str | None = None
    late_fees_enabled: bool | None = None
    zeko_client_replies_enabled: bool | None = None
    late_fee_monthly_rate: float | None = Field(default=None, ge=0, le=10)
    late_fee_admin: float | None = Field(default=None, ge=0, le=1000)
    late_fee_grace_days: int | None = Field(default=None, ge=0, le=365)
    late_fee_interval_days: int | None = Field(default=None, ge=7, le=365)
    barter_enabled: bool | None = None
    ui_theme: str | None = Field(default=None, pattern=r"^(jour|nuit)$")
    zeko_enabled: bool | None = None
    zeko_url: str | None = None
    zeko_model_tasks: str | None = None
    zeko_model_chat: str | None = None
    zeko_model_vision: str | None = None
    zeko_auto_statements: bool | None = None
    zeko_auto_drops: bool | None = None
    zeko_url_backup: str | None = None
    zeko_model_tasks_backup: str | None = None
    zeko_model_chat_backup: str | None = None
    zeko_ext_enabled: bool | None = None
    zeko_ext_provider: str | None = Field(default=None, pattern=r"^(gemini|deepseek|mistral|openai|autre)$")
    zeko_ext_url: str | None = None
    zeko_ext_model: str | None = None
    zeko_ext_key: str | None = None          # vide = garder la cle actuelle ; « - » = l'effacer


async def _zeko_out() -> dict:
    from app.core import zeko
    c = await zeko.config(fresh=True)
    e = c["ext"]
    return {"zeko_enabled": c["enabled"], "zeko_url": c["url"], "zeko_model_tasks": c["model_tasks"], "zeko_model_chat": c["model_chat"],
            "zeko_model_vision": c["model_vision"], "zeko_auto_statements": (await get_setting_raw("zeko_auto_statements")) != "false",
            "zeko_auto_drops": (await get_setting_raw("zeko_auto_drops")) != "false",
            "zeko_url_backup": c["backup"]["url"], "zeko_model_tasks_backup": c["backup"]["model_tasks"],
            "zeko_model_chat_backup": c["backup"]["model_chat"],
            "zeko_ext_enabled": e["enabled"] or (await get_setting_raw("zeko_ext_enabled")) == "true", "zeko_ext_provider": e["provider"],
            "zeko_ext_url": e["url"], "zeko_ext_model": e["model"], "zeko_ext_key_set": bool(e["key"])}


async def get_setting_raw(key: str) -> str:
    from app.core.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        return await get_setting(db, key)


@router.get("", response_model=SettingsOut)
async def get_settings(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return SettingsOut(
        payment_terms_days=await payment_terms_days(db),
        devis_valid_days=await devis_valid_days(db),
        hourly_rate=float(await get_setting(db, "hourly_rate")),
        labour_round_minutes=int(await get_setting(db, "labour_round_minutes")),
        labour_tolerance_enabled=(await get_setting(db, "labour_tolerance_enabled")) == "true",
        labour_tolerance_minutes=int(await get_setting(db, "labour_tolerance_minutes")),
        commission_rate=float(await get_setting(db, "commission_rate")),
        default_vendor_contact_id=await get_setting(db, "default_vendor_contact_id"),
        ticket_reminder_minutes=int(await get_setting(db, "ticket_reminder_minutes")),
        ticket_reminder_sound=(await get_setting(db, "ticket_reminder_sound")) == "true",
        ticket_reminder_volume=int(await get_setting(db, "ticket_reminder_volume")),
        ticket_reminder_visual=(await get_setting(db, "ticket_reminder_visual")) == "true",
        support_minutes_per_service=int(await get_setting(db, "support_minutes_per_service") or 0),
        ticket_reopen_days=await ticket_reopen_days(db),
        ticket_wait_reminder_days=int(await get_setting(db, "ticket_wait_reminder_days") or 0),
        ticket_tasks_enabled=(await get_setting(db, "ticket_tasks_enabled")) == "true",
        ticket_idle_minutes=int(await get_setting(db, "ticket_idle_minutes") or 0),
        fiscal_year_start_month=int(await get_setting(db, "fiscal_year_start_month")),
        tax_lock_date=await get_setting(db, "tax_lock_date"),
        tax_portal_url=await get_setting(db, "tax_portal_url"),
        tax_filing_frequency=await get_setting(db, "tax_filing_frequency"),
        tax_reminder_user_id=await get_setting(db, "tax_reminder_user_id"),
        recurring_auto_sales=(await get_setting(db, "recurring_auto_sales")) == "true",
        recurring_auto_purchases=(await get_setting(db, "recurring_auto_purchases")) == "true",
        business_timezone=await get_setting(db, "business_timezone"),
        late_fees_enabled=(await get_setting(db, "late_fees_enabled")) == "true",
        zeko_client_replies_enabled=(await get_setting(db, "zeko_client_replies_enabled")) == "true",
        late_fee_monthly_rate=float(await get_setting(db, "late_fee_monthly_rate")),
        late_fee_admin=float(await get_setting(db, "late_fee_admin")),
        late_fee_grace_days=int(await get_setting(db, "late_fee_grace_days")),
        late_fee_interval_days=int(await get_setting(db, "late_fee_interval_days")),
        barter_enabled=await barter_enabled(db),
        ui_theme=await get_setting(db, "ui_theme"),
        **(await _zeko_out()),
    )


@router.put("", response_model=SettingsOut)
async def update_settings(payload: SettingsIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    if payload.hourly_rate is not None:
        await set_setting(db, "hourly_rate", str(payload.hourly_rate))
        # Sync all catalogue items of the "connaissance" family (prix = taux horaire)
        r = await db.execute(select(CatalogueItem).where(CatalogueItem.type == "connaissance", CatalogueItem.is_active == True))
        for item in r.scalars().all():
            item.price = payload.hourly_rate * (item.rate_multiplier or 1)
        await db.commit()
    if payload.payment_terms_days is not None:
        await set_setting(db, "payment_terms_days", str(payload.payment_terms_days))
    if payload.devis_valid_days is not None:
        await set_setting(db, "devis_valid_days", str(payload.devis_valid_days))
    if payload.labour_round_minutes is not None:
        await set_setting(db, "labour_round_minutes", str(payload.labour_round_minutes))
    if payload.labour_tolerance_enabled is not None:
        await set_setting(db, "labour_tolerance_enabled", "true" if payload.labour_tolerance_enabled else "false")
    if payload.labour_tolerance_minutes is not None:
        await set_setting(db, "labour_tolerance_minutes", str(payload.labour_tolerance_minutes))
    if payload.commission_rate is not None:
        await set_setting(db, "commission_rate", str(payload.commission_rate))
    if payload.default_vendor_contact_id is not None:
        await set_setting(db, "default_vendor_contact_id", payload.default_vendor_contact_id)
    if payload.ticket_reminder_minutes is not None:
        await set_setting(db, "ticket_reminder_minutes", str(payload.ticket_reminder_minutes))
    if payload.ticket_reminder_sound is not None:
        await set_setting(db, "ticket_reminder_sound", "true" if payload.ticket_reminder_sound else "false")
    if payload.ticket_reminder_volume is not None:
        await set_setting(db, "ticket_reminder_volume", str(payload.ticket_reminder_volume))
    if payload.ticket_reminder_visual is not None:
        await set_setting(db, "ticket_reminder_visual", "true" if payload.ticket_reminder_visual else "false")
    if payload.support_minutes_per_service is not None:
        await set_setting(db, "support_minutes_per_service", str(payload.support_minutes_per_service))
    if payload.ticket_reopen_days is not None:
        await set_setting(db, "ticket_reopen_days", str(payload.ticket_reopen_days))
    if payload.ticket_wait_reminder_days is not None:
        await set_setting(db, "ticket_wait_reminder_days", str(payload.ticket_wait_reminder_days))
    if payload.ticket_idle_minutes is not None:
        await set_setting(db, "ticket_idle_minutes", str(payload.ticket_idle_minutes))
    if payload.ticket_tasks_enabled is not None:
        await set_setting(db, "ticket_tasks_enabled", "true" if payload.ticket_tasks_enabled else "false")
    if payload.zeko_enabled is not None:
        await set_setting(db, "zeko_enabled", "true" if payload.zeko_enabled else "false")
    for k in ("zeko_url", "zeko_model_tasks", "zeko_model_chat", "zeko_model_vision", "zeko_url_backup", "zeko_model_tasks_backup", "zeko_model_chat_backup"):
        v = getattr(payload, k)
        if v is not None:
            await set_setting(db, k, v.strip())
    if payload.zeko_auto_statements is not None:
        await set_setting(db, "zeko_auto_statements", "true" if payload.zeko_auto_statements else "false")
    if payload.zeko_auto_drops is not None:
        await set_setting(db, "zeko_auto_drops", "true" if payload.zeko_auto_drops else "false")
    if payload.zeko_ext_enabled is not None:
        await set_setting(db, "zeko_ext_enabled", "true" if payload.zeko_ext_enabled else "false")
    if payload.zeko_ext_provider is not None:
        old = await get_setting(db, "zeko_ext_provider")
        await set_setting(db, "zeko_ext_provider", payload.zeko_ext_provider)
        if old and old != payload.zeko_ext_provider:      # autre fournisseur : adresse et modele par defaut du nouveau
            await set_setting(db, "zeko_ext_url", "")
            await set_setting(db, "zeko_ext_model", "")
    for k in ("zeko_ext_url", "zeko_ext_model"):
        v = getattr(payload, k)
        if v is not None:
            await set_setting(db, k, v.strip())
    if payload.zeko_ext_key:
        from app.core.crypto import encrypt
        await set_setting(db, "zeko_ext_key_enc", "" if payload.zeko_ext_key.strip() == "-" else encrypt(payload.zeko_ext_key.strip()))
    if any(getattr(payload, k) is not None for k in ("zeko_enabled", "zeko_url", "zeko_model_tasks", "zeko_model_chat", "zeko_url_backup",
                                                   "zeko_model_tasks_backup", "zeko_model_chat_backup", "zeko_ext_enabled",
                                                   "zeko_ext_provider", "zeko_ext_url", "zeko_ext_model", "zeko_ext_key")):
        from app.core import zeko
        zeko.invalidate()
    if payload.fiscal_year_start_month is not None:
        await set_setting(db, "fiscal_year_start_month", str(payload.fiscal_year_start_month))
    if payload.tax_portal_url is not None:
        await set_setting(db, "tax_portal_url", payload.tax_portal_url.strip())
    if payload.tax_lock_date is not None:
        if payload.tax_lock_date != (await get_setting(db, "tax_lock_date") or ""):
            await set_setting(db, "tax_lock_auto", "")      # changee a la main : un versement retire ne la remet plus
        await set_setting(db, "tax_lock_date", payload.tax_lock_date)
        if payload.tax_lock_date:
            from datetime import date as _date
            from app.core.tax_reminders import complete_declared_tasks
            if await complete_declared_tasks(db, _date.fromisoformat(payload.tax_lock_date)):
                await db.commit()
    if payload.tax_filing_frequency is not None:
        await set_setting(db, "tax_filing_frequency", payload.tax_filing_frequency)
    if payload.tax_reminder_user_id is not None:
        if payload.tax_reminder_user_id:
            import uuid as _uuid
            if not await db.get(User, _uuid.UUID(payload.tax_reminder_user_id)):
                raise HTTPException(status_code=400, detail="Utilisateur introuvable")
        await set_setting(db, "tax_reminder_user_id", payload.tax_reminder_user_id)
    if payload.recurring_auto_sales is not None:
        await set_setting(db, "recurring_auto_sales", "true" if payload.recurring_auto_sales else "false")
    if payload.recurring_auto_purchases is not None:
        await set_setting(db, "recurring_auto_purchases", "true" if payload.recurring_auto_purchases else "false")
    if payload.barter_enabled is not None:
        await set_setting(db, "barter_enabled", "true" if payload.barter_enabled else "false")
    if payload.ui_theme is not None:
        await set_setting(db, "ui_theme", payload.ui_theme)
    if payload.zeko_client_replies_enabled is not None:
        await set_setting(db, "zeko_client_replies_enabled", "true" if payload.zeko_client_replies_enabled else "false")
    if payload.late_fees_enabled is not None:
        await set_setting(db, "late_fees_enabled", "true" if payload.late_fees_enabled else "false")
    for key in ("late_fee_monthly_rate", "late_fee_admin", "late_fee_grace_days", "late_fee_interval_days"):
        if getattr(payload, key) is not None:
            await set_setting(db, key, str(getattr(payload, key)))
    if payload.business_timezone is not None:
        from app.core import clock
        try:
            name = clock.validate(payload.business_timezone)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        await set_setting(db, "business_timezone", name)
        clock.set_business_tz(name)          # tout de suite dans ce processus ; l'autre le relit dans la minute
    if payload.tax_filing_frequency is not None or payload.tax_reminder_user_id is not None:
        from app.core.tax_reminders import ensure_tax_filing_tasks
        await ensure_tax_filing_tasks(db)
    return await get_settings(db)


# ── Numerotation des documents (2026-10-04) ──────────────────────────────────

NUMBERING_LABELS = {"invoice": "Factures", "credit": "Avoirs (notes de crédit)", "devis": "Devis", "payment": "Références de paiement",
                    "purchase_order": "Bons de commande", "ecom_order": "Commandes web",
                    "ticket": "Tickets"}


class NumberingIn(BaseModel):
    prefix: str
    next_value: int
    padding: int = 4


# Coordonnees de l'entreprise imprimees sur tous les PDF (facture, avoir, devis, echange) -- TASK-005.18, 2026-10-08.
# Depuis TASK-002.5 (2026-10-10) : lues et modifiees dans la fiche de la compagnie du proprietaire (core/owner.py),
# plus de copie dans app_settings.

class BusinessInfo(BaseModel):
    company_id: str | None = None
    name: str = Field(default="", max_length=200)
    street: str = Field(default="", max_length=255)
    unit: str = Field(default="", max_length=255)
    city: str = Field(default="", max_length=100)
    province: str = Field(default="QC", max_length=50)
    postal_code: str = Field(default="", max_length=10)
    tps: str = Field(default="", max_length=40)
    tvq: str = Field(default="", max_length=40)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=200)
    # TASK-005.42 : compte bancaire imprimé sur les factures et les devis (paiement par virement / dépôt)
    bank_transit: str = Field(default="", max_length=20)
    bank_institution: str = Field(default="", max_length=20)
    bank_account: str = Field(default="", max_length=40)
    bank_interac: str = Field(default="", max_length=200)     # adresse du dépôt automatique Interac


_BANK_KEYS = ("bank_transit", "bank_institution", "bank_account", "bank_interac")


async def _business(db: AsyncSession) -> BusinessInfo:
    from app.core import owner as ow
    co = await ow.get_owner(db)
    if not co:
        return BusinessInfo()
    a = await ow.billing_address(db, co.id)
    em = await ow.primary_email(db, co.id)
    bank = {k: (await get_setting(db, f"pdf_{k}")) or "" for k in _BANK_KEYS}
    return BusinessInfo(**bank, company_id=str(co.id), name=co.name, street=a.street_1 if a else "", unit=(a.street_2 or "") if a else "",
                        city=a.city if a else "", province=a.province if a else "QC", postal_code=a.postal_code if a else "",
                        tps=co.tps_number or "", tvq=co.tvq_number or "", phone=co.office_phone or "", email=em.value if em else "")


@router.get("/business", response_model=BusinessInfo)
async def get_business(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _business(db)


@router.put("/business", response_model=BusinessInfo)
async def update_business(payload: BusinessInfo, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import owner as ow
    from app.models.address import Address, AddressType
    from app.models.communication import CommunicationChannel, ChannelType
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Le nom de l'entreprise est obligatoire")
    co = await ow.get_owner(db)
    if not co:
        raise HTTPException(status_code=404, detail="Aucune compagnie du propriétaire")
    co.name = payload.name.strip()
    co.tps_number, co.tvq_number = payload.tps.strip() or None, payload.tvq.strip() or None
    co.office_phone = payload.phone.strip() or None
    for k in _BANK_KEYS:
        await set_setting(db, f"pdf_{k}", getattr(payload, k).strip())
    if payload.street.strip():
        a = await ow.billing_address(db, co.id)
        if not a or a.address_type != AddressType.billing:
            a = Address(entity_id=co.id, address_type=AddressType.billing, is_primary=True, is_active=True, country="CA")
            db.add(a)
        a.street_1, a.street_2 = payload.street.strip(), payload.unit.strip() or None
        a.city, a.province, a.postal_code = payload.city.strip(), (payload.province.strip() or "QC"), payload.postal_code.strip().upper()
    if payload.email.strip():
        em = await ow.primary_email(db, co.id)
        if em:
            em.value = payload.email.strip()
        else:
            db.add(CommunicationChannel(entity_id=co.id, channel_type=ChannelType.email, value=payload.email.strip(),
                                        label="Facturation", is_primary=True, is_active=True))
    await db.commit()
    return await _business(db)


@router.get("/timezones")
async def list_timezones(_: User = Depends(get_current_user)):
    """Fuseaux horaires proposes pour l'entreprise + l'heure qu'il est selon le fuseau actuel."""
    from app.core import clock
    return {"current": str(clock.business_tz()), "now": clock.now().strftime("%Y-%m-%d %H:%M"), "zones": clock.zones()}


@router.get("/numbering")
async def get_numbering(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core.numbering import preview_next
    out = []
    for key, label in NUMBERING_LABELS.items():
        out.append({**await preview_next(db, key), "label": label})
    await db.commit()
    return out


@router.put("/numbering/{key}")
async def update_numbering(key: str, p: NumberingIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Change le prefixe ou le prochain numero -- jamais vers le bas (voir core/numbering.py)."""
    from app.core.numbering import set_next_number, preview_next
    if key not in NUMBERING_LABELS:
        raise HTTPException(status_code=404, detail="Type de document inconnu")
    await set_next_number(db, key, p.prefix.strip(), p.next_value, p.padding)
    out = {**await preview_next(db, key), "label": NUMBERING_LABELS[key]}
    await db.commit()
    return out


# Courriels Interac (TASK-042.5) : reglages et lecture deplaces dans endpoints/mailboxes.py (TASK-047.1) --
# les avis sont lus dans toutes les boites de courriel (Administration -> Integrations).


# ── Agenda (TASK-026.10) : options d'agenda reglables, Administration -> Configuration generale -> Agenda ─────────

@router.get("/agenda")
async def get_agenda(_: User = Depends(get_current_user)):
    from app.core import agenda_config
    return {**await agenda_config.load(fresh=True), "defaults": agenda_config.DEFAULTS}


@router.put("/agenda")
async def put_agenda(payload: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import agenda_config
    try:
        return await agenda_config.save(db, {k: v for k, v in payload.items() if k != "defaults"})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# ── Notifications (TASK-047.6) : la cloche, Administration -> Configuration -> Notifications ─────────────────────────

@router.get("/notifications")
async def get_notifications_config(_: User = Depends(get_current_user)):
    from app.core import notifications
    return {**await notifications.load(fresh=True), "defaults": notifications.DEFAULTS,
            "ticket_status_labels": notifications.TICKET_STATUSES}


@router.put("/notifications")
async def put_notifications_config(payload: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import notifications
    try:
        return await notifications.save(db, {k: v for k, v in payload.items() if k not in ("defaults", "ticket_status_labels")})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))




# ── Textos (TASK-047.20) : fournisseur de textos sortants (ScopChat pour l'instant) ──────────────────────────────

@router.get("/sms")
async def get_sms_config(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import sms
    return await sms.public(db)


@router.put("/sms")
async def put_sms_config(body: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.api.v1.endpoints.admin import require_admin
    from app.core import sms
    await require_admin(_, db)
    try:
        return await sms.save(db, body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/sms/connect")
async def connect_sms(body: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Utilisateur + mot de passe ScopChat -> ERPCRM crée lui-même la clé de canal (le mot de passe n'est pas gardé)."""
    from app.api.v1.endpoints.admin import require_admin
    from app.core import sms
    await require_admin(_, db)
    try:
        return await sms.connect_scopchat(db, body.get("username") or "", body.get("password") or "", body.get("channel_id"),
                                           body.get("number"))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/sms/test")
async def test_sms(body: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.api.v1.endpoints.admin import require_admin
    from app.core import sms
    await require_admin(_, db)
    ok, detail = await sms.send(db, body.get("number") or "", "Essai ERPCRM : les textos fonctionnent.")
    if not ok:
        raise HTTPException(status_code=422, detail=detail)
    return {"ok": True, "detail": detail}


# ── Serveur VoIP (Admin → Intégrations) : API d'un serveur téléphonique externe (ScopServ pour l'instant) ─────────

@router.get("/voip-servers")
async def get_voip_servers(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import voip_servers
    return await voip_servers.public(db)


@router.put("/voip-servers")
async def put_voip_server(body: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Ajoute (sans id) ou modifie un serveur ; mot de passe vide = gardé."""
    from app.api.v1.endpoints.admin import require_admin
    from app.core import voip_servers
    await require_admin(_, db)
    try:
        return await voip_servers.save(db, body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/voip-servers/{server_id}")
async def delete_voip_server(server_id: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.api.v1.endpoints.admin import require_admin
    from app.core import voip_servers
    await require_admin(_, db)
    await voip_servers.remove(db, server_id)
    return {"ok": True}


@router.post("/voip-servers/{server_id}/test")
async def test_voip_server(server_id: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.api.v1.endpoints.admin import require_admin
    from app.core import voip_servers
    await require_admin(_, db)
    try:
        return await voip_servers.test(db, server_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/voip-servers/{server_id}/test-turn")
async def test_voip_turn(server_id: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Relais de voix Cloudflare : demande de vrais identifiants temporaires (rien n'est montré)."""
    from app.api.v1.endpoints.admin import require_admin
    from app.core import voip_servers
    await require_admin(_, db)
    try:
        ice = await voip_servers.turn_ice_servers(await voip_servers.get(db, server_id), fresh=True)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    turn = [u for e in ice for u in e["urls"] if u.startswith("turn")]
    if not turn:
        raise HTTPException(status_code=422, detail="Relais pas réglé (Turn Token ID et API Token)")
    return {"ok": True, "detail": f"✓ Relais prêt ({len(turn)} chemins : UDP, TCP, TLS)"}


# ── Alertes (TASK-047.12) : services en panne, sauvegardes ratées ─────────────────────────────────────────────────

@router.get("/alerts")
async def get_alerts_config(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core import alerts
    return {**await alerts.load(db), "labels": alerts.CHECKS, "state": await alerts.state(db)}


@router.put("/alerts")
async def put_alerts_config(body: dict, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.api.v1.endpoints.admin import require_admin
    from app.core import alerts
    await require_admin(_, db)
    try:
        return await alerts.save(db, body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/alerts/test")
async def test_alerts(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Envoie un essai aux canaux réglés (courriel, Slack) et refait les vérifications tout de suite."""
    from app.api.v1.endpoints.admin import require_admin
    from app.core import alerts
    await require_admin(_, db)
    cfg = await alerts.load(db)
    sent = await alerts.notify(cfg, "Essai des alertes ERPCRM", "Ceci est un essai : les alertes arrivent bien ici.", db)
    st = await alerts.run_once(db)
    return {"sent": sent or ["aucun canal réglé (courriel, Slack ou texto)"], "state": st}
