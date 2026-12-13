"""Nettoyage administrateur (Philippe 2026-12-11) : seule une dépense RETIRÉE se supprime définitivement, avec son
déplacement et ses points GPS ; une ligne reste au journal. Vraie base, une transaction annulée à la fin."""
import uuid
from datetime import date, datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.user import User, UserRole


async def _scenario():
    from app.main import app
    from app.models.mobile import EmployeeExpense, EmployeeExpenseLog, MobileTrip, MobileTripPoint
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    async with engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

        async def _db():
            yield session
        app.dependency_overrides[get_db] = _db
        try:
            u = User(email=f"del-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Essai Suppression",
                     hashed_password=hash_password("x"), role=UserRole.admin, is_active=True)
            session.add(u)
            await session.flush()
            now = datetime.now(timezone.utc)
            t = MobileTrip(user_id=u.id, kind="rapide", status="termine", started_at=now, ended_at=now)
            session.add(t)
            await session.flush()
            session.add(MobileTripPoint(trip_id=t.id, lat=46.0, lon=-73.4, recorded_at=now))
            e = EmployeeExpense(user_id=u.id, kind="km", status="active", expense_date=date.today(), trip_id=t.id, km_gps=3.0)
            session.add(e)
            await session.flush()
            eid, tid, uid = e.id, t.id, u.id
            H = {"Authorization": "Bearer " + create_access_token({"sub": str(uid), "role": "admin"}, 30)}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                r = await c.delete(f"/api/v1/mobile/admin/expenses/{eid}", headers=H)
                assert r.status_code == 400                                   # active : il faut la retirer d'abord
                assert (await c.post(f"/api/v1/mobile/admin/expenses/{eid}/remove", headers=H, json={"reason": "Test"})).status_code == 200
                r = await c.delete(f"/api/v1/mobile/admin/expenses/{eid}", headers=H)
                assert r.status_code == 200, r.text
            session.expire_all()
            assert await session.get(EmployeeExpense, eid) is None
            assert await session.get(MobileTrip, tid) is None
            assert not (await session.execute(select(MobileTripPoint).where(MobileTripPoint.trip_id == tid))).first()
            logs = (await session.execute(select(EmployeeExpenseLog).where(EmployeeExpenseLog.user_id == uid,
                                                                           EmployeeExpenseLog.action == "suppression"))).scalars().all()
            assert len(logs) == 1 and logs[0].details["raison_retiree"] == "Test" and logs[0].details["employe"] == "Essai Suppression"
        finally:
            app.dependency_overrides.pop(get_db, None)
            await session.close()
            await trans.rollback()
    await engine.dispose()


def test_suppression_dune_depense_retiree():
    from conftest import run_async
    run_async(_scenario())
