"""TASK-012.5 : une seule fenêtre par appel, derniers appels, recherche tolérante, ajouter un numéro, créer un contact.
Sur la vraie base, dans UNE transaction annulée à la fin (rien n'est gardé)."""
import asyncio
import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.caller_card import _word_score
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.user import User, UserRole
from app.models.voip import VoipRinging

NUM = "5145550199"          # numéro d'essai, absent de la base


def test_fautes_tolerees():
    assert _word_score("joanne", "johanne") == 2       # le h manquant
    assert _word_score("johane", "johanne") == 2
    assert _word_score("jhoanne", "johanne") == 2      # deux lettres inversées
    assert _word_score("joh", "johanne") == 3          # début du nom
    assert _word_score("joanne", "anne") == 0          # trop loin
    assert _word_score("philipe", "hilie") == 0


async def _scenario():
    from app.main import app
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

        async def _db():
            yield session
        app.dependency_overrides[get_db] = _db
        try:
            u = User(email=f"call-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Appel Test",
                     hashed_password=hash_password("x"), role=UserRole.tech, is_active=True, voip_extension="9999")
            session.add(u)
            await session.flush()
            H = {"Authorization": "Bearer " + create_access_token({"sub": str(u.id), "role": u.role.value}, 30)}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                # Deux appareils du même poste sonnent pour le même appel -> une seule fenêtre
                for ch in ("PJSIP/9999-0001", "PJSIP/9999-0002"):
                    session.add(VoipRinging(user_id=u.id, server_id="x", extension="9999", channel=ch, caller_num=NUM))
                from app.core.caller_card import log_call
                await log_call(session, u.id, "9999", NUM, None)
                await log_call(session, u.id, "9999", NUM, None)        # 2e appareil : pas un 2e appel
                await session.flush()
                rings = (await c.get("/api/v1/voip/ringing", headers=H)).json()
                assert len(rings) == 1 and rings[0]["contact"] is None and "overdue" in rings[0]
                recent = (await c.get("/api/v1/mobile/calls/recent", headers=H)).json()
                assert len(recent) == 1 and recent[0]["number_fmt"] == "514 555-0199" and recent[0]["contact"] is None
                last = (await c.get("/api/v1/mobile/calls/last-unknown", headers=H)).json()["call"]
                assert last and last["number_fmt"] == "514 555-0199"          # bouton « ajouter en contact » visible

                # Créer le contact depuis l'appel (app mobile), puis le doublon est refusé
                r = await c.post("/api/v1/mobile/contacts", headers=H, json={"first_name": "Johanne", "last_name": "Essaiappel", "number": NUM, "kind": "mobile", "other": "450 555-0777"})
                assert r.status_code == 200, r.text
                cid = r.json()["id"]
                dup = await c.post("/api/v1/mobile/contacts", headers=H, json={"first_name": "Joanne", "last_name": "Essaiappel", "number": "4385550111", "kind": "mobile"})
                assert dup.status_code == 409, dup.text

                from app.models.contact import Contact
                ct = await session.get(Contact, uuid.UUID(cid))
                assert ct.mobile == "514 555-0199" and ct.phone == "450 555-0777"   # cellulaire + numéro de l'entreprise (sans compagnie)
                # « C'est le numéro de l'entreprise » avec une compagnie sans téléphone -> le téléphone de la compagnie
                from app.models.company import Company
                from app.models.entity import Entity, EntityType
                ent = Entity(entity_type=EntityType.company)
                session.add(ent)
                await session.flush()
                co = Company(id=ent.id, name="Compagnie Essai Appel", office_phone=None)
                session.add(co)
                await session.flush()
                r3 = await c.post("/api/v1/voip/create-contact", headers=H, json={"first_name": "Bob", "last_name": "Essaiappel-Deux",
                                  "number": "8195550100", "kind": "company", "other": "8195550101", "company_id": str(co.id)})
                assert r3.status_code == 200 and r3.json()["company_phone_set"] is True, r3.text
                await session.refresh(co)
                b = await session.get(Contact, uuid.UUID(r3.json()["id"]))
                assert co.office_phone == "819 555-0100" and b.mobile == "819 555-0101" and b.phone is None

                # Le prochain coup d'œil reconnaît l'appelant
                recent = (await c.get("/api/v1/voip/recent", headers=H)).json()
                assert recent[0]["contact"]["id"] == cid

                assert (await c.get("/api/v1/voip/last-unknown", headers=H)).json()["call"] is None   # ajouté : bouton parti

                # Recherche avec une faute (ordinateur et cellulaire)
                found = (await c.get("/api/v1/voip/contact-search", params={"q": "joanne essaiapel"}, headers=H)).json()
                assert found and found[0]["id"] == cid
                mfound = await c.get("/api/v1/mobile/contact-search", params={"q": "johane essaiappel"}, headers=H)
                assert mfound.status_code == 200 and mfound.json()[0]["id"] == cid

                # Ajouter un 2e numéro : cellulaire déjà pris -> refus, puis « autre » -> ok, journal du contact
                occ = await c.post("/api/v1/voip/add-number", headers=H, json={"contact_id": cid, "number": "450 555-0123", "field": "mobile"})
                assert occ.status_code == 409 and "contient déjà" in occ.json()["detail"]
                ok = await c.post("/api/v1/mobile/contacts/add-number", headers=H, json={"contact_id": cid, "number": "450 555-0123", "field": "phone_other"})
                assert ok.status_code == 200 and ok.json()["already"] is False
                again = await c.post("/api/v1/voip/add-number", headers=H, json={"contact_id": cid, "number": "+1 (450) 555-0123", "field": "phone"})
                assert again.json()["already"] is True                   # déjà sur ce contact : rien n'est doublé
                from sqlalchemy import select
                from app.models.entity_log import EntityLog
                logs = (await session.execute(select(EntityLog).where(EntityLog.entity_id == uuid.UUID(cid), EntityLog.field_name == "phone_other"))).scalars().all()
                assert logs and logs[0].new_value == "450 555-0123"
        finally:
            app.dependency_overrides.pop(get_db, None)
            await session.close()
            await trans.rollback()
    await engine.dispose()


def test_appels_et_contacts():
    from conftest import run_async
    run_async(_scenario())


def test_bouton_disparait_apres_10_min():
    async def go():
        from datetime import datetime, timedelta, timezone
        from app.core.caller_card import last_unknown
        from app.models.voip import VoipCallLog
        engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
        async with engine.connect() as conn:
            trans = await conn.begin()
            s = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
            u = User(email=f"old-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="x", hashed_password="x", role=UserRole.tech, is_active=True)
            s.add(u)
            await s.flush()
            s.add(VoipCallLog(user_id=u.id, extension="9999", caller_num=NUM, started_at=datetime.now(timezone.utc) - timedelta(minutes=11)))
            await s.flush()
            assert await last_unknown(s, u.id) is None
            await s.close()
            await trans.rollback()
        await engine.dispose()
    from conftest import run_async
    run_async(go())
