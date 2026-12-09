"""Privilèges du portail = pastilles contact -- TASK-017.4 (Philippe, 2026-12-04 : « j'aimerais que les pastilles soient
liées à des privilèges… je ne veux pas 2 choses différentes pour les privilèges et pour les pastilles contact » ;
« créer ticket pour tout le monde »).

Seule source : les pastilles contact (table functions, `portal_perms`) que le contact porte DANS la compagnie de son accès.
Donnés à tous, hors pastilles : créer des tickets ; « Mon poste » si le contact a un poste (sipv_sync).
Les colonnes portal_users.can_* restent le reflet de ce calcul (recalculé à chaque requête du portail et quand une pastille
change) : tout le code qui les lit garde sa forme.
"""
from sqlalchemy import select

KEYS = ["invoices", "devis", "tickets", "equipment", "unlock", "telephony"]
LABELS = {"invoices": "Factures", "devis": "Devis", "tickets": "Voir les tickets", "equipment": "Inventaire",
          "unlock": "Débloquer les accès de sa compagnie", "telephony": "Gestion téléphonique de la compagnie"}
MON_POSTE = ["can_view_own_extension", "can_edit_extension_name", "can_edit_call_forward", "can_edit_dnd", "can_edit_voicemail",
             "can_edit_call_plan", "can_view_own_cdr", "can_view_voicemail_messages", "can_receive_alerts"]
TELEPHONY = ["can_manage_telephony", "can_manage_ivr", "can_manage_groups", "can_manage_audio_prompts", "can_listen_audio_prompts",
             "can_generate_voice_prompts", "can_view_company_cdr"]
SIMPLE = {"invoices": "can_view_invoices", "tickets": "can_view_tickets", "equipment": "can_view_equipment", "unlock": "can_unlock_access"}


async def compute(db, contact_id, company_id) -> dict:
    """{"fields": {can_*: bool}, "devis": bool, "keys": {clé: [pastilles qui la donnent]}, "poste": bool}"""
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany, ContactCompanyFunction
    from app.models.function import Function
    rows = (await db.execute(select(Function.name, Function.portal_perms)
                             .join(ContactCompanyFunction, ContactCompanyFunction.function_id == Function.id)
                             .join(ContactCompany, ContactCompany.id == ContactCompanyFunction.contact_company_id)
                             .where(ContactCompany.contact_id == contact_id, ContactCompany.company_id == company_id,
                                    ContactCompany.is_active.is_not(False), Function.is_active.is_not(False)))).all()
    keys = {k: [] for k in KEYS}
    for name, perms in rows:
        for k in perms or []:
            if k in keys:
                keys[k].append(name)
    contact = await db.get(Contact, contact_id)
    poste = bool(contact and contact.sipv_sync)
    fields = {f: bool(keys[k]) for k, f in SIMPLE.items()}
    fields["can_create_tickets"] = True
    fields.update({f: poste for f in MON_POSTE})
    fields.update({f: bool(keys["telephony"]) for f in TELEPHONY})
    return {"fields": fields, "devis": bool(keys["devis"]), "keys": keys, "poste": poste}


async def apply(db, u) -> dict:
    """Met le reflet portal_users.can_* à jour pour cet accès (sans commit) ; retourne le calcul."""
    r = await compute(db, u.contact_id, u.company_id)
    for f, v in r["fields"].items():
        if hasattr(u, f) and getattr(u, f) != v:
            setattr(u, f, v)
    return r


async def sync_contact(db, contact_id) -> None:
    from app.models.portal import PortalUser
    for u in (await db.execute(select(PortalUser).where(PortalUser.contact_id == contact_id))).scalars().all():
        await apply(db, u)


async def sync_all(db) -> None:
    from app.models.portal import PortalUser
    for u in (await db.execute(select(PortalUser))).scalars().all():
        await apply(db, u)
