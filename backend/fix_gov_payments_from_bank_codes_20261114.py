"""TASK-043.9 (2026-11-14) : paiements gouvernementaux reclasses d'apres la liste des paiements de facture de la banque
fournie par Philippe (numeros de paiement Revenu Quebec : 2 lettres = periode, fin du numero = dossier).

Lecture des numeros (verifiee sur les 60 paiements deja classes) :
  1re lettre = annee (K 2019, L 2020, M 2021, N 2022, P 2023, Q 2024, R 2025, S 2026)
  2e lettre  = fin de la periode (C mars, F juin, J septembre, M decembre)
  ...15002 = TPS et TVQ ensemble ; ...14957 = TPS seule ; ...14057 = TVQ seule ; ...10353 = impot (exercice termine en juin)
Le « / 911 » du releve est le surnom du beneficiaire dans la banque, jamais la taxe 911 (Philippe 2026-11-14).

Passe par les vrais endpoints (unmatch, suppression de l'ancienne depense, match-government / match-withdrawal).
Usage : python3 fix_gov_payments_from_bank_codes_20261114.py [--apply]
"""
import json
import sys
import urllib.request

TOK = open("/tmp/claude-1000/-home-simpleip-erpcrm/967a4950-f39d-4925-a439-3fc6264dc97b/scratchpad/tok").read().strip()
BASE = "http://localhost:8010/api/v1"
APPLY = "--apply" in sys.argv


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOK}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


Q = {"C": ("01-01", "03-31"), "F": ("04-01", "06-30"), "J": ("07-01", "09-30"), "M": ("10-01", "12-31")}
YEAR = {"K": 2019, "L": 2020, "M": 2021, "N": 2022, "P": 2023, "Q": 2024, "R": 2025, "S": 2026}


def quarter(code):
    y, (s, e) = YEAR[code[0].upper()], Q[code[1].upper()]
    return f"{y}-{s}", f"{y}-{e}"


def fiscal_june(code):          # impot : exercice du 1er juillet au 30 juin
    y = YEAR[code[0].upper()]
    return f"{y - 1}-07-01", f"{y}-06-30"


# (date, montant, numero de paiement de la banque)
GOV = [
    # NB : le 770,85 $ du 2025-02-27 (« QM ») avait d'abord ete deplace sur 2024 T4 ; ERREUR corrigee le meme jour :
    # la declaration de 2024 T3 du 2025-02-27 vaut exactement 770,85 $ (liste de Philippe du 2026-10-07) -> remis sur 2024 T3
    ("2019-12-17", 676.49, "KM012266989400015002"),
    ("2020-09-04", 617.36, "LC012266989400015002"),
    ("2020-09-04", 930.60, "LF012266989400015002"),
    ("2021-01-11", 374.30, "LJ012266989400015002"),
    ("2024-10-01", 1539.63, "QJ012266989400015002"),
    ("2022-12-20", 384.49, "NC778268073000014957"),
    ("2022-12-20", 198.09, "NF678268073000014957"),
    ("2022-12-20", 343.40, "NJ678268073000014957"),
    ("2024-08-05", 29.92, "PF678268073000014957"),
    ("2024-10-01", 51.50, "PF678268073000014957"),
    ("2024-10-01", 30.35, "PJ678268073000014957"),
    ("2024-10-01", 473.93, "PM778268073000014957"),
    ("2024-10-01", 215.51, "QC778268073000014957"),
    ("2024-10-01", 511.32, "QF678268073000014957"),
    ("2020-12-10", 213.03, "LF012266989400010353"),
    ("2023-02-06", 878.70, "NF012266989400010353"),
]


# Numero de la banque et note de l'ancien systeme en desaccord : la note fait foi (GO de Philippe 2026-11-14) --
# le beneficiaire de la banque a ete reutilise d'un paiement a l'autre sans changer le code
OVERRIDE = {
    ("2021-01-11", 374.30): {"kind": "tps_tvq", "period_start": "2020-10-01", "period_end": "2020-12-31"},  # « Premier paiement ... 1 Octobre - 31 Décembre 2020 »
    ("2020-12-10", 213.03): {"kind": "tps_tvq", "period_start": "2020-07-01", "period_end": "2020-09-30"},  # « Pas assez payer de TPS/TVH - TVQ 1 Juillet - 30 Septembre 2020 »
    # Paye d'avance (dossier TVQ) : seul versement libre pour 2024 T4, declare le 2026-02-02 (1 271,81 $, « toutes payees ») ; reste = frais de retard
    ("2024-10-01", 1539.63): {"kind": "tps_tvq", "period_start": "2024-10-01", "period_end": "2024-12-31"},
}
# Faits a la main par les memes endpoints le 2026-11-14 : 363,00 $ Canadian Tire (match-withdrawal, « Facture dépense perdue (carte) »),
# 934,96 $ (card-repayment, Mastercard Elite), ARC 474,62 $ / 507,08 $ (impot T2, exercices 2025 et 2026) et 826,00 $ (retenues 2024).


def payload(code):
    acct = code[-5:]
    if acct == "10353":
        s, e = fiscal_june(code)
        return {"kind": "impot_societe", "period_start": s, "period_end": e}
    s, e = quarter(code)
    p = {"kind": "tps_tvq", "period_start": s, "period_end": e}
    if acct == "14957":
        p["part"] = "tps"
    elif acct == "14057":
        p["part"] = "tvq"
    return p


def main():
    import asyncio
    from datetime import date
    from decimal import Decimal
    from sqlalchemy import select, text
    from app.core.database import AsyncSessionLocal

    async def txs():
        out = {}
        async with AsyncSessionLocal() as db:
            for d, a, code in GOV + [("2020-10-02", 363.00, "carte")]:
                r = (await db.execute(text(
                    "select t.id, t.status, t.expense_id, t.tax_payment_id, e.description, e.source, "
                    "(select count(*) from receipt_documents rd where rd.expense_id=e.id) "
                    "from bank_transactions t left join expenses e on e.id=t.expense_id "
                    "where t.amount = :a and t.posted_date between cast(:d as date) - 2 and cast(:d as date) + 4 and t.amount < 0 "
                    "order by abs(t.posted_date - cast(:d as date))"), {"a": -Decimal(str(a)), "d": date.fromisoformat(d)})).all()
                used = {v[0] for v in out.values() if v}
                r = [x for x in r if x[0] not in used]
                out[(d, a, code)] = r[0] if r else None
        return out
    found = asyncio.run(txs())

    for (d, a, code), r in found.items():
        if code == "carte":
            continue
        p = OVERRIDE.get((d, a)) or payload(code)
        if r is None:
            print(f"!! {d} {a} {code} : transaction introuvable")
            continue
        tid, status, exp_id, tp_id, desc, src, nrec = r
        old = f"dépense « {desc} » ({src})" if exp_id else ("versement existant" if tp_id else status)
        if nrec:
            print(f"!! {d} {a} : la dépense a {nrec} reçu(s) attaché(s) -- laissée telle quelle")
            continue
        st, prev = call("POST", f"/bank/transactions/{tid}/government-preview", p)
        print(f"{d} {a:>8} {code[:2]} {code[-5:]} -> {p['kind']} {p.get('part') or ''} {p['period_start']}..{p['period_end']} | avant : {old}"
              f" | aperçu {st}: {({k: prev.get(k) for k in ('tps', 'tvq', 'amount', 'penalty', 'declared')} if st == 200 else prev)}")
        if not APPLY:
            continue
        if status == "matched":
            st, res = call("POST", f"/bank/transactions/{tid}/unmatch")
            if st != 200:
                print("   ÉCHEC unmatch", st, res); continue
            if exp_id:
                st2, _ = call("DELETE", f"/purchases/expenses/{exp_id}")
                if st2 not in (204, 404):
                    print("   ÉCHEC suppression dépense", st2); continue
        note = f"Numéro de paiement de la banque {code}" + (f" — remplace la dépense « {desc} »" if exp_id else "")
        st, res = call("POST", f"/bank/transactions/{tid}/match-government", {**p, "note": note})
        print("   ->", st, res.get("status") if isinstance(res, dict) else res, (res or {}).get("detail", ""))

    # Carte Canadian Tire personnelle de Philippe (carte de secours quand l'Elite bloquait) : achats de l'entreprise, detail perdu
    r = found[("2020-10-02", 363.00, "carte")]
    print(f"2020-10-02 363.00 carte Canadian Tire -> dépense « Facture dépense perdue (carte) », sans taxes | état : {r[1] if r else 'introuvable'}")
    if APPLY and r and r[1] == "unclassified":
        async def cat():
            async with AsyncSessionLocal() as db:
                return (await db.execute(text("select id from expense_categories where name='Facture dépense perdue (carte)'"))).scalar()
        cid = str(asyncio.run(cat()))
        st, res = call("POST", f"/bank/transactions/{r[0]}/match-withdrawal", {"new_expense": {
            "category_id": cid, "tax_code": "aucune",
            "description": "Achats de l'entreprise payés avec la carte Canadian Tire personnelle de Philippe (carte Élite bloquée), détail perdu"},
            "remember_payee": False})
        print("   ->", st, res.get("status"), res.get("detail", ""))


if __name__ == "__main__":
    main()
