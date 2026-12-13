"""2026-12-12 (Philippe : « je viens de soumettre mon rapport pour les déplacements… le dernier c'est le 10 décembre, peux-tu
aller les chercher ») : kilométrage du rapport Zoho ER-00011 (après le 16 juin 2026, dernier importé), lu par l'API en
lecture seule, écrit comme les 165 précédents (Achats, « Remboursement d'employé », compte « Remboursements à Philippe »,
catégorie carburant/kilométrage, sans taxe). Doublon = même date et même montant déjà importé. Usage : FICHIER.json [--apply]"""
import asyncio, json, sys, uuid
from collections import Counter
from datetime import date
from decimal import Decimal
from sqlalchemy import select
import app.models  # noqa
from app.core.database import AsyncSessionLocal
from app.models.purchases import Expense

ACC = uuid.UUID("462b2711-d78d-42cf-9dd0-99cf525609f6")   # Remboursements à Philippe
CAT = uuid.UUID("73a5dd40-c3e1-4690-a270-1317b44bfc57")   # Dépenses de carburant/kilométrage
PT = "Remboursement d'employé"


async def main(path, apply):
    rows = [e for e in json.load(open(path)) if e["date"] > "2026-06-16" and "employ" in (e.get("paid_through_account_name") or "")]
    async with AsyncSessionLocal() as db:
        have = Counter((x.expense_date, x.total) for x in (await db.execute(
            select(Expense).where(Expense.paid_through == PT, Expense.expense_date > date(2026, 6, 16)))).scalars())
        new, total = 0, Decimal(0)
        for e in rows:
            k = (date.fromisoformat(e["date"]), Decimal(str(e["total"])).quantize(Decimal("0.01")))
            if have[k]:
                have[k] -= 1; print("déjà là", k); continue
            v = k[1]
            db.add(Expense(expense_date=k[0], category_id=CAT, tax_mode="exclusive", tax_code="aucune", amount=v, subtotal=v,
                           tps_amount=Decimal("0.00"), tvq_amount=Decimal("0.00"), total=v, paid_through=PT, bank_account_id=ACC,
                           source="zoho_import"))
            new += 1; total += v
        print(new, "à ajouter,", total, "$")
        await (db.commit() if apply else db.rollback())
        print("écrit" if apply else "essai seulement (--apply pour écrire)")

asyncio.run(main(sys.argv[1], "--apply" in sys.argv))
