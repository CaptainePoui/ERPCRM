"""TASK-042.21 (2026-11-13, GO de Philippe : « reconstruis les paiements client par client… je ne veux pas que Zoho soit
dans mon gestionnaire de clients, je veux que tu confirmes avec Zoho et que tu les jumelles dans mon gestionnaire » ;
« répare les chaînes »).

Zoho Books (lu par l'API, lecture seule : storage/zoho_payments/zoho_customerpayments_20261113.json) sert seulement a
CONFIRMER quelles factures chaque paiement payait ; tout est fait dans ERPCRM, aucun texte « Zoho » n'est ecrit.

1. Jumelage, tous les clients d'un coup : chaque paiement de l'historique <-> un paiement ERPCRM confirme (hors troc) de la
   meme compagnie (ou famille) et du meme montant, le plus proche en date (un seul jumelage par paiement, les plus proches
   d'abord ; un paiement deja sur les bonnes factures passe en premier). Ses repartitions = celles de l'historique.
2. Depots non classes : paiement de l'historique sans jumeau -> depot du meme montant 0 a 7 jours apres, ou depot = somme de
   2 a 4 paiements sans jumeau d'une meme compagnie (ou famille) -> associe (fonction normale de la Banque).
3. Garde : une facture qui finirait trop payee -> les jumelages et depots qui la touchent sont retires du plan (signales) ;
   un depot associe automatiquement (source bank_import) qui occupe une facture que l'historique donne a un autre paiement
   est defait et repasse par la regle de la periode.
Sauvegarde : /home/simpleip/backups/erpcrm_avant_reconstruction_paiements_20261113.sql (faite avant --apply).
Usage : venv/bin/python rebuild_payments_from_history_20261113.py [--apply]
"""
import asyncio
import csv
import json
import re
import sys
from collections import defaultdict, Counter
from datetime import date
from decimal import Decimal as D
from itertools import combinations
from types import SimpleNamespace

from sqlalchemy import select

import app.models  # noqa: F401
from app.core.database import AsyncSessionLocal
from app.models.client_payment import ClientPayment, PaymentAllocation
from app.models.invoice import Invoice
from app.models.bank_account import BankTransaction

APPLY = "--apply" in sys.argv
Z = json.load(open("storage/zoho_payments/zoho_customerpayments_20261113.json"))
OUT = "/home/simpleip/Simple_IP/reconstruction_paiements_2026-11-13.csv"
CENT = D("0.005")


def num(n: str) -> str:
    return re.sub(r"^\s*n[º°o]\s*", "", n or "").strip()


async def main():
    from app.core.company_tree import family_ids
    log = []
    async with AsyncSessionLocal() as db:
        invs = {n: SimpleNamespace(id=i, company_id=c, total=D(t), status=s) for i, n, c, t, s in (await db.execute(
            select(Invoice.id, Invoice.number, Invoice.company_id, Invoice.total, Invoice.status).where(Invoice.credit_of_id.is_(None)))).all()}
        num_of = {v.id: k for k, v in invs.items()}
        fam_cache = {}

        async def fam(cid):
            if cid not in fam_cache:
                fam_cache[cid] = set(await family_ids(db, cid))
            return fam_cache[cid]

        pays = {p.id: SimpleNamespace(id=p.id, company_id=p.company_id, amount=D(p.amount), received_at=p.received_at, source=p.source,
                                      method=p.method_code) for p in (await db.execute(select(ClientPayment).where(
            ClientPayment.status == "confirmed", ClientPayment.method_code != "troc"))).scalars().all()}
        allocs = defaultdict(dict)
        credit_part = set()
        for a in (await db.execute(select(PaymentAllocation))).scalars().all():
            allocs[a.payment_id][a.invoice_id] = allocs[a.payment_id].get(a.invoice_id, D(0)) + D(a.amount_allocated)
            if a.from_credit:
                credit_part.add(a.payment_id)
        tx_of = {t.client_payment_id: t.id for t in (await db.execute(select(BankTransaction).where(BankTransaction.client_payment_id.is_not(None)))).scalars().all()}
        unc = [SimpleNamespace(id=t.id, day=t.posted_date, amount=D(t.amount), desc=t.description) for t in (await db.execute(
            select(BankTransaction).where(BankTransaction.status == "unclassified", BankTransaction.amount > 0))).scalars().all()]

        # Paiements de l'historique : repartition par facture ERPCRM
        hist = []
        for zp in Z["payments"]:
            det = Z["details"].get(zp["payment_id"]) or [{"invoice_number": n, "amount_applied": zp["amount"]} for n in (zp["invoice_numbers"] or "").split(",") if n]
            E, ok = {}, True
            for x in det:
                n = num(x["invoice_number"])
                if n not in invs or invs[n].status in ("brouillon", "annulee"):
                    ok = False
                    break
                E[invs[n].id] = E.get(invs[n].id, D(0)) + D(str(x["amount_applied"])).quantize(D("0.01"))
            hist.append(SimpleNamespace(zid=zp["payment_id"], day=date.fromisoformat(zp["date"]), amount=D(str(zp["amount"])).quantize(D("0.01")),
                                        client=zp["customer_name"], E=E, ok=ok, comps={invs[num(x["invoice_number"])].company_id for x in det if num(x["invoice_number"]) in invs}))
        for cid in {p.company_id for p in pays.values()} | {c for h in hist for c in h.comps}:
            await fam(cid)                       # familles lues d'avance (comparaisons sans attente ensuite)
        F = fam_cache
        # 1. Jumelage global
        edges = []
        by_amt = defaultdict(list)
        for p in pays.values():
            by_amt[p.amount].append(p)
        for h in hist:
            if not h.ok:
                continue
            for p in by_amt.get(h.amount, []):
                if not p.received_at or p.id in credit_part:
                    continue
                if not any(p.company_id in F[c] or c in F[p.company_id] for c in h.comps):
                    continue
                days = abs((p.received_at - h.day).days)
                if days > 400:
                    continue
                edges.append((allocs[p.id] != h.E, days, id(h), h, p))
        edges.sort(key=lambda e: (e[0], e[1]))
        pair, used_p = {}, set()
        for _, days, hid, h, p in edges:          # d'abord les jumeaux proches (10 jours au plus)
            if days > 10 or hid in pair or p.id in used_p:
                continue
            pair[hid] = p
            used_p.add(p.id)
        # 1b. Un paiement ERPCRM (lie a la banque, qui fait foi pour le montant et la date) sans jumeau = somme de 2 ou 3
        #     paiements de l'historique du meme client sans jumeau, dates libres (Construction Nationale : depot de 1 444,32 $
        #     du 2026-07-16 = deux paiements de 722,16 $ notes au 2026-07-16 et au 2026-02-05)
        lone_h = [h for h in hist if h.ok and id(h) not in pair]
        group = {}
        for p in sorted(pays.values(), key=lambda p: p.received_at or date.min):
            if p.id in used_p or p.id in credit_part or not tx_of.get(p.id) or not p.received_at:
                continue
            near = [h for h in lone_h if id(h) not in group and any(p.company_id in F[c] or c in F[p.company_id] for c in h.comps)
                    and abs((p.received_at - h.day).days) <= 400]
            near.sort(key=lambda h: abs((p.received_at - h.day).days))
            hit = None
            for r in (2, 3):
                for combo in combinations(near[:12], r):
                    if sum(h.amount for h in combo) == p.amount:
                        hit = combo
                        break
                if hit:
                    break
            if hit:
                E = defaultdict(D)
                for h in hit:
                    for iid, v in h.E.items():
                        E[iid] += v
                merged = SimpleNamespace(zid="+".join(h.zid for h in hit), day=hit[0].day, amount=p.amount, client=hit[0].client,
                                         E=dict(E), ok=True, comps={c for h in hit for c in h.comps})
                hist.append(merged)
                for h in hit:
                    group[id(h)] = merged
                    pair[id(h)] = p             # ne sont plus « sans jumeau »
                pair[id(merged)] = p
                used_p.add(p.id)
        # 1c. Enfin les jumeaux eloignes (paiement note a une autre date), les plus proches d'abord
        for _, days, hid, h, p in sorted(edges, key=lambda e: (e[1], e[0])):
            if hid in pair or p.id in used_p or hid in group:
                continue
            pair[hid] = p
            used_p.add(p.id)
        # 2. Depots pour les paiements sans jumeau
        lone = [h for h in hist if h.ok and id(h) not in pair]
        dep_plan, used_t = {}, set()
        for h in sorted(lone, key=lambda h: h.day):
            t = next((t for t in unc if t.id not in used_t and t.amount == h.amount and 0 <= (t.day - h.day).days <= 7), None)
            if t:
                dep_plan[t.id] = (t, [h])
                used_t.add(t.id)
        lone = [h for h in lone if not any(h in v[1] for v in dep_plan.values())]
        for t in sorted(unc, key=lambda t: t.day):
            if t.id in used_t:
                continue
            near = [h for h in lone if 0 <= (t.day - h.day).days <= 7 and not any(h in v[1] for v in dep_plan.values())][:14]
            hit = None
            for r in (2, 3, 4):
                for combo in combinations(near, r):
                    if sum(h.amount for h in combo) == t.amount:
                        hit = combo
                        break
                if hit:
                    break
            if hit:
                dep_plan[t.id] = (t, list(hit))
                used_t.add(t.id)

        # 3. Simulation des soldes et garde anti trop-paye
        hist_by_id = {id(h): h for h in hist}
        changes = {}
        for hid, p in pair.items():
            if hid in group:
                continue                         # partie d'un regroupement : c'est le regroupement qui compte
            h = hist_by_id[hid]
            if allocs[p.id] != h.E:
                changes[p.id] = h
        drop_tx = set()               # depots associes automatiquement (bank_import) a defaire

        def simulate():
            paid = defaultdict(D)
            for pid, al in allocs.items():
                if pid not in pays and pid not in credit_part:
                    pass
                src = changes[pid].E if pid in changes else al
                if pid in pays and tx_of.get(pid) in drop_tx:
                    continue
                for iid, v in src.items():
                    paid[iid] += v
            for t, hs in dep_plan.values():
                for h in hs:
                    for iid, v in h.E.items():
                        paid[iid] += v
            return paid

        totals = {v.id: v.total for v in invs.values()}
        while True:
            paid = simulate()
            over = {iid for iid, v in paid.items() if iid in totals and v > totals[iid] + CENT}
            if not over:
                break
            # les depots associes automatiquement qui occupent ces factures sans jumeau dans l'historique : a defaire
            freed = False
            for pid, al in allocs.items():
                p = pays.get(pid)
                if p and p.source == "bank_import" and pid not in used_p and tx_of.get(pid) and tx_of[pid] not in drop_tx and set(al) & over:
                    drop_tx.add(tx_of[pid])
                    freed = True
            if freed:
                continue
            for pid in [pid for pid, h in changes.items() if set(h.E) & over or set(allocs[pid]) & over]:
                if "--why" in sys.argv:
                    for iid in set(changes[pid].E) & over:
                        occ = [(str(pays[q].received_at) if q in pays else "?", str(v), pays[q].source if q in pays else "hors liste (troc/autre)",
                                "jumelé" if q in used_p else "SANS jumeau", "change" if q in changes else "")
                               for q, al in allocs.items() for i2, v in al.items() if i2 == iid]
                        print("CONFLIT", changes[pid].day, changes[pid].client[:22], changes[pid].amount, "facture", num_of[iid], "total", totals[iid], "occupée par", occ)
                log.append(["conflit (facture trop payée)", str(changes[pid].day), changes[pid].client, str(changes[pid].amount)])
                del changes[pid]
            for tid in [tid for tid, (t, hs) in dep_plan.items() if any(set(h.E) & over for h in hs)]:
                t, hs = dep_plan.pop(tid)
                log.append(["conflit dépôt (facture trop payée)", str(t.day), hs[0].client, str(t.amount)])

        multi = [tid for tid, (t, hs) in dep_plan.items() if len({c for h in hs for c in h.comps}) > 1
                 and not all(any(c2 in F[c1] for c1 in hs[0].comps) for h in hs for c2 in h.comps)]
        multi_plan = {}                         # TASK-042.22 : depot de plusieurs clients -> une part par client
        for tid in multi:
            multi_plan[tid] = dep_plan.pop(tid)
            t, hs = multi_plan[tid]
            log.append(["dépôt groupé de plusieurs clients (à répartir)", str(t.day), " + ".join(h.client for h in hs), str(t.amount)])
        print("dépôts de plusieurs clients à répartir:", len(multi_plan))
        print("jumelés:", len(pair), "/", sum(1 for h in hist if h.ok), "; paiements à remettre sur leurs factures:", len(changes),
              "; dépôts à associer:", len(dep_plan), "(groupés:", sum(1 for t, hs in dep_plan.values() if len(hs) > 1), ")",
              "; dépôts automatiques à défaire et repasser:", len(drop_tx), "; sans jumeau ni dépôt:",
              sum(1 for h in hist if h.ok and id(h) not in pair) - sum(len(hs) for _, hs in dep_plan.values()),
              "; historique hors ERPCRM (facture absente):", sum(1 for h in hist if not h.ok))
        print(Counter(x[0] for x in log))

        if APPLY:
            from app.api.v1.endpoints.payments import _recalculate_invoice_status
            from app.api.v1.endpoints.bank import match_transaction, unmatch_transaction, MatchIn, AllocIn
            from app.core import bank_matching as bm
            touched = set()
            for tid in drop_tx:                                  # defaits d'abord (liberent leurs factures)
                await unmatch_transaction(tid, db, None)
                log.append(["dépôt automatique défait", str(tid), "", ""])
            for pid, h in changes.items():
                for a in (await db.execute(select(PaymentAllocation).where(PaymentAllocation.payment_id == pid))).scalars().all():
                    touched.add(a.invoice_id)
                    await db.delete(a)
                await db.flush()
                for iid, v in h.E.items():
                    db.add(PaymentAllocation(payment_id=pid, invoice_id=iid, amount_allocated=v))
                    touched.add(iid)
                cp = await db.get(ClientPayment, pid)
                cp.notes = ((cp.notes or "") + " — factures corrigées selon l'historique de paiement (2026-11-13)").strip(" —")
                log.append(["paiement remis sur ses factures", str(h.day), h.client, str(h.amount)])
            await db.flush()
            for iid in touched:
                await _recalculate_invoice_status(iid, db)
            await db.commit()
            for tid, (t, hs) in dep_plan.items():
                E = defaultdict(D)
                for h in hs:
                    for iid, v in h.E.items():
                        E[iid] += v
                await match_transaction(t.id, MatchIn(method_code=bm.guess_method(t.desc), remember_payee=False,
                                                      allocations=[AllocIn(invoice_id=i, amount=float(v)) for i, v in E.items()]), db, None)
                log.append(["dépôt associé" + (" (groupé)" if len(hs) > 1 else ""), str(t.day), " + ".join(h.client for h in hs), str(t.amount)])
            from app.api.v1.endpoints.bank import create_split, SplitPartIn
            for tid, (t, hs) in multi_plan.items():
                per = defaultdict(lambda: defaultdict(D))
                inv_comp = {v.id: v.company_id for v in invs.values()}
                for h in hs:
                    for iid, v in h.E.items():
                        per[inv_comp[iid]][iid] += v
                parts = [SplitPartIn(company_id=c, amount=float(sum(al.values())), proof="historique de paiement",
                                     allocations=[AllocIn(invoice_id=i, amount=float(v)) for i, v in al.items()]) for c, al in per.items()]
                tx = await db.get(BankTransaction, t.id)
                await create_split(db, tx, parts, bm.guess_method(t.desc))
                log.append(["dépôt de plusieurs clients réparti", str(t.day), " + ".join(h.client for h in hs), str(t.amount)])
            for tid in drop_tx:                                  # repasse par la regle de la periode
                tx = await db.get(BankTransaction, tid)
                if tx and tx.status == "unclassified" and tx.company_id:
                    sug = await bm.best_exact(db, tx)
                    if sug:
                        from app.api.v1.endpoints.bank import _match_body
                        await match_transaction(tx.id, _match_body(sug), db, None)
                        tx = await db.get(BankTransaction, tid)
                        tx.auto_matched = True
                        await db.commit()
                        log.append(["dépôt repassé (règle de la période)", str(tx.posted_date), str(sug.get("number")), str(tx.amount)])
        else:
            await db.rollback()
    with open(OUT, "w", newline="") as f:
        csv.writer(f).writerows([["Action", "Date", "Client", "Montant"], *log])
    print("APPLIQUÉ" if APPLY else "ESSAI À BLANC", "— détail :", OUT)


asyncio.run(main())
