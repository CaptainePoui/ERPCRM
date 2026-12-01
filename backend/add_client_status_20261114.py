"""TASK-002.21 (GO Philippe 2026-11-14 « go pour les pastilles ») : pose la pastille « client » a chaque compagnie qui a
au moins une facture (pas un avoir, pas annulee), sauf la compagnie du proprietaire. Sauvegarde :
~/backups/erpcrm_avant_pastille_client_20261114.dump. Usage : venv/bin/python add_client_status_20261114.py [--apply]"""
import asyncio, sys
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.core.client_status import ensure_client_status
from app.models.company import Company
from app.models.invoice import Invoice


async def main(apply: bool):
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Company.id, Company.name).where(Company.id.in_(
            select(Invoice.company_id).where(Invoice.credit_of_id.is_(None), Invoice.status != "annulee"))).order_by(Company.name))).all()
        added = [n for cid, n in rows if await ensure_client_status(db, cid, reason="a déjà des factures")]
        print(f"{len(added)} pastilles « client » {'posées' if apply else 'à poser'}")
        for n in added:
            print(" -", n)
        if apply:
            await db.commit()
        else:
            await db.rollback()

asyncio.run(main("--apply" in sys.argv))
