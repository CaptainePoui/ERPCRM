"""Pastille « client » posee toute seule (TASK-002.21, Philippe 2026-11-14 : « je comprends pas pourquoi la pastille n'a pas
ete creee avec une facture : il tombe tout de suite client ; avec une depense de fournisseur il tombe tout de suite
fournisseur »). Le cote fournisseur existe deja (core/vendors.add_supplier_status a la creation d'un fournisseur).
Une facture creee pour une compagnie lui pose la pastille « client » si elle ne l'a pas ; jamais pour la compagnie
du proprietaire (Simple IP, TASK-002.5). Ne retire jamais une pastille."""
from sqlalchemy import func, select

from app.models.company import Company
from app.models.entity_log import EntityLog
from app.models.status import EntityStatus, Status

CLIENT = "client"


async def client_status_id(db):
    return (await db.execute(select(Status.id).where(func.lower(Status.name) == CLIENT))).scalar()


async def ensure_client_status(db, company_id, user_id=None, reason="première facture") -> bool:
    """Pose la pastille « client » ; True si elle vient d'etre posee. Ne fait pas le commit."""
    sid = await client_status_id(db)
    co = await db.get(Company, company_id)
    if not sid or not co or co.is_owner:
        return False
    if (await db.execute(select(EntityStatus).where(EntityStatus.entity_id == company_id, EntityStatus.status_id == sid))).scalar_one_or_none():
        return False
    db.add(EntityStatus(entity_id=company_id, status_id=sid))
    db.add(EntityLog(entity_id=company_id, user_id=user_id, action="status_added",
                     description=f"Pastille « client » ajoutée ({reason})"))
    return True
