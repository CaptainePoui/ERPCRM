"""Assistance a distance (TASK-060, 2026-11-16) : le technicien cree un code dans la fiche du client ; le client l'entre
dans l'application Simple IP, accepte, l'application lance l'agent temporaire ; ERPCRM suit chaque etape.

Employes : /v1/assist/sessions...   Application Simple IP : /v1/assist/app/... (le code suffit ; si le client est
connecte a son portail, le code doit etre celui de SA compagnie)."""
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core import meshcentral
from app.core.security import decode_token
from app.api.v1.endpoints.auth import get_current_user
from app.models.assist import AssistGroup, AssistSession, AssistRecording
from app.models.company import Company
from app.models.contact import Contact
from app.models.contact_company import ContactCompany
from app.models.ticket import Ticket
from app.models.portal import PortalUser
from app.models.user import User

router = APIRouter()
CODE_MINUTES = 10
OPEN = ("en_attente", "code_entre", "autorise", "lance", "connecte")
_failed: dict[str, list[float]] = {}          # essais de code rates par adresse (10 min, 5 au plus)
# Videos des sessions (TASK-060, 2026-11-17) : hors du dossier public, incluses dans la sauvegarde
REC_DIR = Path(__file__).resolve().parents[4] / "storage" / "assist_recordings"
CHUNK_MAX = 50 * 1024 * 1024                  # morceau envoye par l'application (Cloudflare limite a 100 Mo)


def _now():
    return datetime.now(timezone.utc)


def _rec_out(r: AssistRecording) -> dict:
    return {"id": str(r.id), "started_by": r.started_by, "status": r.status, "size_bytes": r.size_bytes,
            "duration_seconds": r.duration_seconds, "started_at": r.started_at, "ended_at": r.ended_at}


def _out(s: AssistSession, company_name: str | None = None, tech_name: str | None = None,
         recordings: list[AssistRecording] | None = None, contact_name: str | None = None,
         ticket_number: str | None = None) -> dict:
    return {
        "contact_id": str(s.contact_id) if s.contact_id else None, "contact_name": contact_name,
        "ticket_id": str(s.ticket_id) if s.ticket_id else None, "ticket_number": ticket_number,
        "record_wanted": s.record_wanted, "record_by": s.record_by,
        "recordings": [_rec_out(r) for r in (recordings or [])],
        "id": str(s.id), "company_id": str(s.company_id), "company_name": company_name, "tech_name": tech_name,
        "code": s.code, "status": s.status, "expires_at": s.expires_at, "computer_name": s.computer_name,
        "created_at": s.created_at, "code_entered_at": s.code_entered_at, "consented_at": s.consented_at,
        "launched_at": s.launched_at, "connected_at": s.connected_at, "ended_at": s.ended_at,
        "control_url": meshcentral.console_url(s.node_id) if s.node_id and s.status == "connecte" else None,
    }


def _expire(s: AssistSession) -> None:
    if s.status in ("en_attente", "code_entre", "autorise") and s.expires_at < _now():
        s.status = "expiree"
        s.ended_at = s.ended_at or _now()


async def _group(db: AsyncSession, company: Company) -> str:
    g = (await db.execute(select(AssistGroup).where(AssistGroup.company_id == company.id))).scalar_one_or_none()
    if g:
        return g.mesh_id
    mesh_id = await meshcentral.create_group(f"{company.name} ({str(company.id)[:8]})")
    db.add(AssistGroup(company_id=company.id, mesh_id=mesh_id))
    await db.flush()
    return mesh_id


async def _refresh_connection(db: AsyncSession, s: AssistSession) -> None:
    """Agent lance -> cherche l'appareil connecte dans le groupe de la compagnie."""
    if s.status != "lance":
        return
    g = (await db.execute(select(AssistGroup).where(AssistGroup.company_id == s.company_id))).scalar_one_or_none()
    if not g:
        return
    try:
        nodes = await meshcentral.group_nodes(g.mesh_id)
    except Exception:
        return
    online = [n for n in nodes if (n.get("conn") or 0) & 1]
    if s.computer_name:
        same = [n for n in online if (n.get("name") or "").lower() == s.computer_name.lower()]
        online = same or online
    if online:
        n = max(online, key=lambda n: n.get("agct") or 0)
        s.node_id, s.status, s.connected_at = n["_id"], "connecte", _now()


# ── Employes ─────────────────────────────────────────────────────────────────────────────────

class SessionIn(BaseModel):
    company_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    ticket_id: uuid.UUID | None = None


@router.post("/sessions")
async def create_session(payload: SessionIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    if not meshcentral.configured():
        raise HTTPException(status_code=503, detail="L'assistance à distance n'est pas configurée sur ce serveur")
    company_id, contact_id = payload.company_id, payload.contact_id
    if payload.ticket_id:                      # depuis un ticket : sa compagnie et son contact
        t = await db.get(Ticket, payload.ticket_id)
        if not t:
            raise HTTPException(status_code=404, detail="Ticket introuvable")
        company_id, contact_id = t.company_id, contact_id or t.contact_id
    if contact_id and not company_id:          # depuis un contact : sa compagnie, s'il n'en a qu'une
        cids = (await db.execute(select(ContactCompany.company_id).where(ContactCompany.contact_id == contact_id,
                ContactCompany.is_active.is_(True)))).scalars().all()
        if len(cids) != 1:
            raise HTTPException(status_code=400, detail="Choisissez la compagnie du contact")
        company_id = cids[0]
    company = await db.get(Company, company_id) if company_id else None
    if not company:
        raise HTTPException(status_code=404, detail="Compagnie introuvable")
    try:
        await _group(db, company)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Serveur d'assistance injoignable : {e}")
    for old in (await db.execute(select(AssistSession).where(AssistSession.company_id == company.id,
                AssistSession.status.in_(("en_attente", "code_entre", "autorise"))))).scalars().all():
        old.status, old.ended_at = "remplacee", _now()
    active = set((await db.execute(select(AssistSession.code).where(AssistSession.status.in_(OPEN),
                 AssistSession.expires_at > _now()))).scalars().all())
    code = next(c for c in (f"{secrets.randbelow(10**6):06d}" for _ in range(50)) if c not in active)
    s = AssistSession(company_id=company.id, created_by_id=user.id, code=code, status="en_attente",
                      contact_id=contact_id, ticket_id=payload.ticket_id,
                      expires_at=_now() + timedelta(minutes=CODE_MINUTES))
    db.add(s)
    await db.commit()
    return _out(s, company.name, user.full_name)


@router.get("/sessions/{session_id}")
async def get_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    s = await db.get(AssistSession, session_id)
    if not s:
        raise HTTPException(status_code=404, detail="Session introuvable")
    _expire(s)
    await _refresh_connection(db, s)
    await db.commit()
    return _out(s, recordings=(await _recordings(db, [s.id])).get(s.id))


async def _recordings(db: AsyncSession, ids: list) -> dict:
    out: dict = {}
    if ids:
        for r in (await db.execute(select(AssistRecording).where(AssistRecording.session_id.in_(ids))
                  .order_by(AssistRecording.started_at))).scalars().all():
            out.setdefault(r.session_id, []).append(r)
    return out


async def _list(db: AsyncSession, where) -> list[dict]:
    rows = (await db.execute(select(AssistSession, User.full_name, Company.name, Contact.first_name, Contact.last_name, Ticket.number)
            .outerjoin(User, User.id == AssistSession.created_by_id).outerjoin(Company, Company.id == AssistSession.company_id)
            .outerjoin(Contact, Contact.id == AssistSession.contact_id).outerjoin(Ticket, Ticket.id == AssistSession.ticket_id)
            .where(where).order_by(AssistSession.created_at.desc()).limit(20))).all()
    for r in rows:
        _expire(r[0])
    await db.commit()
    recs = await _recordings(db, [r[0].id for r in rows])
    return [_out(s, company_name=cn, tech_name=n, recordings=recs.get(s.id),
                 contact_name=" ".join(x for x in (fn, ln) if x) or None, ticket_number=tn)
            for s, n, cn, fn, ln, tn in rows]


@router.get("/companies/{company_id}/sessions")
async def company_sessions(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _list(db, AssistSession.company_id == company_id)


@router.get("/contacts/{contact_id}/sessions")
async def contact_sessions(contact_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _list(db, AssistSession.contact_id == contact_id)


@router.get("/tickets/{ticket_id}/sessions")
async def ticket_sessions(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _list(db, AssistSession.ticket_id == ticket_id)


@router.post("/sessions/{session_id}/end")
async def end_session(session_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    s = await db.get(AssistSession, session_id)
    if not s:
        raise HTTPException(status_code=404, detail="Session introuvable")
    if s.status in OPEN:
        s.status, s.ended_at = "terminee", _now()
    await db.commit()
    return _out(s)


class RecordIn(BaseModel):
    on: bool


def _set_record(s: AssistSession, on: bool, by: str) -> None:
    if on and s.status not in OPEN:
        raise HTTPException(status_code=409, detail="La session est terminée")
    s.record_wanted = on
    s.record_by = by if on else s.record_by


@router.post("/sessions/{session_id}/record")
async def tech_record(session_id: uuid.UUID, payload: RecordIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Le technicien demande (ou arrete) l'enregistrement : l'application du client le voit au prochain suivi (2 s)."""
    s = await db.get(AssistSession, session_id)
    if not s:
        raise HTTPException(status_code=404, detail="Session introuvable")
    _set_record(s, payload.on, "tech")
    await db.commit()
    return _out(s, recordings=(await _recordings(db, [s.id])).get(s.id))


@router.get("/recordings/{recording_id}/video")
async def recording_video(recording_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    r = await db.get(AssistRecording, recording_id)
    path = REC_DIR / f"{recording_id}.mp4"
    if not r or r.status != "pret" or not path.exists():
        raise HTTPException(status_code=404, detail="Vidéo introuvable")
    return FileResponse(path, media_type="video/mp4", filename=f"assistance_{r.started_at:%Y-%m-%d_%H%M}.mp4")


# ── Application Simple IP ──────────────────────────────────────────────────────────────────────

async def _portal_user(request: Request, db: AsyncSession) -> PortalUser | None:
    h = request.headers.get("authorization") or ""
    if not h.lower().startswith("bearer "):
        return None
    try:
        p = decode_token(h[7:].strip())
        if p.get("type") != "portal":
            return None
        u = await db.get(PortalUser, uuid.UUID(str(p.get("sub"))))
        return u if u and u.is_active else None
    except Exception:
        return None


async def _app_session(request: Request, db: AsyncSession, session_id: uuid.UUID, token: str) -> AssistSession:
    s = await db.get(AssistSession, session_id)
    if not s or not token or not secrets.compare_digest(token, s.code):
        raise HTTPException(status_code=404, detail="Session introuvable")
    _expire(s)
    return s


class RedeemIn(BaseModel):
    code: str
    computer_name: str | None = None


@router.post("/app/redeem")
async def app_redeem(payload: RedeemIn, request: Request, db: AsyncSession = Depends(get_db)):
    ip = request.headers.get("cf-connecting-ip") or request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    now = time.time()
    tries = [t for t in _failed.get(ip, []) if now - t < 600]
    if len(tries) >= 5:
        raise HTTPException(status_code=429, detail="Trop d'essais. Attendez quelques minutes ou appelez Simple IP au 514-282-2009.")
    code = "".join(ch for ch in payload.code if ch.isdigit())
    s = (await db.execute(select(AssistSession).where(AssistSession.code == code, AssistSession.status == "en_attente",
         AssistSession.expires_at > _now()))).scalars().first()
    pu = await _portal_user(request, db)
    if not s or (pu and pu.company_id != s.company_id):
        _failed[ip] = tries + [now]
        raise HTTPException(status_code=404, detail="Ce code n'est pas valide ou a expiré. Vérifiez-le avec votre technicien.")
    s.status, s.code_entered_at = "code_entre", _now()
    s.portal_user_id = pu.id if pu else None
    s.computer_name = (payload.computer_name or "")[:255] or None
    company = await db.get(Company, s.company_id)
    tech = await db.get(User, s.created_by_id) if s.created_by_id else None
    await db.commit()
    return _out(s, company.name if company else None, tech.full_name if tech else None)


@router.get("/app/{session_id}")
async def app_status(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    await _refresh_connection(db, s)
    await db.commit()
    return _out(s)


@router.post("/app/{session_id}/consent")
async def app_consent(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    if s.status != "code_entre":
        raise HTTPException(status_code=409, detail="Cette session n'attend plus d'autorisation")
    s.status, s.consented_at = "autorise", _now()
    await db.commit()
    return _out(s)


@router.post("/app/{session_id}/refuse")
async def app_refuse(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    if s.status in OPEN:
        s.status, s.ended_at = "refusee", _now()
    await db.commit()
    return _out(s)


@router.get("/app/{session_id}/agent")
async def app_agent(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    if s.status not in ("autorise", "lance"):
        raise HTTPException(status_code=409, detail="Le client n'a pas encore autorisé la connexion")
    g = (await db.execute(select(AssistGroup).where(AssistGroup.company_id == s.company_id))).scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=409, detail="Groupe d'assistance introuvable")
    try:
        data = await meshcentral.temporary_agent(g.mesh_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Serveur d'assistance injoignable : {e}")
    await db.commit()
    return Response(content=data, media_type="application/octet-stream")


@router.post("/app/{session_id}/launched")
async def app_launched(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    if s.status == "autorise":
        s.status, s.launched_at = "lance", _now()
    await db.commit()
    return _out(s)


@router.post("/app/{session_id}/end")
async def app_end(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    if s.status in OPEN:
        s.status, s.ended_at = "terminee", _now()
    await db.commit()
    return _out(s)


@router.post("/app/{session_id}/record")
async def app_record(session_id: uuid.UUID, code: str, payload: RecordIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Le client demande (ou arrete) l'enregistrement depuis l'application."""
    s = await _app_session(request, db, session_id, code)
    _set_record(s, payload.on, "client")
    await db.commit()
    return _out(s)


@router.post("/app/{session_id}/recordings")
async def app_recording_start(session_id: uuid.UUID, code: str, request: Request, db: AsyncSession = Depends(get_db)):
    s = await _app_session(request, db, session_id, code)
    r = AssistRecording(session_id=s.id, started_by=s.record_by, status="en_cours")
    db.add(r)
    await db.commit()
    REC_DIR.mkdir(parents=True, exist_ok=True)
    (REC_DIR / f"{r.id}.part").write_bytes(b"")
    return _rec_out(r)


async def _app_recording(request: Request, db: AsyncSession, session_id: uuid.UUID, code: str, recording_id: uuid.UUID) -> AssistRecording:
    s = await _app_session(request, db, session_id, code)
    r = await db.get(AssistRecording, recording_id)
    if not r or r.session_id != s.id or r.status != "en_cours":
        raise HTTPException(status_code=404, detail="Enregistrement introuvable")
    return r


@router.put("/app/{session_id}/recordings/{recording_id}")
async def app_recording_chunk(session_id: uuid.UUID, recording_id: uuid.UUID, code: str, offset: int, request: Request,
                              db: AsyncSession = Depends(get_db)):
    """Un morceau de la video, a la suite du precedent (offset = taille deja recue : un envoi repete est ignore)."""
    r = await _app_recording(request, db, session_id, code, recording_id)
    part = REC_DIR / f"{r.id}.part"
    have = part.stat().st_size if part.exists() else 0
    data = await request.body()
    if len(data) > CHUNK_MAX:
        raise HTTPException(status_code=413, detail="Morceau trop gros")
    if offset + len(data) <= have:             # deja recu (nouvel essai apres une coupure)
        return {"received": have}
    if offset != have:
        raise HTTPException(status_code=409, detail=f"received={have}")
    with part.open("ab") as f:
        f.write(data)
    r.size_bytes = have + len(data)
    await db.commit()
    return {"received": r.size_bytes}


class DoneIn(BaseModel):
    duration_seconds: int | None = None
    failed: bool = False


@router.post("/app/{session_id}/recordings/{recording_id}/done")
async def app_recording_done(session_id: uuid.UUID, recording_id: uuid.UUID, code: str, payload: DoneIn, request: Request,
                             db: AsyncSession = Depends(get_db)):
    r = await _app_recording(request, db, session_id, code, recording_id)
    part = REC_DIR / f"{r.id}.part"
    if payload.failed or not part.exists() or part.stat().st_size == 0:
        r.status = "echec"
        part.unlink(missing_ok=True)
    else:
        part.rename(REC_DIR / f"{r.id}.mp4")
        r.status = "pret"
    r.duration_seconds, r.ended_at = payload.duration_seconds, _now()
    await db.commit()
    return _rec_out(r)
