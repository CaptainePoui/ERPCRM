"""Analyse des recus deposes (TASK-044.1) -- un a la fois, le plus vieux depot d'abord.

Lecture (pdftotext / Tesseract) -> IA locale (lecture des champs) -> verifications du programme.
Tout est vert et aucune depense identique n'existe deja -> depense creee (fichier joint) puis liee au
retrait bancaire s'il est unique ; sinon « A verifier » (lecture pre-remplie, corrigee par Philippe).
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.core import zeko
from app.core.database import AsyncSessionLocal
from app.core.receipt_reader import ReadError, extract_text, ai_extract, normalize, settle, check, to_json
from app.models.purchases import ReceiptDocument, Expense, ExpenseCategory, Vendor

log = logging.getLogger("receipt_poller")

_POLL_INTERVAL = 15


def _file_tokens(name: str) -> set[str]:
    from app.core.bank_matching import _tokens
    return {t for t in _tokens(re.sub(r"\.[a-z0-9]{2,4}$", "", name.lower())) if not t.isdigit() and len(t) > 2}


async def vendor_examples(db, text: str, filename: str) -> tuple:
    """Fournisseur reconnu + lectures validees de ses factures (les plus recentes d'abord). C'est
    l'« entrainement » de l'IA : chaque facture validee ou corrigee par Philippe devient l'exemple des
    suivantes. Reconnaissance : 1) nom de fichier semblable a celui d'une facture deja validee du
    fournisseur (« Bell_Cell… » -> Bell Cellulaire) ; 2) nom du fournisseur dans le nom du fichier ou le
    texte (« scopserv.com » -> ScopServ) -- a egalite entre plusieurs fournisseurs, aucun n'est choisi."""
    from app.core.bank_matching import _tokens
    ft = _file_tokens(filename)
    by_file: dict = {}
    if ft:
        for vid, fname in (await db.execute(select(Expense.vendor_id, ReceiptDocument.filename)
                                            .join(Expense, Expense.id == ReceiptDocument.expense_id)
                                            .where(ReceiptDocument.status == "created", Expense.vendor_id.is_not(None)))).all():
            other = _file_tokens(fname)
            if other and len(ft & other) / len(ft | other) >= 0.5:
                by_file[vid] = by_file.get(vid, 0) + 1
    vendor_id = None
    if len(by_file) == 1:
        vendor_id = next(iter(by_file))
    else:
        hay = _tokens(f"{filename} {text[:4000]}")
        scored = sorted(((len(tk), vid) for vid, name in (await db.execute(select(Vendor.id, Vendor.name).where(Vendor.is_active.is_(True)))).all()
                         if (tk := _tokens(name)) and tk <= hay), key=lambda x: x[0], reverse=True)
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            vendor_id = scored[0][1]
    if not vendor_id:
        return None, []
    rows = (await db.execute(select(ReceiptDocument.extracted).join(Expense, Expense.id == ReceiptDocument.expense_id)
                             .where(Expense.vendor_id == vendor_id, ReceiptDocument.status == "created")
                             .order_by(ReceiptDocument.processed_at.desc().nulls_last()).limit(2))).scalars().all()
    out = []
    for x in rows:
        ex = json.loads(x)
        ex.pop("correction", None)
        out.append(ex)
    return vendor_id, out


async def process_one() -> bool:
    async with AsyncSessionLocal() as db:
        from app.api.v1.endpoints.purchases import RECEIPT_QUEUE_ORDER, create_expense_from_receipt, link_expense_to_bank
        d = (await db.execute(select(ReceiptDocument).where(ReceiptDocument.status.in_(["pending", "reading", "analyzing"]))
                              .order_by(*RECEIPT_QUEUE_ORDER).limit(1))).scalar_one_or_none()
        if not d:
            return False
        try:
            d.status = "reading"
            await db.commit()
            text, method = await asyncio.to_thread(extract_text, Path(d.stored_path))
            d.text = text[:50000]
            if len(text.strip()) < 15:
                raise ReadError("Aucun texte lisible dans ce fichier")
            d.status = "analyzing"
            await db.commit()
            categories = list((await db.execute(select(ExpenseCategory.name).where(ExpenseCategory.is_active.is_(True)))).scalars().all())
            vendors = list((await db.execute(select(Vendor.name).where(Vendor.is_active.is_(True)))).scalars().all())
            hint_vendor_id, examples = await vendor_examples(db, text, d.filename)
            r = settle(normalize(await ai_extract(text, categories, vendors, d.filename, examples)))
            # Fournisseur lu par l'IA inconnu (ex. un nom de produit « SCOPCOMM ») mais fournisseur reconnu
            # dans le nom du fichier ou le texte (« scopserv.com ») : le fournisseur reconnu l'emporte
            vendor_id = None
            if hint_vendor_id:
                from app.core.bank_matching import name_similarity
                ai_name = r["fournisseur"] or ""
                if not any((name_similarity(ai_name, n) + name_similarity(n, ai_name)) / 2 >= 0.6
                           for n in (await db.execute(select(Vendor.name))).scalars().all()):
                    hv = await db.get(Vendor, hint_vendor_id)
                    r["fournisseur"], vendor_id = hv.name, hv.id
            checks = check(r)
            # TASK-044.12 : photo ou PDF image (lu par OCR) dont les montants ne balancent pas -> le modele des images
            # regarde la facture elle-meme ; sa lecture est gardee si elle passe mieux les verifications du programme
            if method == "ocr" and not all(c["ok"] for c in checks) and (await zeko.config())["model_vision"]:
                from app.core.receipt_reader import page_images
                try:
                    imgs = await asyncio.to_thread(page_images, Path(d.stored_path))
                    # une page a la fois (memoire du modele) : la 1re, puis la derniere si les totaux n'y sont pas
                    r2 = settle(normalize(await ai_extract(text, categories, vendors, d.filename, examples, images=imgs[:1])))
                    if len(imgs) > 1 and not all(c["ok"] for c in check(r2)):
                        r3 = settle(normalize(await ai_extract(text, categories, vendors, d.filename, examples, images=imgs[-1:])))
                        # garde (essai FXLange 2026-11-12) : la derniere page peut n'etre que le recu de la carte (« 45,99 $ », sans
                        # taxes) et passer pour « tout vert » -- refusee si une lecture a vu des taxes et pas elle
                        saw_tax = any((x["tps"] or 0) or (x["tvq"] or 0) for x in (r, r2))
                        if not (saw_tax and not ((r3["tps"] or 0) or (r3["tvq"] or 0))) \
                                and sum(not c["ok"] for c in check(r3)) < sum(not c["ok"] for c in check(r2)):
                            r2 = r3
                    if vendor_id:                    # fournisseur reconnu par le nom du fichier ou le texte : il reste
                        r2["fournisseur"] = r["fournisseur"]
                    c2 = check(r2)
                    if sum(not c["ok"] for c in c2) < sum(not c["ok"] for c in checks):
                        r, checks = r2, c2 + [{"ok": True, "label": "Lu sur l'image par le modèle des images (le texte OCR ne suffisait pas)"}]
                except Exception as ex:      # noqa: BLE001 -- la lecture par le texte reste
                    log.warning("Recu %s : lecture par l'image impossible (%s)", d.filename, ex)
            # Meme depense deja enregistree (meme date, meme total) : jamais en double
            if r["date"] and r["total"]:
                same = (await db.execute(select(Expense.id).where(Expense.expense_date == r["date"], Expense.total == r["total"]))).first()
                checks.append({"ok": not same, "label": "Aucune dépense identique déjà enregistrée (même date, même total)"})
            # Nouveau fournisseur qui ressemble a un existant (« Bell Mobilité » / « Bell Cellulaire ») : a confirmer
            if not vendor_id and r["fournisseur"]:
                from app.core.bank_matching import name_similarity, _tokens
                names = list((await db.execute(select(Vendor.name).where(Vendor.is_active.is_(True)))).scalars().all())
                exact = any((name_similarity(r["fournisseur"], n) + name_similarity(n, r["fournisseur"])) / 2 >= 0.6 for n in names)
                alike = [n for n in names if _tokens(n) & _tokens(r["fournisseur"])]
                if not exact and alike:
                    checks.append({"ok": False, "label": f"Fournisseur « {r['fournisseur']} » nouveau, ressemble à : {', '.join(alike[:3])} — à confirmer"})
            d.extracted, d.checks = to_json(r), json.dumps(checks, ensure_ascii=False)
            d.processed_at = datetime.now(timezone.utc)
            if d.mail_message_id:          # TASK-044.9 : facture trouvee dans un courriel par Zeko
                await _from_mail(db, d, r, vendor_id, checks)
                return True
            if all(c["ok"] for c in checks):
                e = await create_expense_from_receipt(db, d, r, vendor_id)
                await db.commit()
                await link_expense_to_bank(db, e)
                log.info("Recu %s : depense creee (%s $)", d.filename, r["total"])
            else:
                d.status = "review"
                await db.commit()
        except (ReadError, Exception) as ex:   # noqa: BLE001 -- un recu en echec ne bloque jamais la file
            await db.rollback()
            d = await db.get(ReceiptDocument, d.id)
            d.status, d.error = "failed", str(ex)[:500]
            d.processed_at = datetime.now(timezone.utc)
            await db.commit()
            log.warning("Recu %s : echec (%s)", d.filename, ex)
        return True


async def _from_mail(db, d, r: dict, vendor_id, checks: list) -> None:
    """Facture lue dans un courriel : deja dans ERPCRM -> document joint, rien de cree ; sinon facture fournisseur (fournisseur
    entre en factures) ou depense, payee par la carte -- seulement si tout est vert ET le fournisseur est deja connu."""
    from app.api.v1.endpoints.purchases import (find_existing, attach_to_existing, vendor_uses_bills, create_bill_from_receipt,
                                                create_expense_from_receipt, link_expense_to_bank)
    from app.core.bank_matching import name_similarity
    from app.models.purchases import Bill
    if not vendor_id and r["fournisseur"]:
        scored = sorted((((name_similarity(r["fournisseur"], n) + name_similarity(n, r["fournisseur"])) / 2, vid)
                         for vid, n in (await db.execute(select(Vendor.id, Vendor.name).where(Vendor.is_active.is_(True)))).all()),
                        key=lambda x: x[0], reverse=True)
        if scored and scored[0][0] >= 0.6 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
            vendor_id = scored[0][1]
    kind, oid, txt = await find_existing(db, r, vendor_id)
    if kind:
        await attach_to_existing(db, d, kind, oid)
        d.checks = json.dumps(checks + [{"ok": True, "label": f"Déjà dans ERPCRM : {txt} — document joint, rien de créé"}], ensure_ascii=False)
        await db.commit()
        log.info("Courriel %s : deja dans ERPCRM (%s)", d.filename, txt)
        return
    if not vendor_id:
        checks.append({"ok": False, "label": f"Fournisseur « {r['fournisseur'] or '?'} » pas encore dans ERPCRM : à confirmer"})
    # Texte du courriel sans PDF : jamais cree tout seul (avis Bell « votre facture est prete » = montant DU, pas la facture)
    if d.filename.lower().endswith(".html"):
        checks.append({"ok": False, "label": "Lu dans le texte du courriel, sans la facture en PDF (ex. « montant dû » d'un avis) : à confirmer"})
    if r["date"] and r["total"]:
        same = (await db.execute(select(Bill).where(Bill.bill_date == r["date"], Bill.total == r["total"]))).scalars().first()
        if same:
            checks.append({"ok": False, "label": f"Une facture fournisseur du même total à la même date existe déjà ({same.bill_number or 'sans numéro'}) : doublon ?"})
    if all(c["ok"] for c in checks):
        if await vendor_uses_bills(db, vendor_id):
            try:
                b = await create_bill_from_receipt(db, d, r, vendor_id)
                d.checks = json.dumps(checks, ensure_ascii=False)
                await db.commit()
                log.info("Courriel %s : facture fournisseur creee (%s $)", d.filename, r["total"])
                return
            except ValueError as ex:
                await db.rollback()
                d = await db.get(type(d), d.id)
                d.extracted, d.processed_at = to_json(r), datetime.now(timezone.utc)
                checks.append({"ok": False, "label": str(ex)})
        else:
            e = await create_expense_from_receipt(db, d, r, vendor_id)
            await db.commit()
            await link_expense_to_bank(db, e)
            log.info("Courriel %s : depense creee (%s $)", d.filename, r["total"])
            return
    d.checks, d.status = json.dumps(checks, ensure_ascii=False), "review"
    await db.commit()


async def run_receipt_poller():
    await asyncio.sleep(60)
    while True:
        try:
            if await zeko.enabled():
                while await process_one():
                    pass
        except Exception:
            log.exception("Iteration de l'analyse des recus echouee")
        await asyncio.sleep(_POLL_INTERVAL)
