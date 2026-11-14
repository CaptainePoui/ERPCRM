"""TASK-042.21 (2026-11-13, GO de Philippe) : paiements de clients remis sur les factures que Zoho Books indique.

Source : API Zoho Books (lecture seule) -> storage/zoho_payments/zoho_customerpayments_20261113.json, comparee a ERPCRM
(Simple_IP/comparaison_paiements_zoho_erpcrm_2026-11-13.csv) ; plan sans trop-paye : storage/zoho_payments/plan_correction_20261113.json.
  A. paiement ERPCRM trouve (meme compagnie, meme montant, 7 jours) mais sur d'autres factures -> ses repartitions
     remplacees par celles de Zoho (le paiement et son lien bancaire ne changent pas) ;
  B. paiement Zoho sans paiement ERPCRM, depot non classe du meme montant (0 a 7 jours apres) -> depot associe
     (fonction normale de la Banque) aux factures de Zoho.
Ignore (signale) : paiement introuvable a nouveau, repartition deja changee, part payee par le credit, facture d'une autre
compagnie que le paiement. Sauvegarde avant : /home/simpleip/backups/erpcrm_avant_correction_paiements_zoho_20261113.sql

Usage : venv/bin/python fix_payments_from_zoho_20261113.py [--apply]
"""
import asyncio
import csv
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal as D

from sqlalchemy import select

import app.models  # noqa: F401
from app.core.database import AsyncSessionLocal
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.models.invoice import Invoice
from app.models.bank_account import BankTransaction

APPLY = "--apply" in sys.argv
PLAN = json.load(open("storage/zoho_payments/plan_correction_20261113.json"))
OUT = "/home/simpleip/Simple_IP/correction_paiements_zoho_2026-11-13.csv"


def parse(s: str) -> dict:
    return {x.rsplit(" ", 1)[0]: D(x.rsplit(" ", 1)[1]) for x in (s or "").split("; ") if x}


async def main():
    from app.api.v1.endpoints.payments import _recalculate_invoice_status
    from app.api.v1.endpoints.bank import match_transaction, MatchIn, AllocIn
    from app.core import bank_matching as bm
    log, touched = [], set()
    async with AsyncSessionLocal() as db:
        from types import SimpleNamespace     # valeurs simples : rien a relire apres un rollback (essai a blanc)
        invs = {n: SimpleNamespace(id=i, company_id=c) for i, n, c in (await db.execute(
            select(Invoice.id, Invoice.number, Invoice.company_id).where(Invoice.credit_of_id.is_(None)))).all()}
        nums = {v.id: k for k, v in invs.items()}
        used = set()
        # A. repartitions remplacees
        for r in PLAN["moves"]:
            E, A = parse(r["Factures selon Zoho"]), parse(r["Factures dans ERPCRM"])
            amt, zd = D(r["Montant"]), date.fromisoformat(r["Date Zoho"])
            if any(n not in invs for n in E):
                log.append([*r.values(), "ignoré : facture Zoho absente"]); continue
            comp = {invs[n].company_id for n in E}
            cands = (await db.execute(select(ClientPayment).where(ClientPayment.company_id.in_(comp), ClientPayment.amount == amt,
                                                                  ClientPayment.status == "confirmed"))).scalars().all()
            pick = None
            for p in sorted(cands, key=lambda p: abs((p.received_at - zd).days) if p.received_at else 999):
                if p.id in used or not p.received_at or abs((p.received_at - zd).days) > 7:
                    continue
                al = (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == p.id))).scalars().all()
                cur = defaultdict(D)
                for a in al:
                    cur[nums.get(a.invoice_id, "?")] += a.amount_allocated
                if dict(cur) == A:
                    pick = (p, al)
                    break
            if not pick:
                log.append([*r.values(), "ignoré : paiement ERPCRM plus retrouvé tel quel"]); continue
            p, al = pick
            pcomp = p.company_id
            if any(a.from_credit for a in al):
                log.append([*r.values(), "ignoré : une part vient du crédit du client"]); continue
            if any(invs[n].company_id != pcomp for n in E):
                log.append([*r.values(), "ignoré : facture Zoho d'une autre compagnie que le paiement"]); continue
            used.add(p.id)
            for a in al:
                touched.add(a.invoice_id)
                await db.delete(a)
            for n, v in E.items():
                db.add(PaymentAllocation(payment_id=p.id, invoice_id=invs[n].id, amount_allocated=v))
                touched.add(invs[n].id)
            p.notes = ((p.notes or "") + " — factures corrigées selon l'historique de paiement (2026-11-13)").strip(" —")
            log.append([*r.values(), "corrigé"])
        await db.flush()
        for iid in touched:
            await _recalculate_invoice_status(iid, db)
        if APPLY:
            await db.commit()
        else:
            await db.rollback()
        # B. depots non classes associes (fonction normale de la Banque ; a blanc : verifie seulement)
        for r, tx_id in PLAN["deposits"]:
            E = parse(r["Factures selon Zoho"])
            tx = await db.get(BankTransaction, tx_id)
            if not tx or tx.status != "unclassified" or any(n not in invs for n in E) or len({invs[n].company_id for n in E}) != 1:
                log.append([*r.values(), "ignoré : dépôt déjà classé ou factures de plusieurs compagnies"]); continue
            cid = invs[next(iter(E))].company_id
            if APPLY:
                body = MatchIn(company_id=cid, method_code=bm.guess_method(tx.description), remember_payee=False,
                               allocations=[AllocIn(invoice_id=invs[n].id, amount=float(v)) for n, v in E.items()])
                await match_transaction(tx.id, body, db)
            log.append([*r.values(), f"dépôt du {tx.posted_date} associé"])
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date Zoho", "Client Zoho", "Montant", "Factures selon Zoho", "Avant", "Factures ERPCRM avant", "Paiement ERPCRM", "Action"])
        w.writerows(log)
    from collections import Counter
    print("APPLIQUÉ" if APPLY else "ESSAI À BLANC", Counter(x[-1].split(" : ")[0] if x[-1].startswith("ignoré") else x[-1][:6] for x in log))


asyncio.run(main())
