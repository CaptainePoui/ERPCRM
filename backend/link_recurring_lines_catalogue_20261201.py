"""TASK-006.44 étape 1 (GO de Philippe le 2026-12-01) : relier les lignes de factures récurrentes à leur article du catalogue.

Une ligne est reliée seulement si son code (texte avant « — », première ligne) est EXACTEMENT le nom d'un seul article
du catalogue (sans tenir compte des majuscules, des accents ni des espaces). Rien n'est deviné : les autres lignes
restent sans article et sont listées, pour que Philippe choisisse leur article dans l'onglet Entente.
Seule la colonne catalogue_item_id change (description, quantité, prix : intacts).

  ./venv/bin/python link_recurring_lines_catalogue_20261201.py           # simulation
  ./venv/bin/python link_recurring_lines_catalogue_20261201.py --apply   # écrit
"""
import asyncio
import re
import sys
import unicodedata

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models import CatalogueItem, CompanyRecurringBilling, RecurringBillingLine, Company


def fold(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip().lower()


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        by_name: dict[str, list[CatalogueItem]] = {}
        for c in (await db.execute(select(CatalogueItem))).scalars():
            by_name.setdefault(fold(c.name), []).append(c)
        rows = (await db.execute(
            select(RecurringBillingLine, Company.name)
            .join(CompanyRecurringBilling, CompanyRecurringBilling.id == RecurringBillingLine.recurring_billing_id)
            .join(Company, Company.id == CompanyRecurringBilling.company_id)
            .where(RecurringBillingLine.catalogue_item_id.is_(None))
        )).all()
        linked, left = [], []
        for line, company in rows:
            code = fold(line.description.split(" — ")[0].split("\n")[0])
            hit = by_name.get(code, [])
            if len(hit) == 1:
                linked.append((company, line, hit[0]))
                if apply:
                    line.catalogue_item_id = hit[0].id
            else:
                left.append((company, line))
        for company, line, item in linked:
            print(f"RELIÉE   {company[:30]:30} {line.description.splitlines()[0][:40]:40} -> {item.name} ({item.price} $)")
        for company, line in left:
            print(f"À CHOISIR {company[:30]:30} {line.description.splitlines()[0][:60]:60} {line.unit_price} $ x {line.qty}")
        print(f"{len(linked)} reliées, {len(left)} à choisir, sur {len(rows)} lignes sans article")
        if apply:
            await db.commit()
            print("ÉCRIT")
        else:
            print("SIMULATION (rien n'est écrit) — ajouter --apply")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
