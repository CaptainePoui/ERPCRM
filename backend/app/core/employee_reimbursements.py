"""Ce qu'on doit à un employé (2026-12-12, Philippe : « je vois rien que les remboursements de ma nouvelle application…
je vais bientôt me rembourser, ça serait intéressant d'avoir la bonne valeur »). Deux sources, lues sans copie :
- app : ses dépenses de l'app pas encore remboursées (employee_expenses actives, remboursables, reçus vérifiés) ;
- avant l'app : son compte « reimbursement » des livres (bank_accounts.user_id), dont le reste se calcule comme une
  carte (card_account : chaque virement de remboursement relié dans Banque couvre les plus vieilles dépenses d'abord)."""
from decimal import Decimal
from sqlalchemy import or_, select, func

from app.core.card_account import charges, summary
from app.models.bank_account import BankAccount
from app.models.mobile import EmployeeExpense


def _app_owed_q(uid):
    return [EmployeeExpense.user_id == uid, EmployeeExpense.status == "active", EmployeeExpense.reimbursable.is_(True),
            or_(EmployeeExpense.kind == "km", EmployeeExpense.confirmed.is_(True))]


async def owed(db, uid, detail: bool = False) -> dict:
    n, tot = (await db.execute(select(func.count(), func.coalesce(func.sum(EmployeeExpense.amount), 0)).where(*_app_owed_q(uid)))).first()
    app = {"n": n, "total": float(tot or 0)}
    before = {"n": 0, "total": 0.0, "charges_total": 0.0, "repaid_total": 0.0, "years": []}
    for acc in (await db.execute(select(BankAccount).where(BankAccount.user_id == uid, BankAccount.account_type == "reimbursement"))).scalars().all():
        s = await summary(db, acc)
        before["n"] += s["open_count"]; before["total"] += s["to_repay"]
        before["charges_total"] += s["charges_total"]; before["repaid_total"] += s["repaid_total"]
        if detail:
            years: dict = {}
            for c in await charges(db, acc.id):
                y = years.setdefault(c["date"].year, {"year": c["date"].year, "n": 0, "total": Decimal(0), "remaining": Decimal(0)})
                y["n"] += 1; y["total"] += c["amount"]; y["remaining"] += c["remaining"]
            before["years"] += [{**y, "total": float(y["total"]), "remaining": float(y["remaining"])} for y in years.values()]
    before["years"].sort(key=lambda y: y["year"], reverse=True)
    out = {"n": app["n"] + before["n"], "total": round(app["total"] + before["total"], 2), "app": app, "before": before}
    if detail:
        yr = func.extract("year", EmployeeExpense.expense_date)
        rows = (await db.execute(select(yr, EmployeeExpense.status, EmployeeExpense.kind,
                                        func.count(), func.coalesce(func.sum(EmployeeExpense.amount), 0))
                                 .where(EmployeeExpense.user_id == uid, EmployeeExpense.status != "retiree", EmployeeExpense.reimbursable.is_(True))
                                 .group_by(yr, EmployeeExpense.status, EmployeeExpense.kind))).all()
        years: dict = {}
        for y, st, kind, c, amt in rows:
            d = years.setdefault(int(y), {"year": int(y), "n": 0, "total": 0.0, "remaining": 0.0})
            d["n"] += c; d["total"] += float(amt)
            if st == "active":
                d["remaining"] += float(amt)
        app["years"] = sorted(years.values(), key=lambda y: y["year"], reverse=True)
    return out


async def last_reimbursement(db, uid):
    """Date du dernier remboursement reçu (TASK-064.2, Philippe 2026-12-17 : « ça fait combien de temps que je me suis
    pas fait rembourser ») : le plus récent entre une dépense de l'app marquée remboursée et un virement de remboursement
    relié à son compte de remboursement dans Banque. None = jamais."""
    from app.core.card_account import repayments
    dates = []
    r = (await db.execute(select(func.max(EmployeeExpense.reimbursed_at)).where(EmployeeExpense.user_id == uid))).scalar()
    if r:
        dates.append(r.date())
    for acc in (await db.execute(select(BankAccount).where(BankAccount.user_id == uid, BankAccount.account_type == "reimbursement"))).scalars().all():
        reps = await repayments(db, acc.id)
        if reps:
            dates.append(max(t.posted_date for t in reps))
    return max(dates) if dates else None

