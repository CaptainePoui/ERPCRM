"""2026-12-12 (Philippe : le reste à lui rembourser dans sa fiche d'employé) : le compte « Remboursements à Philippe »
est relié à son utilisateur (bank_accounts.user_id). Usage : [--apply]"""
import asyncio, sys, uuid
import app.models  # noqa
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.bank_account import BankAccount
from app.models.user import User

async def main(apply):
    async with AsyncSessionLocal() as db:
        acc = await db.get(BankAccount, uuid.UUID("462b2711-d78d-42cf-9dd0-99cf525609f6"))
        u = (await db.execute(select(User).where(User.email == "philippe@simpleip.tel"))).scalar_one()
        print(acc.name, acc.account_type, "->", u.full_name)
        acc.user_id = u.id
        await (db.commit() if apply else db.rollback())
        print("écrit" if apply else "essai")
asyncio.run(main("--apply" in sys.argv))
