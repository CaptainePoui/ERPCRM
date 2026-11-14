"""2026-11-14 (GO de Philippe) : les 165 dépenses importées « Remboursement d'employé » (kilométrage surtout, notes ER-00001
à ER-00010 de Zoho) sont reliées au compte « Remboursements à Philippe » (type reimbursement, mécanique de la carte,
TASK-044.10). Les virements de remboursement se relient ensuite par la Banque (card-repayment). Usage : [--apply]"""
import asyncio, sys, uuid
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.purchases import Expense
ACC = uuid.UUID("462b2711-d78d-42cf-9dd0-99cf525609f6")
async def main():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Expense).where(Expense.paid_through == "Remboursement d'employé"))).scalars().all()
        print(len(rows), "dépenses,", sum(e.total for e in rows), "$")
        for e in rows:
            e.bank_account_id = ACC
        await (db.commit() if "--apply" in sys.argv else db.rollback())
asyncio.run(main())
