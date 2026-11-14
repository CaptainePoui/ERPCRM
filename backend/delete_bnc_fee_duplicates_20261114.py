"""TASK-044.13 (2026-11-14, Philippe : « on nettoie ») : frais BNC comptes deux fois. La banque montre UN prelevement
« FACTURATION MENSUELLE » par mois (deja une depense reliee) ; l'ancien systeme avait importe les morceaux (forfait 39,99 $
+ virements Interac 1,50/3,00 $) en depenses non reliees. Supprime ces morceaux (par l'endpoint DELETE) quand le mois a son
prelevement relie et que la somme des morceaux ne le depasse pas. Usage : venv/bin/python ... [--apply]"""
import asyncio, json, sys, urllib.request
from sqlalchemy import text
from app.core.database import AsyncSessionLocal

TOK = open("/tmp/claude-1000/-home-simpleip-erpcrm/967a4950-f39d-4925-a439-3fc6264dc97b/scratchpad/tok").read().strip()
SQL = """
with z as (select e.id, e.expense_date, e.total from expenses e join expense_categories c on c.id=e.category_id
  where c.name ilike 'Frais bancaires%' and e.source='zoho_import'
    and not exists(select 1 from bank_transactions t where t.expense_id=e.id)
    and not exists(select 1 from receipt_documents r where r.expense_id=e.id)
    and not exists(select 1 from card_repayment_allocations a where a.expense_id=e.id)),
m as (select date_trunc('month',expense_date) mo, sum(total) zsum, array_agg(id) ids from z group by 1),
b as (select date_trunc('month',t.posted_date) mo, sum(-t.amount) bsum from bank_transactions t
  where t.description ilike 'FACTURATION MENSUELLE%' and t.status='matched' and t.expense_id is not null group by 1)
select to_char(m.mo,'YYYY-MM'), m.zsum, b.bsum, m.ids from m join b on b.mo=m.mo where m.zsum <= b.bsum order by 1"""


async def rows():
    async with AsyncSessionLocal() as db:
        return (await db.execute(text(SQL))).all()

ids, tot = [], 0
for mo, z, b, i in asyncio.run(rows()):
    print(mo, z, "<=", b, len(i)); ids += i; tot += z
print(len(ids), "dépenses,", tot, "$")
if "--apply" in sys.argv:
    bad = 0
    for i in ids:
        r = urllib.request.Request(f"http://localhost:8010/api/v1/purchases/expenses/{i}", method="DELETE", headers={"Authorization": f"Bearer {TOK}"})
        try:
            urllib.request.urlopen(r)
        except Exception as e:
            bad += 1; print("ÉCHEC", i, e)
    print("supprimées :", len(ids) - bad)
