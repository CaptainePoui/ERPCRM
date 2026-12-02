"""Avis Interac (TASK-042.5) : toutes les 15 minutes, si active (Administration -> Integrations), dans toutes les boites -- recupere les nouveaux
courriels Interac (lecture seule), les fait lire par l'IA locale un a un, puis les relie aux depots."""
import asyncio
import logging

from sqlalchemy import select

from app.core.config import settings
from app.core import zeko
from app.core.database import AsyncSessionLocal
from app.core import interac_mail as im
from app.models.bank_account import InteracNotice

log = logging.getLogger("interac_poller")
_POLL_INTERVAL = 15 * 60


async def run_interac_once() -> dict:
    async with AsyncSessionLocal() as db:
        cfg = await im.load_config(db)
        if not (cfg["enabled"] and cfg["boxes"]):
            return {"skipped": True}
        known = set((await db.execute(select(InteracNotice.message_id))).scalars().all())
    new, total = [], 0
    for box in cfg["boxes"]:            # toutes les boites actives (TASK-047.1) ; un meme avis n'est garde qu'une fois
        try:
            got, n = await asyncio.to_thread(im.fetch_sync, {**box, "since": cfg["since"]}, known)
        except Exception:
            log.exception("Avis Interac : lecture de %s echouee", box["email"])
            continue
        new += got
        total += n
        known |= {m["message_id"] for m in got}
    async with AsyncSessionLocal() as db:
        for m in new:
            db.add(InteracNotice(**m))
        await db.commit()
    parsed = 0
    if await zeko.enabled():
        while True:
            async with AsyncSessionLocal() as db:
                nt = (await db.execute(select(InteracNotice).where(InteracNotice.status == "pending")
                                       .order_by(InteracNotice.received_at.desc().nulls_last()).limit(1))).scalar_one_or_none()
                if not nt:
                    break
                try:
                    im.parse_result(await im.ai_parse(nt.subject or "", nt.body or ""), nt, f"{nt.subject}\n{nt.body}")
                except Exception as e:      # noqa: BLE001 -- un avis illisible ne bloque pas les autres
                    nt.status, nt.error = "failed", str(e)[:500]
                await db.commit()
                parsed += 1
    async with AsyncSessionLocal() as db:
        matched = await im.match_notices(db)
        prepared = await im.prepare_pending(db)     # TASK-042.26 : paiement en attente avant meme le depot
        await db.commit()
    if new or matched or prepared:
        log.info("Avis Interac : %d nouveaux, %d lus, %d relies a un depot, %d paiements en attente", len(new), parsed, matched, prepared)
    return {"new": len(new), "parsed": parsed, "matched": matched, "prepared": prepared, "interac_in_mailbox": total}


async def run_interac_poller():
    await asyncio.sleep(120)
    while True:
        try:
            await run_interac_once()
        except Exception:
            log.exception("Lecture des avis Interac echouee")
        try:        # recus de paiement par carte (TASK-042.11) : deja dans Courriels, lus au meme rythme
            from app.core import card_receipts
            await card_receipts.run_once()
        except Exception:
            log.exception("Lecture des recus de carte echouee")
        try:        # factures envoyees par Zoho, reconnues par la copie du courriel (TASK-005.32)
            from app.core import zoho_sent
            await zoho_sent.run_once()
        except Exception:
            log.exception("Lecture des copies de factures envoyees par Zoho echouee")
        await asyncio.sleep(_POLL_INTERVAL)
