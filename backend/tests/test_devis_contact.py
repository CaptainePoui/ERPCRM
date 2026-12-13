"""TASK-002.23 : le devis va au contact qui décide (pastille qui donne « devis » au portail), et un destinataire qui n'en
porte aucune reçoit « Achats » à l'envoi. « Facturation » est fusionnée dans « Comptes payables ».
Sur la vraie base, dans UNE transaction annulée à la fin (rien n'est gardé, aucun courriel envoyé)."""
import uuid
from datetime import date

import httpx
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.user import User, UserRole



async def _scenario(monkeypatch):
    from app.main import app
    from app.api.v1.endpoints import devis as devis_ep
    from app.core import late_fees
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.contact_company import ContactCompany, ContactCompanyFunction
    from app.models.devis import Devis
    from app.models.entity import Entity, EntityType
    from app.models.entity_log import EntityLog
    from app.models.function import Function
    sent = []

    async def fake_send(**kw):
        sent.append(kw["to_email"])

    async def fake_pdf(*a, **k):
        return b"%PDF", "d.pdf"
    monkeypatch.setattr(devis_ep, "send_devis_email", fake_send)
    monkeypatch.setattr("app.core.doc_pdf.generate_devis_pdf", fake_pdf)

    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

        async def _db():
            yield session
        app.dependency_overrides[get_db] = _db
        try:
            assert late_fees.BILLING_FUNCTIONS == ("comptes payables",)
            fact = (await session.execute(select(Function).where(func.lower(Function.name) == "facturation"))).scalar_one()
            assert fact.is_active is False                     # plus offerte dans les choix

            u = User(email=f"devis-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Devis Test",
                     hashed_password=hash_password("x"), role=UserRole.admin, is_active=True)
            session.add(u)

            async def entity(kind):
                e = Entity(entity_type=kind)
                session.add(e)
                await session.flush()
                return e.id
            co = Company(id=await entity(EntityType.company), name="Compagnie Essai Devis")
            session.add(co)
            pat = Contact(id=await entity(EntityType.person), first_name="Paul", last_name="Principal", email="paul@essai-devis.test")
            session.add(pat)
            await session.flush()
            session.add(ContactCompany(contact_id=pat.id, company_id=co.id, is_primary=True))
            d = Devis(number=f"T{uuid.uuid4().hex[:8]}", company_id=co.id, issue_date=date.today(), valid_until=date.today())
            session.add(d)
            await session.flush()
            did, coid, patid = d.id, co.id, pat.id
            H = {"Authorization": "Bearer " + create_access_token({"sub": str(u.id), "role": u.role.value}, 30)}

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                # Personne ne décide : le principal est proposé, sans pastille
                r = (await c.get(f"/api/v1/devis/{did}/recipient", headers=H, params={"email": "paul@essai-devis.test"})).json()
                assert r["defaut"] == {"courriel": "paul@essai-devis.test", "nom": "Paul Principal", "decide": False}
                assert r["adresse"]["etat"] == "sans_pastille"

                # Un contact avec « direction » (donne « devis ») passe devant le principal
                dina = Contact(id=await entity(EntityType.person), first_name="Dina", last_name="Direction", email="dina@essai-devis.test")
                session.add(dina)
                await session.flush()
                cc = ContactCompany(contact_id=dina.id, company_id=co.id, is_primary=False)
                session.add(cc)
                await session.flush()
                direction = (await session.execute(select(Function).where(func.lower(Function.name) == "direction"))).scalar_one()
                assert "devis" in direction.portal_perms
                session.add(ContactCompanyFunction(contact_company_id=cc.id, function_id=direction.id))
                await session.flush()
                session.expire_all()
                r = (await c.get(f"/api/v1/devis/{did}/recipient", headers=H, params={"email": "dina@essai-devis.test"})).json()
                assert r["defaut"]["courriel"] == "dina@essai-devis.test" and r["defaut"]["decide"] is True
                assert r["adresse"]["etat"] == "deja"

                # Envoi à Paul avec la case cochée : il reçoit « Achats », journal de la compagnie
                s = await c.post(f"/api/v1/devis/{did}/send", headers=H, json={"to_email": "paul@essai-devis.test", "pastille": True})
                assert s.status_code == 200, s.text
                assert sent == ["paul@essai-devis.test"]
                session.expire_all()
                names = (await session.execute(select(func.lower(Function.name)).join(ContactCompanyFunction, ContactCompanyFunction.function_id == Function.id)
                         .join(ContactCompany, ContactCompany.id == ContactCompanyFunction.contact_company_id)
                         .where(ContactCompany.contact_id == patid, ContactCompany.company_id == coid))).scalars().all()
                assert names == ["achats"]
                log = (await session.execute(select(EntityLog).where(EntityLog.entity_id == coid, EntityLog.action == "status_added"))).scalars().all()
                assert any("Achats" in (x.description or "") for x in log)

                # Adresse inconnue + case décochée : aucun contact créé
                s = await c.post(f"/api/v1/devis/{did}/send", headers=H, json={"to_email": "neuf@essai-devis.test", "pastille": False})
                assert s.status_code == 200
                assert not (await session.execute(select(Contact).where(Contact.email == "neuf@essai-devis.test"))).first()
                # … cochée : contact « Achats » créé et relié
                s = await c.post(f"/api/v1/devis/{did}/send", headers=H, json={"to_email": "neuf@essai-devis.test", "pastille": True})
                assert s.status_code == 200
                ct = (await session.execute(select(Contact).where(Contact.email == "neuf@essai-devis.test"))).scalar_one()
                assert ct.first_name == "Achats"
        finally:
            app.dependency_overrides.pop(get_db, None)
            await session.close()
            await trans.rollback()
    await engine.dispose()


def test_devis_au_contact_qui_decide(monkeypatch):
    from conftest import run_async
    run_async(_scenario(monkeypatch))
