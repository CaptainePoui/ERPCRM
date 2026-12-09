"""Acces au portail client : le courriel de connexion est celui de la fiche contact, jamais une copie (TASK-014.2,
2026-10-09, Philippe : « c'est lier pas copier »). Un meme courriel ne peut servir qu'a un seul acces portail, sinon la
connexion ne saurait pas quel compte ouvrir -- verifie a la creation de l'acces ET quand le courriel de la fiche change.
"""
from fastapi import HTTPException
from sqlalchemy import func, select


async def check_email_free(db, email: str | None, contact_id) -> None:
    from app.models.contact import Contact
    from app.models.portal import PortalUser
    email = (email or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Ce contact n'a pas de courriel : ajoutez-le à sa fiche, il sert à se connecter au portail")
    other = (await db.execute(select(Contact.first_name, Contact.last_name).join(PortalUser, PortalUser.contact_id == Contact.id)
                              .where(func.lower(Contact.email) == email, Contact.id != contact_id))).first()
    if other:
        raise HTTPException(status_code=409, detail=f"{email} sert déjà à se connecter au portail pour {f'{other[0] or ''} {other[1] or ''}'.strip()} : un courriel par accès portail")


def digits10(n: str | None) -> str:
    d = "".join(c for c in n or "" if c.isdigit())
    return d[-10:] if len(d) >= 10 else ""


async def check_identity_free(db, contact) -> None:
    """TASK-017.3 : pour se connecter au portail, un courriel OU un cellulaire (code par texto) ; chacun ne sert qu'à un
    seul accès portail."""
    from app.models.contact import Contact
    from app.models.portal import PortalUser
    if not (contact.email or "").strip() and not digits10(contact.mobile):
        raise HTTPException(status_code=400, detail="Ce contact n'a ni courriel ni cellulaire : ajoutez-en un dans sa fiche (Général), il sert à se connecter au portail")
    if (contact.email or "").strip():
        await check_email_free(db, contact.email, contact.id)
    if digits10(contact.mobile):
        rows = (await db.execute(select(Contact.id, Contact.first_name, Contact.last_name, Contact.mobile)
                                 .join(PortalUser, PortalUser.contact_id == Contact.id).where(Contact.id != contact.id))).all()
        for _i, fn, ln, mob in rows:
            if digits10(mob) == digits10(contact.mobile):
                raise HTTPException(status_code=409, detail=f"Ce cellulaire sert déjà à se connecter au portail pour {f'{fn or ''} {ln or ''}'.strip()} : un cellulaire par accès portail")


async def guard_contact_email(db, contact_id, new_email: str | None) -> None:
    """Avant de changer le courriel d'une fiche contact : s'il a un acces portail, le nouveau courriel doit etre libre
    (un courriel vide est permis si le contact a un cellulaire : il se connecte par texto, TASK-017.3)."""
    from app.models.contact import Contact
    from app.models.portal import PortalUser
    if (await db.execute(select(PortalUser.id).where(PortalUser.contact_id == contact_id))).first():
        if not (new_email or "").strip():
            c = await db.get(Contact, contact_id)
            if c and digits10(c.mobile):
                return
        await check_email_free(db, new_email, contact_id)
