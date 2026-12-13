"""TASK-064 point 2 : compte SIP (mot de passe chiffré, rendu à son propriétaire seulement), qui appelle, chrono du ticket.
Vraie base, UNE transaction annulée à la fin."""
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.models.mobile import MobileSipAccount
from app.models.ticket import Ticket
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
        try:
            u = User(email=f"sip-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Sip Test", hashed_password=hash_password("x"),
                     role=UserRole.tech, is_active=True, voip_extension="9998")
            adm = User(email=f"sipadm-{uuid.uuid4().hex[:6]}@mobile-test.simpleip.ca", full_name="Adm", hashed_password=hash_password("x"),
                       role=UserRole.admin, is_active=True)
            session.add_all([u, adm])
            await session.flush()
            HA = {"Authorization": "Bearer " + create_access_token({"sub": str(adm.id), "role": adm.role.value}, 30)}
            H = {"Authorization": "Bearer " + create_access_token({"sub": str(u.id), "role": u.role.value}, 30)}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                assert (await c.get("/api/v1/mobile/sip/config", headers=H)).json() == {"configured": False, "extension": "9998"}
                # Réglé par l'administrateur (Admin › Utilisateurs) ; l'employé ne peut pas le faire lui-même
                url = f"/api/v1/admin/users/{u.id}/sip-password"
                assert (await c.put(url, json={"password": "x"}, headers=H)).status_code == 403
                assert (await c.put(url, json={"password": " "}, headers=HA)).status_code == 400
                assert (await c.get(url, headers=HA)).json() == {"set": False}
                assert (await c.put(url, json={"password": "Secr3t!"}, headers=HA)).status_code == 200
                assert (await c.get(url, headers=HA)).json() == {"set": True}
                acc = await session.get(MobileSipAccount, u.id)
                assert acc.password_enc != "Secr3t!"                                   # chiffré en base
                cfg = (await c.get("/api/v1/mobile/sip/config", headers=H)).json()
                assert cfg["configured"] and cfg["password"] == "Secr3t!" and cfg["ws_path"] == "/api/v1/mobile/sip-ws" and cfg["domain"]
                # changer le poste dans la fiche : l'app suit (une seule source, users.voip_extension)
                assert (await c.put(f"/api/v1/admin/users/{u.id}", json={"voip_extension": "9997"}, headers=HA)).status_code == 200
                cfg = (await c.get("/api/v1/mobile/sip/config", headers=H)).json()
                assert cfg["extension"] == "9997" and cfg["password"] == "Secr3t!"
                who = (await c.get("/api/v1/mobile/caller", params={"number": "5145550199"}, headers=H)).json()
                assert who["number_fmt"] == "514 555-0199" and "overdue" in who

                # Chrono d'un ticket qui lui est assigné
                t = (await session.execute(select(Ticket).where(Ticket.status.not_in(("ferme", "facture"))).limit(1))).scalar_one()
                t.assigned_to_id = u.id
                await session.flush()
                st = (await c.post(f"/api/v1/mobile/tickets/{t.id}/timer/start", headers=H)).json()
                assert st["running"] is True, st
                assert (await c.post("/api/v1/mobile/presence", headers=H)).status_code == 200
                st = (await c.post(f"/api/v1/mobile/tickets/{t.id}/timer/pause", headers=H)).json()
                assert st["running"] is False
                assert (await c.delete(url, headers=HA)).status_code == 200
                assert (await c.get("/api/v1/mobile/sip/config", headers=H)).json()["configured"] is False
        finally:
            app.dependency_overrides.pop(get_db, None)
            await session.close()
            await trans.rollback()
    await engine.dispose()


def test_poste_sip_et_chrono():
    from conftest import run_async
    run_async(_scenario())


def test_voix_hors_du_bureau_adresse_publique_ajoutee():
    """2026-12-11 : le UCM n'annonce que 192.168.x ; le relais ajoute le même port sur l'adresse publique."""
    from app.api.v1.endpoints.mobile_sip import _publicize
    body = ("v=0\r\nm=audio 11819 UDP/TLS/RTP/SAVPF 0\r\n"
            "a=candidate:H1 1 UDP 2130706431 192.168.1.5 11819 typ host\r\n"
            "a=candidate:H2 1 UDP 2130706431 151.101.1.69 11900 typ host\r\n")
    msg = f"SIP/2.0 200 OK\r\nCSeq: 2 INVITE\r\nl: {len(body)}\r\n\r\n" + body
    out = _publicize(msg, "198.51.100.7")
    head, b = out.split("\r\n\r\n", 1)
    assert "198.51.100.7 11819 typ srflx raddr 192.168.1.5 rport 11819" in b
    assert b.count("198.51.100.7") == 1                                   # un candidat déjà public n'est pas doublé
    assert f"Content-Length: {len(b.encode())}" in head and "\r\nl:" not in head
    assert _publicize(msg, None) == msg and _publicize("OPTIONS sip:x SIP/2.0\r\n\r\n", "198.51.100.7").startswith("OPTIONS")
