"""Contact « Comptes payables » d'un client : celui qui recoit les factures (TASK-042.26, 2026-12-02).

Philippe : « me mettre un pop-up quand j'envoie une facture avec un courriel x de me dire ce contact n'a pas la pastille
comptes payables, voulez-vous l'ajouter... même chose quand je change le courriel d'une facture : voulez-vous enlever
comptes payables de l'ancien contact et l'ajouter sur le nouveau... et si je le fais manuellement dans le contact, les
prochaines factures s'en vont directement à ce contact ». L'adresse des factures reste late_fees.billing_email
(courriel de facturation de la compagnie, sinon ce contact, sinon le principal, sinon le premier).
"""
import uuid

from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.models.company import Company
from app.models.contact import Contact
from app.models.contact_company import ContactCompany, ContactCompanyFunction
from app.models.function import Function

FUNCTION = "comptes payables"


def _mail(cc: ContactCompany) -> str:
    return (cc.email or (cc.contact.email if cc.contact else None) or "").strip()


def _name(ct: Contact | None) -> str:
    return f"{ct.first_name or ''} {ct.last_name or ''}".strip() if ct else ""


async def _function(db, name: str = FUNCTION) -> Function:
    f = (await db.execute(select(Function).where(func.lower(Function.name) == name))).scalar_one_or_none()
    if not f:
        raise ValueError(f"La pastille « {name} » n'existe pas")
    return f


async def _links(db, company_id) -> list[ContactCompany]:
    return list((await db.execute(select(ContactCompany).options(
        selectinload(ContactCompany.contact), selectinload(ContactCompany.functions).selectinload(ContactCompanyFunction.function))
        .where(ContactCompany.company_id == company_id, ContactCompany.is_active.is_not(False)))).scalars().all())


def _tagged(cc: ContactCompany) -> bool:
    return any(f.function and (f.function.name or "").lower() == FUNCTION for f in cc.functions)


async def status(db, company_id, email: str | None) -> dict:
    """Ou en est cette adresse pour ce client : « deja » (le contact a la pastille), « sans_pastille », « autre_fiche »
    (contact d'une autre compagnie, a relier) ou « aucun_contact » ; et qui a la pastille aujourd'hui."""
    from app.core import late_fees
    co = await db.get(Company, company_id)
    links = await _links(db, company_id)
    out = {"defaut": await late_fees.billing_email(db, company_id), "courriel_compagnie": (co.billing_email or "").strip() if co else "",
           "actuels": [{"contact_id": str(cc.contact_id), "nom": _name(cc.contact), "courriel": _mail(cc)} for cc in links if _tagged(cc)]}
    email = (email or "").strip().lower()
    if not email:
        return out
    mine = next((cc for cc in links if _mail(cc).lower() == email), None)
    if mine:
        out.update(etat="deja" if _tagged(mine) else "sans_pastille", contact_id=str(mine.contact_id), nom=_name(mine.contact))
        out["actuels"] = [a for a in out["actuels"] if a["contact_id"] != str(mine.contact_id)]
        return out
    other = (await db.execute(select(Contact).where(func.lower(Contact.email) == email))).scalars().first()
    if not other:
        other_cc = (await db.execute(select(ContactCompany).options(selectinload(ContactCompany.contact))
                                     .where(func.lower(ContactCompany.email) == email))).scalars().first()
        other = other_cc.contact if other_cc else None
    if other:
        cos = [n for n, in (await db.execute(select(Company.name).join(ContactCompany, ContactCompany.company_id == Company.id)
                                              .where(ContactCompany.contact_id == other.id))).all()]
        out.update(etat="autre_fiche", contact_id=str(other.id), nom=_name(other), compagnies=cos)
    else:
        out.update(etat="aucun_contact")
    return out


async def defaults(db, company_id) -> list[str]:
    """Adresses proposees pour envoyer une facture (TASK-005.35, Philippe : « il faut être capable de pouvoir l'envoyer à
    2 personnes et plus ») : le courriel de facturation de la compagnie (une ou plusieurs adresses), sinon TOUS les
    contacts « comptes payables », sinon late_fees.billing_email (le principal, sinon le premier)."""
    import re
    from app.core import late_fees
    co = await db.get(Company, company_id)
    if co and (co.billing_email or "").strip():
        return [e for e in re.split(r"[,;\s]+", co.billing_email.strip()) if "@" in e]
    out = []
    for cc in await _links(db, company_id):
        if _tagged(cc) and _mail(cc) and _mail(cc).lower() not in [x.lower() for x in out]:
            out.append(_mail(cc))
    if out:
        return out
    one = await late_fees.billing_email(db, company_id)
    return [one] if one else []


async def check(db, company_id, emails: list[str]) -> dict:
    """Etat de chaque adresse (status) et les contacts qui ont la pastille sans etre dans la liste (a enlever ?)."""
    wanted = [e.strip() for e in emails if e and e.strip()]
    rows = []
    for e in wanted:
        st = await status(db, company_id, e)
        rows.append({"courriel": e, **{k: st.get(k) for k in ("etat", "contact_id", "nom", "compagnies")}})
    base = await status(db, company_id, None)
    low = {e.lower() for e in wanted}
    ids = {r["contact_id"] for r in rows if r.get("contact_id")}
    hors = [a for a in base["actuels"] if a["courriel"].lower() not in low and a["contact_id"] not in ids]
    return {"adresses": rows, "hors_liste": hors, "defauts": await defaults(db, company_id)}


async def remove(db, company_id, contact_id) -> str:
    """Enleve la pastille « comptes payables » a ce contact pour cette compagnie. Ne commit pas."""
    fn = await _function(db)
    for cc in await _links(db, company_id):
        if str(cc.contact_id) == str(contact_id):
            for f in list(cc.functions):
                if f.function_id == fn.id:
                    await db.delete(f)
            await db.flush()
            return f"pastille enlevée de {_name(cc.contact) or _mail(cc)}"
    raise ValueError("Contact introuvable pour cette compagnie")


async def apply(db, company_id, email: str, action: str, function: str = FUNCTION, label: str = "Comptes payables") -> str:
    """« ajouter » : la pastille sur le contact de cette adresse (relie a la compagnie s'il est dans une autre fiche, ou
    cree « Comptes payables » s'il n'existe pas) ; « remplacer » : pareil, et la pastille est enlevee aux autres contacts
    de la compagnie (et le courriel de facturation de la compagnie, s'il est rempli, devient cette adresse). Ne commit pas.
    `function` / `label` : une autre pastille posée de la même façon (devis : « achats », TASK-002.23 ; « ajouter » seulement)."""
    from app.models.entity import Entity, EntityType
    if action not in ("ajouter", "remplacer"):
        raise ValueError("action inconnue")
    email = (email or "").strip()
    if "@" not in email:
        raise ValueError("Adresse invalide")
    co = await db.get(Company, company_id)
    if not co:
        raise ValueError("Compagnie introuvable")
    if action == "remplacer" and function != FUNCTION:
        raise ValueError("remplacer : comptes payables seulement")
    fn = await _function(db, function)
    st = await status(db, company_id, email)
    if st["etat"] in ("deja", "sans_pastille"):
        cc = next(cc for cc in await _links(db, company_id) if str(cc.contact_id) == st["contact_id"])
        what = f"pastille ajoutée à {st['nom'] or email}"
    elif st["etat"] == "autre_fiche":
        cc = ContactCompany(contact_id=uuid.UUID(st["contact_id"]), company_id=co.id, email=email, is_primary=False)
        db.add(cc)
        await db.flush()
        what = f"{st['nom'] or email} relié à {co.name} avec la pastille"
    else:
        ent = Entity(entity_type=EntityType.person)
        db.add(ent)
        await db.flush()
        ct = Contact(id=ent.id, first_name=label, last_name="", email=email)
        db.add(ct)
        await db.flush()
        cc = ContactCompany(contact_id=ct.id, company_id=co.id, email=email, is_primary=False)
        db.add(cc)
        await db.flush()
        what = f"contact « {label} » ({email}) créé dans {co.name}"
    have = set((await db.execute(select(ContactCompanyFunction.function_id).where(
        ContactCompanyFunction.contact_company_id == cc.id))).scalars().all())
    if fn.id not in have:
        db.add(ContactCompanyFunction(contact_company_id=cc.id, function_id=fn.id))
    if action == "remplacer":
        gone = []
        for other in await _links(db, company_id):
            if other.id != cc.id and _tagged(other):
                for f in list(other.functions):
                    if f.function_id == fn.id:
                        await db.delete(f)
                gone.append(_name(other.contact) or _mail(other))
        if gone:
            what += " ; enlevée de " + ", ".join(gone)
        if (co.billing_email or "").strip() and co.billing_email.strip().lower() != email.lower():
            co.billing_email = email
            what += " ; courriel de facturation de la compagnie changé"
    await db.flush()
    return what
