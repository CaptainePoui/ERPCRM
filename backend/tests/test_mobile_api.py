"""TASK-064 : essai de bout en bout des routes de l'app mobile, sur la vraie base mais dans UNE transaction annulée à la
fin (rien n'est gardé). Un employé et un administrateur de test sont créés dans cette transaction.

Lancer : cd backend && venv/bin/python -m pytest -q tests/test_mobile_api.py
"""
import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.mobile import EmployeeExpense, KmRateCra, TicketAssignee
from app.models.ticket import Ticket
from app.models.user import User, UserRole


def run(coro):
    from conftest import run_async
    return run_async(coro)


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
            emp = User(email=f"emp-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Employé Test", hashed_password=hash_password("Secret123!"),
                       role=UserRole.tech, is_active=True)
            adm = User(email=f"adm-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Admin Test", hashed_password=hash_password("x"),
                       role=UserRole.admin, is_active=True)
            other = User(email=f"oth-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Autre Test", hashed_password=hash_password("x"),
                         role=UserRole.tech, is_active=True)
            session.add_all([emp, adm, other])
            await session.flush()
            # Taux connus pour l'essai (2025 existe ; l'année courante est ajoutée ici, dans la transaction)
            year = datetime.now().year
            if not await session.get(KmRateCra, year):
                session.add(KmRateCra(year=year, rate_tier1=0.70, rate_tier2=0.64, tier1_limit_km=5000))
            t_other = (await session.execute(select(Ticket).limit(1))).scalar_one()
            t_free = (await session.execute(select(Ticket).where(Ticket.id != t_other.id).limit(1))).scalar_one()
            t_other.assigned_to_id = other.id
            t_free.assigned_to_id = None
            for ta in (await session.execute(select(TicketAssignee).where(TicketAssignee.ticket_id.in_([t_other.id, t_free.id])))).scalars().all():
                await session.delete(ta)
            await session.flush()
            from app.models.company import Company
            co_name = (await session.get(Company, t_free.company_id)).name

            H = lambda u: {"Authorization": "Bearer " + create_access_token({"sub": str(u.id), "role": u.role.value}, 30)}
            tr = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=tr, base_url="http://t") as c:
                # Connexion + renouvellement + déconnexion
                r = await c.post("/api/v1/mobile/auth/login", json={"email": emp.email, "password": "Secret123!"})
                assert r.status_code == 200, r.text
                tok = r.json()
                r2 = await c.post("/api/v1/mobile/auth/refresh", json={"refresh_token": tok["refresh_token"]})
                assert r2.status_code == 200 and r2.json()["refresh_token"] != tok["refresh_token"]
                assert (await c.post("/api/v1/mobile/auth/refresh", json={"refresh_token": tok["refresh_token"]})).status_code == 401
                assert (await c.post("/api/v1/mobile/auth/logout", json={"refresh_token": r2.json()["refresh_token"]})).status_code == 200
                assert (await c.post("/api/v1/mobile/auth/refresh", json={"refresh_token": r2.json()["refresh_token"]})).status_code == 401
                bad = await c.post("/api/v1/mobile/auth/login", json={"email": emp.email, "password": "mauvais"})
                assert bad.status_code == 401

                me = (await c.get("/api/v1/mobile/me", headers=H(emp))).json()
                assert me["privacy_accepted"] is False and me["user"]["is_admin"] is False
                assert (await c.post("/api/v1/mobile/consent", headers=H(emp))).status_code == 200
                assert (await c.get("/api/v1/mobile/me", headers=H(emp))).json()["privacy_accepted"] is True

                # Recherche et fiches
                s = (await c.get("/api/v1/mobile/search", params={"q": co_name[:5]}, headers=H(emp))).json()
                assert any(x["id"] == str(t_free.company_id) for x in s["companies"]) or len(s["companies"]) == 15, s
                co = await c.get(f"/api/v1/mobile/companies/{t_free.company_id}", headers=H(emp))
                assert co.status_code == 200, co.text

                # Tickets : celui d'un autre est refusé, le non assigné est visible
                assert (await c.get(f"/api/v1/mobile/tickets/{t_other.id}", headers=H(emp))).status_code == 403
                assert (await c.get(f"/api/v1/mobile/tickets/{t_other.id}", headers=H(adm))).status_code == 200
                d = (await c.get(f"/api/v1/mobile/tickets/{t_free.id}", headers=H(emp))).json()
                assert d["unassigned"] is True
                d = (await c.post(f"/api/v1/mobile/tickets/{t_free.id}/assign-me", headers=H(emp))).json()
                assert d["is_mine"] and "Employé Test" in d["assignees"]
                mine = (await c.get("/api/v1/mobile/tickets", params={"tab": "mine", "status": "tous"}, headers=H(emp))).json()
                assert any(x["id"] == str(t_free.id) for x in mine)
                n = await c.post(f"/api/v1/mobile/tickets/{t_free.id}/notes", json={"body": "Note de test mobile"}, headers=H(emp))
                assert n.status_code == 200, n.text
                assert n.json()["notes"][0]["body"] == "Note de test mobile"

                # Déplacement : aller-retour de ~2,2 km, avec un point imprécis et un saut impossible
                start = datetime.now(timezone.utc) - timedelta(minutes=30)
                tp = (await c.post("/api/v1/mobile/trips", json={"client_ref": "test-" + uuid.uuid4().hex, "kind": "ticket", "ticket_id": str(t_free.id),
                                                                  "started_at": start.isoformat()}, headers=H(emp))).json()
                pts = [{"t": (start + timedelta(seconds=5 * i)).isoformat(), "lat": 45.5 + i * 0.001, "lon": -73.6, "acc": 5} for i in range(11)]
                pts += [{"t": (start + timedelta(seconds=55 + 5 * i)).isoformat(), "lat": 45.51 - i * 0.001, "lon": -73.6, "acc": 5} for i in range(1, 11)]
                pts.append({"t": (start + timedelta(seconds=12)).isoformat(), "lat": 45.9, "lon": -73.6, "acc": 90})
                pts.append({"t": (start + timedelta(seconds=13)).isoformat(), "lat": 46.5, "lon": -73.6, "acc": 5})
                assert (await c.post(f"/api/v1/mobile/trips/{tp['id']}/points", json={"points": pts}, headers=H(emp))).status_code == 200
                # renvoi du même lot (hors-ligne) : aucun doublon
                assert (await c.post(f"/api/v1/mobile/trips/{tp['id']}/points", json={"points": pts}, headers=H(emp))).status_code == 200
                assert (await c.get(f"/api/v1/mobile/trips/{tp['id']}", headers=H(other))).status_code == 404   # tracé : pas un autre employé
                pv = (await c.get(f"/api/v1/mobile/trips/{tp['id']}/preview", headers=H(emp))).json()
                assert 2.1 < pv["km"] < 2.3, pv
                st = (await c.post(f"/api/v1/mobile/trips/{tp['id']}/stop", json={"motive": "ticket_client", "note": "essai"}, headers=H(emp))).json()
                exp = (await c.get(f"/api/v1/mobile/expenses/{st['expense_id']}", headers=H(emp))).json()
                assert exp["kind"] == "km" and exp["amount"] > 0 and exp["ticket_id"] == str(t_free.id)
                # Correction des km : GPS gardé, montant recalculé, visible par l'admin dans le journal
                ex2 = (await c.put(f"/api/v1/mobile/expenses/{exp['id']}", json={"km_corrected": 10}, headers=H(emp))).json()
                assert ex2["km_gps"] == exp["km_gps"] and ex2["km"] == 10 and ex2["amount"] > exp["amount"]
                adm_view = (await c.get(f"/api/v1/mobile/expenses/{exp['id']}", headers=H(adm))).json()
                assert any(l["action"] == "correction_km" for l in adm_view["log"])

                # Reçu (saisie manuelle : la lecture Zéko tourne en tâche de fond, hors de cet essai)
                files = {"file": ("recu.jpg", b"\xff\xd8\xff\xe0" + b"0" * 200, "image/jpeg")}
                rc = (await c.post("/api/v1/mobile/receipts", files=files, headers=H(emp))).json()
                assert rc["read_status"] == "a_lire" and rc["confirmed"] is False
                cats = (await c.get("/api/v1/mobile/settings", headers=H(emp))).json()["categories"]
                rc2 = await c.put(f"/api/v1/mobile/expenses/{rc['id']}", json={
                    "vendor": "Patrick Morin", "subtotal": 10.0, "tps": 0.5, "tvq": 1.0, "amount": 11.5, "category_id": cats[1]["id"],
                    "ticket_id": str(t_free.id), "reimbursable": True, "confirmed": True}, headers=H(emp))
                assert rc2.status_code == 200 and rc2.json()["confirmed"] is True

                # Retrait (admin seulement, raison obligatoire), annulation
                assert (await c.post(f"/api/v1/mobile/admin/expenses/{rc['id']}/remove", json={"reason": "x"}, headers=H(emp))).status_code == 403
                assert (await c.post(f"/api/v1/mobile/admin/expenses/{rc['id']}/remove", json={"reason": " "}, headers=H(adm))).status_code == 400
                assert (await c.post(f"/api/v1/mobile/admin/expenses/{rc['id']}/remove", json={"reason": "Pas une dépense d'entreprise"}, headers=H(adm))).status_code == 200
                lst = (await c.get("/api/v1/mobile/expenses", headers=H(emp))).json()
                removed = next(x for x in lst["items"] if x["id"] == rc["id"])
                assert removed["status"] == "retiree" and removed["removed_reason"] == "Pas une dépense d'entreprise"
                assert lst["totals"]["receipts_amount"] == 0
                assert (await c.post(f"/api/v1/mobile/admin/expenses/{rc['id']}/restore", headers=H(adm))).status_code == 200
                # Un employé ne voit pas les dépenses d'un autre
                assert (await c.get(f"/api/v1/mobile/expenses/{rc['id']}", headers=H(other))).status_code == 404

                # Remboursement du lot -> écritures dans les livres, montants figés
                today = date.today()
                rb = (await c.post("/api/v1/mobile/admin/reimburse", json={"user_id": str(emp.id), "start": str(today - timedelta(days=2)),
                                                                            "end": str(today + timedelta(days=1))}, headers=H(adm))).json()
                assert rb["rembourses"] == 2 and rb["ecritures"] == 2, rb
                e_km = await session.get(EmployeeExpense, uuid.UUID(exp["id"]))
                await session.refresh(e_km)
                assert e_km.status == "remboursee" and e_km.accounting_expense_id
                frozen = float(e_km.amount)
                await c.put("/api/v1/mobile/settings/rates", json={"year": e_km.expense_date.year, "rate_tier1": 0.99, "rate_tier2": 0.9}, headers=H(adm))
                await session.refresh(e_km)
                assert float(e_km.amount) == frozen          # un changement de taux ne touche jamais une dépense remboursée
                assert (await c.put(f"/api/v1/mobile/expenses/{exp['id']}", json={"km_corrected": 3}, headers=H(adm))).status_code == 403

                # Exports
                csv_ = await c.get("/api/v1/mobile/export/kilometrage.csv", params={"user_id": str(emp.id)}, headers=H(adm))
                assert csv_.status_code == 200 and "Registre de kilométrage" in csv_.text
                pdf = await c.get("/api/v1/mobile/export/recus.pdf", params={"user_id": str(emp.id)}, headers=H(adm))
                assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
                # Paramètres : réservés à l'admin
                assert (await c.put("/api/v1/mobile/settings/bonus", json={"effective_date": "2026-01-01", "bonus_per_km": 0.1}, headers=H(emp))).status_code == 403
        finally:
            app.dependency_overrides.pop(get_db, None)
            await session.close()
            await trans.rollback()
            import shutil
            from app.core.mobile_receipts import STORAGE
            shutil.rmtree(STORAGE / str(emp.id), ignore_errors=True)     # photo de l'essai (le disque n'est pas dans la transaction)
    await engine.dispose()


def test_mobile_api_end_to_end():
    run(_scenario())
