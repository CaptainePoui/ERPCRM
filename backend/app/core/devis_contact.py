"""Qui reçoit un devis (TASK-002.23, Philippe 2026-12-10 : « c'est celle qui prend la décision, c'est pas la Facturation
qui décide si un devis est accepté ou pas, à moins qu'elle ait les 2 » ; « si je faisais un devis à un client, il avait
tout de suite la pastille nécessaire à avoir les devis »).

Décide d'un devis = porte une pastille contact qui donne « devis » au portail (`functions.portal_perms`, TASK-017.4 :
président, propriétaire, associé, direction, administration, achats…) : une seule source, la même que le portail.
Adresse proposée : ce contact (« achats » d'abord, puis le principal) ; sinon le principal, sinon le premier.
À l'envoi, un destinataire qui n'en porte aucune peut recevoir la pastille « Achats » (comme « Comptes payables »
pour une facture, TASK-005.35) : `billing_contact.apply(..., function="achats")`.
"""
from sqlalchemy import select, func

from app.core.billing_contact import _links, _mail, _name
from app.models.contact import Contact
from app.models.contact_company import ContactCompany

FUNCTION, LABEL = "achats", "Achats"


def decides(cc: ContactCompany) -> bool:
    return any(f.function and f.function.is_active and "devis" in (f.function.portal_perms or []) for f in cc.functions)


def _rank(cc: ContactCompany):
    names = {(f.function.name or "").lower() for f in cc.functions if f.function}
    return (not decides(cc), FUNCTION not in names, not cc.is_primary)


async def default(db, company_id) -> dict:
    links = [cc for cc in await _links(db, company_id) if _mail(cc)]
    if not links:
        return {"courriel": "", "nom": "", "decide": False}
    cc = sorted(links, key=_rank)[0]
    return {"courriel": _mail(cc), "nom": _name(cc.contact), "decide": decides(cc)}


async def status(db, company_id, email: str) -> dict:
    """« deja » (le contact décide déjà des devis), « sans_pastille », « autre_fiche » (contact d'une autre compagnie)
    ou « aucun_contact »."""
    email = (email or "").strip().lower()
    out = {"courriel": email}
    mine = next((cc for cc in await _links(db, company_id) if _mail(cc).lower() == email), None)
    if mine:
        return {**out, "etat": "deja" if decides(mine) else "sans_pastille", "nom": _name(mine.contact)}
    other = (await db.execute(select(Contact).where(func.lower(Contact.email) == email))).scalars().first()
    if not other:
        o = (await db.execute(select(ContactCompany).where(func.lower(ContactCompany.email) == email))).scalars().first()
        other = await db.get(Contact, o.contact_id) if o else None
    return {**out, "etat": "autre_fiche" if other else "aucun_contact", "nom": _name(other)}
