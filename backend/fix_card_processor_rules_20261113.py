"""2026-11-13 : les regles « beneficiaire -> client » d'un processeur de cartes (Elavon, GBL, Stripe…) sont retirees : il
verse les paiements de tous les clients qui paient par carte (la regle Elavon basculait entre HB Architectes et KIKO).
Le cote fournisseur (frais, compte de depense) est garde. Usage : venv/bin/python fix_card_processor_rules_20261113.py [--apply]"""
import asyncio, sys
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankPayeeRule
from app.core.bank_matching import card_processor
async def main():
    async with AsyncSessionLocal() as db:
        rows = [r for r in (await db.execute(select(BankPayeeRule).where(BankPayeeRule.company_id.is_not(None)))).scalars().all() if card_processor(r.payee_key)]
        for r in rows:
            print(r.payee_key, "-> client retiré", "(fournisseur gardé)" if r.vendor_id else "")
            r.company_id = None
            if not r.vendor_id and not r.category_id:
                await db.delete(r)
        await (db.commit() if "--apply" in sys.argv else db.rollback())
        print(len(rows), "règle(s)", "corrigée(s)" if "--apply" in sys.argv else "à corriger (essai)")
asyncio.run(main())
