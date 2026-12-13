"""Lecture par Zéko des reçus photographiés dans l'app mobile (TASK-064, D8).

Réutilise les briques de la lecture des Achats (core/receipt_reader.py : texte OCR, IA de Zéko, contrôles du programme,
lecture par l'image si l'OCR ne balance pas) SANS passer par la file `receipt_documents` : celle-ci créerait seule une
dépense dans les livres de Simple IP et afficherait le reçu de l'employé dans l'écran Achats. Ici, la lecture ne fait
que PRÉ-REMPLIR la dépense de l'employé, qui vérifie et corrige avant d'enregistrer.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.database import AsyncSessionLocal

log = logging.getLogger(__name__)

STORAGE = Path(__file__).resolve().parents[2] / "storage" / "mobile_receipts"
FIELDS = ("fournisseur", "date", "sous_total", "tps", "tvq", "total")


async def read_file(path: Path) -> dict:
    """{champs: {fournisseur, date, sous_total, tps, tvq, total}, non_lus: [...], verifications: [...], methode}."""
    from app.core import zeko
    from app.core.receipt_reader import ReadError, ai_extract, check, extract_text, normalize, page_images, settle
    text, method = await asyncio.to_thread(extract_text, path)
    if len(text.strip()) < 15 and not (await zeko.config())["model_vision"]:
        raise ReadError("Aucun texte lisible sur la photo")
    r = None
    if len(text.strip()) >= 15:
        r = settle(normalize(await ai_extract(text, [], [], path.name)))
    checks = check(r) if r else [{"ok": False, "label": "Texte illisible"}]
    if method == "ocr" and not all(c["ok"] for c in checks) and (await zeko.config())["model_vision"]:
        try:
            imgs = await asyncio.to_thread(page_images, path)
            r2 = settle(normalize(await ai_extract(text, [], [], path.name, images=imgs[:1])))
            c2 = check(r2)
            if r is None or sum(not c["ok"] for c in c2) < sum(not c["ok"] for c in checks):
                r, checks = r2, c2
        except Exception as ex:   # noqa: BLE001 -- la lecture par le texte reste
            log.warning("Reçu mobile %s : lecture par l'image impossible (%s)", path.name, ex)
    if r is None:
        raise ReadError("Zéko n'a pas pu lire le reçu")
    champs = {
        "fournisseur": r["fournisseur"],
        "date": r["date"].isoformat() if r["date"] else None,
        "sous_total": float(r["sous_total"]) if r["sous_total"] is not None else None,
        "tps": float(r["tps"]) if r["tps"] is not None else None,
        "tvq": float(r["tvq"]) if r["tvq"] is not None else None,
        "total": float(r["total"]) if r["total"] is not None else None,
    }
    # Taxes à 0 lues sur un reçu qui en a sûrement : on les laisse à vérifier (normalize met 0 quand rien n'est lu)
    non_lus = [k for k, v in champs.items() if v in (None, "")]
    # TPS/TVQ à 0 alors que sous-total + taxes ne donne pas le total : les taxes n'ont pas été lues (à vérifier)
    st, tot = champs["sous_total"], champs["total"]
    if st is not None and tot is not None and abs(st + (champs["tps"] or 0) + (champs["tvq"] or 0) - tot) > 0.02:
        non_lus += [k for k in ("tps", "tvq") if not champs[k] and k not in non_lus]
    return {"champs": champs, "non_lus": non_lus, "verifications": checks, "methode": method}


async def process_one() -> bool:
    from app.models.mobile import EmployeeExpense
    async with AsyncSessionLocal() as db:
        e = (await db.execute(select(EmployeeExpense).where(EmployeeExpense.kind == "recu", EmployeeExpense.read_status == "a_lire")
                              .order_by(EmployeeExpense.created_at).limit(1))).scalar_one_or_none()
        if not e:
            return False
        e.read_status = "lecture"
        await db.commit()
        eid = e.id
        path = Path(e.receipt_path or "")
    try:
        res = await read_file(path)
        status, err = "lu", None
    except Exception as ex:   # noqa: BLE001 -- un reçu en échec ne bloque jamais la file ; l'employé entre à la main
        res, status, err = None, "echec", str(ex)[:500]
        log.warning("Reçu mobile %s : lecture en échec (%s)", eid, ex)
    async with AsyncSessionLocal() as db:
        e = await db.get(EmployeeExpense, eid)
        if not e:
            return True
        e.read_status, e.read_error = status, err
        if res:
            e.read_result = res
            if not e.confirmed:          # pas encore vérifié par l'employé : on pré-remplit les champs vides
                from decimal import Decimal
                from datetime import date
                c = res["champs"]
                e.vendor = e.vendor or c["fournisseur"]
                for attr, key in (("subtotal", "sous_total"), ("tps", "tps"), ("tvq", "tvq")):
                    if getattr(e, attr) is None and c[key] is not None:
                        setattr(e, attr, Decimal(str(c[key])))
                if (not e.amount or e.amount == 0) and c["total"] is not None:
                    e.amount = Decimal(str(c["total"]))
                if c["date"]:
                    e.expense_date = date.fromisoformat(c["date"])
        e.updated_at = datetime.now(timezone.utc)
        await db.commit()
    return True


async def run_mobile_receipt_poller():
    """Tâche de fond (leader) : lit les reçus mobiles en attente, un à la fois."""
    while True:
        try:
            while await process_one():
                pass
        except Exception:   # noqa: BLE001
            log.exception("Lecture des reçus mobiles")
        await asyncio.sleep(5)
