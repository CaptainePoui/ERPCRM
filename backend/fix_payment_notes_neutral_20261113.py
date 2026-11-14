"""2026-11-13 : la note ajoutee par fix_payments_from_zoho_20261113.py nommait Zoho (regle de Philippe : jamais « Zoho »
a l'ecran, TASK-005.11). Remplacee par un texte neutre. Usage : venv/bin/python fix_payment_notes_neutral_20261113.py [--apply]"""
import asyncio, sys
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.client_payment import ClientPayment
OLD, NEW = " — factures corrigées selon Zoho Books (2026-11-13)", " — factures corrigées selon l'historique de paiement (2026-11-13)"
async def main():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(ClientPayment).where(ClientPayment.notes.contains("selon Zoho Books")))).scalars().all()
        for p in rows:
            p.notes = p.notes.replace(OLD, NEW).replace("factures corrigées selon Zoho Books (2026-11-13)", NEW.lstrip(" —"))
        print(len(rows), "notes", "corrigées" if "--apply" in sys.argv else "à corriger (essai)")
        await (db.commit() if "--apply" in sys.argv else db.rollback())
asyncio.run(main())
