"""TASK-064 D34 : véhicule de compagnie (registre sans dépense, auto personnelle, odomètre, km personnels, essence réservée).
Vraie base, UNE transaction annulée à la fin (rien n'est gardé)."""
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.mobile import EmployeeExpense, KmRateCra, MobileTrip
from app.models.user import User, UserRole


async def _scenario():
    from app.main import app
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

        async def _db():
            yield session
        app.dependency_overrides[get_db] = _db
        emp = noveh = None
        try:
            mk = lambda n, r: User(email=f"{n}-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name=f"{n} Test",
                                   hashed_password=hash_password("x"), role=r, is_active=True)
            emp, noveh, adm = mk("veh", UserRole.tech), mk("noveh", UserRole.tech), mk("adm", UserRole.admin)
            session.add_all([emp, noveh, adm])
            await session.flush()
            year = datetime.now().year
            if not await session.get(KmRateCra, year):
                session.add(KmRateCra(year=year, rate_tier1=0.70, rate_tier2=0.64, tier1_limit_km=5000))
            await session.flush()
            H = lambda u: {"Authorization": "Bearer " + create_access_token({"sub": str(u.id), "role": u.role.value}, 30)}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                # L'admin crée le véhicule et le confie ; un employé = un seul véhicule ; employé seul : refusé
                assert (await c.post("/api/v1/mobile/admin/vehicles", json={"name": "Camion"}, headers=H(emp))).status_code == 403
                r = await c.post("/api/v1/mobile/admin/vehicles", json={"name": "Camion essai", "plate": "abc 123", "assigned_user_id": str(emp.id)}, headers=H(adm))
                assert r.status_code == 200, r.text
                vid = r.json()["id"]
                dup = await c.post("/api/v1/mobile/admin/vehicles", json={"name": "Autre", "assigned_user_id": str(emp.id)}, headers=H(adm))
                assert dup.status_code == 409
                me = (await c.get("/api/v1/mobile/me", headers=H(emp))).json()
                assert me["vehicle"]["plate"] == "ABC 123" and any(a["kind"] == "odometre" for a in me["alerts"])
                assert me["privacy_accepted"] is False and me["privacy_version"] == 2        # nouvel avis (véhicule)

                # Déplacement avec le véhicule : registre, aucune dépense
                async def trip(user, personal=False):
                    start = datetime.now(timezone.utc) - timedelta(minutes=20)
                    tp = (await c.post("/api/v1/mobile/trips", json={"client_ref": "v-" + uuid.uuid4().hex, "kind": "rapide",
                                                                      "started_at": start.isoformat()}, headers=H(user))).json()
                    pts = [{"t": (start + timedelta(seconds=5 * i)).isoformat(), "lat": 45.5 + i * 0.001, "lon": -73.6, "acc": 5} for i in range(21)]
                    await c.post(f"/api/v1/mobile/trips/{tp['id']}/points", json={"points": pts}, headers=H(user))
                    pv = (await c.get(f"/api/v1/mobile/trips/{tp['id']}/preview", headers=H(user))).json()
                    st = (await c.post(f"/api/v1/mobile/trips/{tp['id']}/stop", json={"motive": "materiel", "use_personal_car": personal}, headers=H(user))).json()
                    return tp["id"], pv, st
                tid, pv, st = await trip(emp)
                assert pv["vehicle"]["name"] == "Camion essai"
                assert st["expense_id"] is None and st["vehicle"] == "Camion essai" and 2.1 < st["km"] < 2.3, st
                assert not (await session.execute(select(EmployeeExpense).where(EmployeeExpense.trip_id == uuid.UUID(tid)))).scalar()
                # Cette fois avec son auto personnelle : dépense de km normale
                tid2, _pv, st2 = await trip(emp, personal=True)
                assert st2["expense_id"] and (await session.get(MobileTrip, uuid.UUID(tid2))).vehicle_id is None
                mine = (await c.get("/api/v1/mobile/vehicle", headers=H(emp))).json()
                assert len(mine["trips"]) == 1 and 2.1 < mine["month"]["business_km"] < 2.3

                # Odomètre : jamais plus bas qu'avant ; km personnels = odomètre - registre
                today = date.today()
                m0 = today.replace(day=1)
                prev = (m0 - timedelta(days=1)).replace(day=1)
                assert (await c.post("/api/v1/mobile/vehicle/odometer", json={"km": 80000, "reading_date": prev.isoformat()}, headers=H(emp))).status_code == 200
                low = await c.post("/api/v1/mobile/vehicle/odometer", json={"km": 79000, "reading_date": m0.isoformat()}, headers=H(emp))
                assert low.status_code == 400
                assert (await c.post("/api/v1/mobile/vehicle/odometer", json={"km": 81500, "reading_date": m0.isoformat()}, headers=H(emp))).status_code == 200
                vs = (await c.get("/api/v1/mobile/admin/vehicles", headers=H(adm))).json()
                v = next(x for x in vs if x["id"] == vid)
                assert v["last_month"]["total_km"] == 1500 and v["last_month"]["personal_km"] == 1500 and v["odometer_due"] is False
                rep = (await c.get(f"/api/v1/mobile/admin/vehicles/{vid}/report", params={"year": prev.year}, headers=H(adm))).json()
                assert rep["months"][prev.month - 1]["total_km"] == 1500

                # Essence : refusée sans véhicule, reliée au véhicule sinon
                cats = (await c.get("/api/v1/mobile/settings", headers=H(emp))).json()["categories"]
                gas = next(x for x in cats if x["company_vehicle_only"])
                files = {"file": ("recu.jpg", b"\xff\xd8\xff\xe0" + b"0" * 200, "image/jpeg")}
                r_no = (await c.post("/api/v1/mobile/receipts", files=files, headers=H(noveh))).json()
                bad = await c.put(f"/api/v1/mobile/expenses/{r_no['id']}", json={"category_id": gas["id"]}, headers=H(noveh))
                assert bad.status_code == 400 and "réservée" in bad.json()["detail"]
                r_ok = (await c.post("/api/v1/mobile/receipts", files=files, headers=H(emp))).json()
                ok = await c.put(f"/api/v1/mobile/expenses/{r_ok['id']}", json={"category_id": gas["id"], "amount": 80.0, "confirmed": True}, headers=H(emp))
                assert ok.status_code == 200, ok.text
                assert str((await session.get(EmployeeExpense, uuid.UUID(r_ok["id"]))).vehicle_id) == vid
                assert (await c.get("/api/v1/mobile/vehicle", headers=H(emp))).json()["month"]["gas"] == 80.0
        finally:
            app.dependency_overrides.pop(get_db, None)
            await session.close()
            await trans.rollback()
            import shutil
            from app.core.mobile_receipts import STORAGE
            for u in (emp, noveh):
                if u is not None:
                    shutil.rmtree(STORAGE / str(u.id), ignore_errors=True)
    await engine.dispose()


def test_vehicule_de_compagnie():
    from conftest import run_async
    run_async(_scenario())
