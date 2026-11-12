"""Zeko cherche les factures de fournisseurs dans les courriels recus (TASK-044.9).

Philippe (2026-11-11) : « quand on reçoit une facture par courriel, être capable de créer la dépense et de mettre le PDF
dedans… je veux que ce soit automatique… il peut prendre jusqu'au lendemain » ; « pas de doublon, la plupart des factures
que j'ai rentrées dans Zoho viennent de mes courriels » ; « qu'il note les courriels qu'il a déjà scannés, comme ça il
pourrait regarder les nouveaux courriels pour voir si une nouvelle facture est rentrée ».

Un courriel a la fois, en tache de fond (cede toujours la place a une conversation, voir core/zeko.py), chaque courriel
une seule fois (vendor_mail_scans) ; les nouveaux courriels sont examines a leur arrivee :
1. programme (sans IA) : courriels de nos propres boites, des modules qui ont deja leur lecteur (recus de carte, Interac),
   nos propres factures (INV-…, EST-…) et courriels sans PDF ni mot « facture / reçu / invoice… » -> ignores ;
   meme fichier deja dans ERPCRM -> deja_depose ;
2. Zeko : est-ce une facture ou un recu qu'un FOURNISSEUR envoie a Simple IP (Simple IP est le client) ? Quelles pieces ?
3. oui -> chaque piece (ou le texte du courriel s'il n'a pas de PDF) va dans la file des recus avec le lien au courriel ;
   la file la lit, verifie les montants au cent, et (services/receipt_poller._from_mail) : deja dans ERPCRM -> document
   joint, rien de cree ; sinon facture fournisseur ou depense payee par la carte ; le moindre doute -> « À vérifier ».
"""
import asyncio
import hashlib
import json
import logging
import re

from sqlalchemy import select, func

log = logging.getLogger("vendor_mail")

SKIP_SENDERS = ("noreply@mail.authorize.net", "noreply@authorize.net", "notify@payments.interac.ca", "catch@payments.interac.ca",
                "message-service@sender.zohobooks.com", "no-reply@zohobooks.com")
OWN_DOCS = re.compile(r"(?i)^(INV|EST|CN|PAY)-\d")
# Courriel transfere (« TR: », « Fwd: »…) : Philippe transfere ses factures personnelles (eBay, Amazon) depuis
# philippe@simpleip.tel ou son adresse personnelle (Philippe, 2026-11-12) -- un transfert de nos boites n'est pas ignore
FORWARD = re.compile(r"(?i)^\s*(re\s*:\s*)?(tr|fw|fwd|transf[ée]r[ée]?)\s*:")
WORDS = re.compile(r"(?i)(facture|invoice|re[çc]u|receipt|commande|order|billing|achat|purchase)")

PROMPT = (
    "Voici un courriel reçu par Simple IP inc. (entreprise de téléphonie IP au Québec) et le début du texte de ses pièces "
    "jointes. Est-ce une FACTURE ou un REÇU d'achat qu'un FOURNISSEUR envoie à Simple IP — Simple IP est le client qui doit "
    "payer ou a payé (« Facturé à Simple IP ») ? Philippe Normandeau est le propriétaire de Simple IP : une facture ou une "
    "commande à son nom (eBay, Amazon…) compte comme une facture à Simple IP, surtout dans un courriel qu'il a transféré. "
    "Ce n'est PAS une facture de fournisseur si : c'est une facture émise PAR "
    "Simple IP à un de ses clients, une facture adressée à une AUTRE entreprise (même transférée à Simple IP), une soumission "
    "ou un devis, un contrat, un avis de paiement d'un client, une publicité, un fax, un document d'une municipalité ou d'un "
    "gouvernement qui n'est pas une facture, ou un simple avis « votre facture est prête » sans les montants. "
    "Réponds UNIQUEMENT en JSON : {\"facture_fournisseur\": bool, \"pieces\": [noms exacts des pièces jointes qui sont la "
    "facture ; vide si la facture est dans le texte du courriel], \"fournisseur\": str|null, \"raison\": str}"
)


async def _own_domains(db) -> set[str]:
    from app.core.zeko_mail import _own_domains as od
    return await od(db)


def _pdfs(m) -> list[dict]:
    return [a for a in (m.attachments or []) if (a.get("filename") or "").lower().endswith(".pdf")
            and not OWN_DOCS.match(a.get("filename") or "")]


async def _known_sha(db, sha: str) -> bool:
    from app.models.purchases import ReceiptDocument, BillDocument
    return bool((await db.execute(select(ReceiptDocument.id).where(ReceiptDocument.sha256 == sha, ReceiptDocument.status != "failed"))).first()
                or (await db.execute(select(BillDocument.id).where(BillDocument.sha256 == sha))).first())


def _body(m) -> str:
    return (m.body_text or re.sub(r"<[^>]+>", " ", m.body_html or "")).strip()


async def examine(db, m) -> tuple[str, str]:
    """(resultat, note) ; met les documents dans la file des recus si c'est une facture de fournisseur."""
    from app.core import zeko, mail_store
    from app.core.zeko_tools import _attachment_text
    from app.models.purchases import ReceiptDocument
    from app.api.v1.endpoints.purchases import _store_receipt
    sender = (m.from_email or "").lower()
    dom = sender.rsplit("@", 1)[-1]
    if not sender or sender in SKIP_SENDERS or (dom in await _own_domains(db) and not FORWARD.match(m.subject or "")):
        return "ignore", "expéditeur : nos boîtes ou un module qui a déjà son lecteur"
    pdfs = _pdfs(m)
    if not pdfs and not WORDS.search(f"{m.subject or ''}"):
        return "ignore", "ni PDF ni mot « facture / reçu / commande » dans le sujet"
    # Pieces jointes : octets et texte (le meme fichier deja dans ERPCRM n'est pas relu)
    files, known = [], 0
    for a in pdfs[:5]:
        name, ctype, data = mail_store.attachment(m.stored_path, a.get("i"))
        if not data:
            continue
        sha = hashlib.sha256(data).hexdigest()
        if await _known_sha(db, sha):
            known += 1
            continue
        files.append((name, data, await asyncio.to_thread(_attachment_text, name, ctype or "application/pdf", data)))
    if pdfs and not files and known:
        return "deja_depose", f"{known} pièce(s) déjà dans ERPCRM (même fichier)"
    body = _body(m)
    if not files and len(body) < 40:
        return "ignore", "rien à lire"
    parts = [f"De : {m.from_name or ''} <{m.from_email or ''}>", f"Sujet : {m.subject or ''}", f"Date : {m.sent_at}",
             "Texte du courriel :", body[:4000]]
    for name, _, txt in files:
        parts.append(f"--- Pièce jointe « {name} » ---\n{txt[:3500]}")
    content = await zeko.complete([{"role": "user", "content": PROMPT + "\n\n" + "\n".join(parts)}], purpose="facture_courriel")
    mm = re.search(r"\{.*\}", content, re.S)
    x = json.loads(mm.group(0)) if mm else {}
    raison = (x.get("raison") or "")[:500]
    if not x.get("facture_fournisseur"):
        return "pas_une_facture", raison
    wanted = {(p or "").strip().lower() for p in x.get("pieces") or []}
    chosen = [f for f in files if f[0].lower() in wanted] or (files if len(files) == 1 else [])
    label = f"courriel de {m.from_email} du {m.sent_at.date() if m.sent_at else '?'}"[:255]
    docs = []
    for name, data, _ in chosen:
        docs.append(_store_receipt(data, name, label, None))
    if not chosen and not files:            # facture dans le texte du courriel (recu Bambora, commande…)
        html = m.body_html or f"<pre>{body}</pre>"
        subj = re.sub(r"[^\w\- ]+", "", m.subject or "courriel")[:80].strip() or "courriel"
        docs.append(_store_receipt(html.encode("utf-8"), f"{subj}.html", label, None))
    if not docs:
        return "pas_une_facture", f"facture annoncée, mais pièce non reconnue ({', '.join(f[0] for f in files)}) — {raison}"[:500]
    for d in docs:
        d.mail_message_id = m.id
        d.mime = "text/html" if d.filename.endswith(".html") else "application/pdf"
        db.add(d)
    return "candidat", f"{len(docs)} document(s) dans la file des reçus — {x.get('fournisseur') or ''} : {raison}"[:500]


async def run_once(limit: int = 1, mail_id=None) -> int:
    """Examine les prochains courriels recus pas encore examines, les plus recents d'abord (ou un courriel precis)."""
    from app.core import zeko
    from app.core.database import AsyncSessionLocal
    from app.models.mailbox import MailMessage
    from app.models.purchases import VendorMailScan
    if not await zeko.enabled():
        return 0
    n = 0
    async with AsyncSessionLocal() as db:
        q = select(MailMessage).where(MailMessage.direction == "in", MailMessage.junk_at.is_(None),
                                      MailMessage.id.not_in(select(VendorMailScan.mail_message_id)))
        if mail_id:
            q = q.where(MailMessage.id == mail_id)
        msgs = (await db.execute(q.order_by(MailMessage.sent_at.desc().nulls_last()).limit(limit))).scalars().all()
        for m in msgs:
            try:
                result, note = await examine(db, m)
                db.add(VendorMailScan(mail_message_id=m.id, result=result, note=note))
                await db.commit()
                if result != "ignore":
                    log.info("Factures dans les courriels : %s (%s) -> %s", m.subject, m.from_email, result)
            except Exception as e:
                await db.rollback()
                db.add(VendorMailScan(mail_message_id=m.id, result="erreur", note=str(e)[:2000]))
                await db.commit()
                log.exception("Factures dans les courriels : echec sur %s", m.id)
            n += 1
    return n


async def run_vendor_mail_poller():
    await asyncio.sleep(240)
    while True:
        try:
            done = await run_once()
        except Exception:
            log.exception("Factures dans les courriels")
            done = 0
        await asyncio.sleep(1 if done else 300)
