"""Copie des boites de courriel dans ERPCRM, chaque minute (TASK-047.2, 2026-10-09).

Boites copiees : actives, avec mot de passe, type « shared » ou « personal », et sans la fonction « tickets »
(support@ : ses courriels deviennent des tickets, imap_poller). Les deux services (http et https) font tourner ce
poller : un verrou PostgreSQL fait qu'un seul copie a la fois -- jamais de courriel en double.
"""
import asyncio
import logging
from datetime import timedelta

from sqlalchemy import func, or_, select, text, update

from app.core import mail_junk, mail_match, mail_rules, mail_store, ticket_mail_link, zeko, zeko_mail
from app.core.database import AsyncSessionLocal, engine

log = logging.getLogger("mail_sync")

_INTERVAL = 60
_RETRY_AFTER_ERROR = timedelta(minutes=10)   # TASK-047.25 : boite en erreur (mot de passe refuse, serveur muet) -> 1 essai aux 10 min
                                             # (chaque minute = blocage de l'adresse du bureau par l'hebergeur) ; nouveau
                                             # mot de passe ou test reussi = essai tout de suite (sync_error remis a vide)
_LOCK = 47_0247                          # verrou PostgreSQL de la copie des courriels
_SIG_LOCK = 47_0248                      # verrou de la lecture des signatures (separee : l'IA peut prendre des minutes)
_ZEKO_LOCK = 47_0249                     # verrou de Zeko sur les courriels (classement, RDV) -- TASK-047.5 / TASK-026.6
_RDV_MAX_DAYS = 7                        # TASK-047.8 : un vieux courriel copie (date de debut reculee) ne change plus un RDV


def _box(mb) -> dict:
    from app.core import mailboxes as mbx
    return {"host": mb.host, "port": mb.imap_port, "user": mb.username, "password": mbx.password_of(mb)}


async def syncable(db) -> list:
    from app.models.mailbox import Mailbox
    rows = (await db.execute(select(Mailbox).where(Mailbox.is_active.is_(True), Mailbox.password_enc.is_not(None),
                                                    Mailbox.kind.in_(("shared", "personal"))))).scalars().all()
    return [b for b in rows if "tickets" not in (b.functions or [])]


async def _sync_box(mb_id) -> int:
    from app.models.mailbox import Mailbox, MailMessage
    async with AsyncSessionLocal() as db:            # TASK-047.7 : « A jeter » -- la vraie boite suit (avant la copie)
        mb = await db.get(Mailbox, mb_id)
        if mb.uidvalidity:
            try:
                await mail_junk.run_for_box(db, mb, _box(mb))
                await db.commit()
            except Exception as exc:
                await db.rollback()
                log.warning("« %s » de %s : %s", mail_junk.FOLDER, mb.email, exc)
    async with AsyncSessionLocal() as db:
        mb = await db.get(Mailbox, mb_id)
        push = dict((await db.execute(select(MailMessage.uid, MailMessage.is_read).where(
            MailMessage.mailbox_id == mb.id, MailMessage.uidvalidity == mb.uidvalidity, MailMessage.flag_pending.is_(True)))).all()) \
            if mb.uidvalidity else {}
        known = list((await db.execute(select(MailMessage.uid).where(
            MailMessage.mailbox_id == mb.id, MailMessage.uidvalidity == mb.uidvalidity))).scalars().all()) if mb.uidvalidity else []
        box, uv, last, since, email_addr = _box(mb), mb.uidvalidity, mb.last_uid, mb.sync_since, mb.email
        own = {b.email.rsplit("@", 1)[1].lower() for b in (await db.execute(select(Mailbox))).scalars().all() if "@" in b.email}
    try:
        res = await asyncio.to_thread(mail_store.sync_sync, box, uv, last, since, push, known)
    except Exception as exc:
        async with AsyncSessionLocal() as db:
            await db.execute(update(Mailbox).where(Mailbox.id == mb_id).values(sync_error=str(exc)[:500], last_sync_at=mail_store.now()))
            await db.commit()
        log.warning("Copie de %s impossible : %s", email_addr, exc)
        return -1
    async with AsyncSessionLocal() as db:
        mb = await db.get(Mailbox, mb_id)
        if res["uidvalidity"] != mb.uidvalidity:
            mb.uidvalidity, mb.last_uid = res["uidvalidity"], 0
        if push:
            await db.execute(update(MailMessage).where(MailMessage.mailbox_id == mb.id, MailMessage.uid.in_(list(push)),
                                                       MailMessage.uidvalidity == mb.uidvalidity).values(flag_pending=False))
        for uid, seen in res["seen"].items():        # lu ailleurs -> lu ici (sauf un changement fait ici pas encore ecrit)
            if uid not in push:
                await db.execute(update(MailMessage).where(
                    MailMessage.mailbox_id == mb.id, MailMessage.uidvalidity == mb.uidvalidity, MailMessage.uid == uid,
                    MailMessage.is_read.is_not(seen), MailMessage.flag_pending.is_(False)).values(is_read=seen))
        n = 0
        blocked = await mail_junk.patterns(db)
        rules = await mail_rules.active(db) if res["new"] else []     # TASK-006.22 : règles des courriels
        zeko_on = bool(res["new"]) and await zeko.enabled()
        for uid, raw, seen in res["new"]:
            exists = (await db.execute(select(MailMessage.id).where(MailMessage.mailbox_id == mb.id,
                                                                    MailMessage.uidvalidity == mb.uidvalidity, MailMessage.uid == uid))).first()
            if not exists:
                path = mail_store.save_raw(mb.id, mb.uidvalidity, uid, raw)
                msg = MailMessage(mailbox_id=mb.id, uidvalidity=mb.uidvalidity, uid=uid, stored_path=path, is_read=seen,
                                  **mail_store.parse(raw))
                db.add(msg)
                await db.flush()
                if mail_junk.match(msg.from_email, blocked):     # TASK-047.7 : liste noire -> « A jeter », rien d'autre
                    mail_junk.put_in_junk(msg)
                    n += 1
                    continue
                try:
                    async with db.begin_nested():
                        if not mail_rules.run(rules, msg, mb.email):      # une règle classe : le classement par adresse ne passe pas
                            await mail_match.classify(db, msg, own, mb.email)
                except Exception as exc:
                    log.warning("Classement du courriel %s impossible : %s", uid, exc)
                if msg.junk_at:                                  # une règle l'a mis dans « À jeter » : rien d'autre
                    n += 1
                    continue
                # TASK-006.82 : réponse au billet d'un autre système lié à un ticket (« [## 12420 ##] ») -> dans le ticket
                try:
                    async with db.begin_nested():
                        t = await ticket_mail_link.linked_ticket(db, msg) \
                            if mail_match.domain_of(msg.from_email) not in own else None    # jamais nos propres courriels
                        if t:
                            await ticket_mail_link.enter(db, msg, t, auto=True)
                except Exception as exc:
                    log.warning("Courriel %s pas entré dans son ticket : %s", uid, exc)
                # TASK-006.22 (Philippe : « pourquoi il ne passe pas par Zéko ? ») : ni règle ni adresse connue -> Zéko le lit
                # (comme TASK-047.5, qui n'avait tourné qu'une fois sur les anciens) ; jamais nos propres adresses
                if not (msg.company_id or msg.contact_id) and zeko_on and _recent(msg) \
                        and mail_match.domain_of(msg.from_email) not in own and msg.zeko_classify is None:
                    msg.zeko_classify = "pending"
                # TASK-026.6 : courriel d'un client -> Zeko regarde s'il change un de ses RDV (proposition a confirmer)
                if (msg.company_id or msg.contact_id) and mail_match.domain_of(msg.from_email) not in own and _recent(msg) \
                        and await zeko.enabled():
                    msg.zeko_rdv = "pending"
                n += 1
        mb.last_uid = max(mb.last_uid, res["last_uid"])
        mb.last_sync_at, mb.sync_error = mail_store.now(), None
        await db.commit()
    if n:
        log.info("%s : %d courriel(s) copie(s)", email_addr, n)
    return n + (1000 if res["more"] else 0)


async def _sync_folders(mb_id) -> int:
    """TASK-047.8 : les autres dossiers de la boite (Envoyes, Archive, dossiers crees a la main), en lecture seule.
    Un courriel deja copie dans cette boite (meme Message-ID : envoye d'ici, ou deplace de la boite de reception) n'est
    jamais copie deux fois ; celui d'un expediteur en liste noire n'est pas copie ; Zeko ne lit pas ces anciens RDV."""
    from app.models.mailbox import Mailbox, MailFolder, MailMessage
    async with AsyncSessionLocal() as db:
        mb = await db.get(Mailbox, mb_id)
        folders = {f.name: f for f in (await db.execute(select(MailFolder).where(MailFolder.mailbox_id == mb.id))).scalars().all()}
        states = {n: (f.uidvalidity, f.last_uid) for n, f in folders.items()}
        box, since, email_addr = _box(mb), mb.sync_since, mb.email
        skip = {mail_junk.FOLDER.lower()}
    try:
        res = await asyncio.to_thread(mail_store.folders_sync, box, states, since, skip)
    except Exception as exc:
        log.warning("Dossiers de %s impossibles a lire : %s", email_addr, exc)
        return 0
    n = 0
    async with AsyncSessionLocal() as db:
        mb = await db.get(Mailbox, mb_id)
        boxes = (await db.execute(select(Mailbox))).scalars().all()
        own = {b.email.rsplit("@", 1)[1].lower() for b in boxes if "@" in b.email}
        own_addrs = {b.email.lower() for b in boxes}
        blocked = await mail_junk.patterns(db)
        for name, r in res["folders"].items():
            f = (await db.execute(select(MailFolder).where(MailFolder.mailbox_id == mb.id, MailFolder.name == name))).scalar_one_or_none()
            if not f:
                f = MailFolder(mailbox_id=mb.id, name=name)
                db.add(f)
                await db.flush()
            f.sent, f.last_sync_at, f.sync_error = r["sent"], mail_store.now(), r["error"]
            if r["error"]:
                log.warning("Dossier %s de %s : %s", name, email_addr, r["error"])
                continue
            f.uidvalidity, f.last_uid = r["uidvalidity"], r["last_uid"]
            for uid, raw, seen in r["new"]:
                data = mail_store.parse(raw)
                if data["message_id"] and (await db.execute(select(MailMessage.id).where(
                        MailMessage.mailbox_id == mb.id, MailMessage.message_id == data["message_id"]).limit(1))).first():
                    continue                     # deja copie : envoye d'ici, ou deplace de la boite de reception
                # TASK-047.15 : sans Message-ID (rapports du serveur téléphonique), la même copie = même expéditeur, objet
                # et date d'envoi (ex. copié de la boîte de réception, puis déplacé par une règle Outlook dans un dossier)
                if not data["message_id"] and data.get("sent_at") and (await db.execute(select(MailMessage.id).where(
                        MailMessage.mailbox_id == mb.id, MailMessage.message_id.is_(None), MailMessage.sent_at == data["sent_at"],
                        func.lower(MailMessage.from_email).is_not_distinct_from((data["from_email"] or "").lower() or None),
                        MailMessage.subject.is_not_distinct_from(data["subject"])).limit(1))).first():
                    continue
                if (await db.execute(select(MailMessage.id).where(MailMessage.folder_id == f.id, MailMessage.folder_uid == uid).limit(1))).first():
                    continue
                # de nos adresses, mais adressé à cette boîte (ex. rapports de nepasrepondre@ vers service@) = reçu (TASK-047.15)
                to_me = email_addr.lower() in f"{data.get('to_addrs') or ''},{data.get('cc_addrs') or ''}".lower()
                out = f.sent or ((data["from_email"] or "") in own_addrs and not to_me)
                if not out and mail_junk.match(data["from_email"], blocked):
                    continue                     # liste noire : jamais copie
                msg = MailMessage(mailbox_id=mb.id, folder_id=f.id, folder_uid=uid, direction="out" if out else "in",
                                  stored_path=mail_store.save_raw(mb.id, r["uidvalidity"], uid, raw, folder_id=f.id),
                                  is_read=True if out else seen, **data)
                db.add(msg)
                await db.flush()
                try:
                    async with db.begin_nested():
                        if out:
                            await _classify_sent(db, msg)
                        else:
                            await mail_match.classify(db, msg, own, mb.email)
                except Exception as exc:
                    log.warning("Classement du courriel %s (%s) impossible : %s", uid, name, exc)
                n += 1
        await db.commit()
    if n:
        log.info("%s : %d courriel(s) copie(s) des autres dossiers", email_addr, n)
    return n + (1000 if res["more"] else 0)


async def _classify_sent(db, msg) -> None:
    """Courriel envoye d'ailleurs (Outlook, cellulaire) : comme un envoi d'ici -- fiche du courriel auquel il repond,
    sinon un destinataire connu. Aucun contact cree."""
    from app.models.mailbox import MailMessage
    if msg.in_reply_to:
        src = (await db.execute(select(MailMessage).where(MailMessage.mailbox_id == msg.mailbox_id,
                                                          MailMessage.message_id == msg.in_reply_to,
                                                          or_(MailMessage.company_id.is_not(None), MailMessage.contact_id.is_not(None)))
                                .limit(1))).scalar_one_or_none()
        if src:
            msg.company_id, msg.contact_id, msg.classified_by = src.company_id, src.contact_id, "auto"
            return
    import email.utils
    for _, a in email.utils.getaddresses([msg.to_addrs or "", msg.cc_addrs or ""]):
        if not a:
            continue
        c_id, p_id = await mail_match.by_address(db, a.lower())
        if c_id or p_id:
            msg.company_id, msg.contact_id, msg.classified_by = c_id, p_id, "auto"
            if p_id and not c_id:                # TASK-047.4 : plusieurs compagnies -> fil, puis contenu
                msg.company_id = await mail_match.company_for_contact(db, msg, p_id)
            return


def _recent(msg) -> bool:
    return msg.sent_at is not None and msg.sent_at >= mail_store.now() - timedelta(days=_RDV_MAX_DAYS)


async def _signatures() -> None:
    """Signatures des contacts crees automatiquement, lues une a la fois par l'IA locale."""
    from app.models.mailbox import MailMessage
    async with AsyncSessionLocal() as db:
        msg = (await db.execute(select(MailMessage).where(MailMessage.signature_status == "pending")
                                .order_by(MailMessage.created_at).limit(1))).scalar_one_or_none()
        if not msg:
            return
        try:
            await mail_match.read_signature(db, msg)
        except Exception as exc:
            msg.signature_status = "failed"
            log.warning("Signature du courriel %s illisible : %s", msg.id, exc)
        await db.commit()


async def sync_all() -> None:
    async with engine.connect() as lock:
        if not await lock.scalar(text("select pg_try_advisory_lock(:k)"), {"k": _LOCK}):
            return                               # l'autre service copie deja
        try:
            async with AsyncSessionLocal() as db:
                now = mail_store.now()
                ids = [b.id for b in await syncable(db)
                       if not (b.sync_error and b.last_sync_at and now - b.last_sync_at < _RETRY_AFTER_ERROR)]
            for mb_id in ids:
                failed = False
                for _ in range(20):              # premiere copie : par paquets de 200 jusqu'a avoir rattrape
                    r = await _sync_box(mb_id)
                    failed = r < 0
                    if r < 1000:
                        break
                if failed:                       # connexion refusee : pas une 2e tentative pour les dossiers
                    continue
                for _ in range(20):              # TASK-047.8 : puis les autres dossiers, meme rythme
                    if await _sync_folders(mb_id) < 1000:
                        break
        finally:
            await lock.execute(text("select pg_advisory_unlock(:k)"), {"k": _LOCK})
            await lock.commit()


async def run_signatures() -> None:
    """Contacts crees automatiquement : leur signature est lue par l'IA locale, un courriel a la fois."""
    await asyncio.sleep(30)
    while True:
        try:
            async with engine.connect() as lock:
                if await lock.scalar(text("select pg_try_advisory_lock(:k)"), {"k": _SIG_LOCK}):
                    try:
                        await _signatures()
                    finally:
                        await lock.execute(text("select pg_advisory_unlock(:k)"), {"k": _SIG_LOCK})
                        await lock.commit()
        except Exception as exc:
            log.error("Lecture des signatures : %s", exc)
        await asyncio.sleep(20)


async def _zeko_one() -> bool:
    """Un courriel a la fois : d'abord les RDV (urgents), puis le classement des anciens « A classer »."""
    from app.models.mailbox import MailMessage
    async with AsyncSessionLocal() as db:
        msg = (await db.execute(select(MailMessage).where(MailMessage.zeko_rdv == "pending")
                                .order_by(MailMessage.sent_at.desc()).limit(1))).scalar_one_or_none()
        kind = "rdv"
        if msg and not _recent(msg):         # TASK-047.8 : vieux courriel (copie d'une date reculee) -- Zeko ne le lit pas
            msg.zeko_rdv = "none"
            await db.commit()
            return True
        if not msg:
            msg = (await db.execute(select(MailMessage).where(MailMessage.zeko_classify == "pending")
                                    .order_by(MailMessage.sent_at.desc()).limit(1))).scalar_one_or_none()
            kind = "classify"
        if not msg:
            return False
        try:
            if kind == "rdv":
                await zeko_mail.rdv_with_zeko(db, msg)
            else:
                await zeko_mail.classify_with_zeko(db, msg)
        except zeko.ZekoUnavailable as exc:
            log.info("Zeko occupe ou desactive : %s", exc)
            return False
        except Exception as exc:
            log.warning("Zeko sur le courriel %s (%s) : %s", msg.id, kind, exc)
            if kind == "rdv":
                msg.zeko_rdv = "failed"
            else:
                msg.zeko_classify = "failed"
        await db.commit()
        return True


async def run_zeko_mail() -> None:
    await asyncio.sleep(40)
    while True:
        worked = False
        try:
            async with engine.connect() as lock:
                if await lock.scalar(text("select pg_try_advisory_lock(:k)"), {"k": _ZEKO_LOCK}):
                    try:
                        worked = await _zeko_one()
                    finally:
                        await lock.execute(text("select pg_advisory_unlock(:k)"), {"k": _ZEKO_LOCK})
                        await lock.commit()
        except Exception as exc:
            log.error("Zeko sur les courriels : %s", exc)
        await asyncio.sleep(2 if worked else 20)


async def run_mail_sync() -> None:
    log.info("Copie des boites de courriel demarree (intervalle %ds)", _INTERVAL)
    await asyncio.sleep(20)
    asyncio.create_task(run_signatures())
    asyncio.create_task(run_zeko_mail())
    while True:
        try:
            await sync_all()
        except Exception as exc:
            log.error("Copie des courriels : %s", exc)
        try:                                     # TASK-006.24 : réponses automatiques en attente
            from app.core import mail_autoreply
            async with AsyncSessionLocal() as db:
                await mail_autoreply.process(db)
        except Exception as exc:
            log.error("Réponses automatiques : %s", exc)
        await asyncio.sleep(_INTERVAL)
