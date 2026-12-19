"""API de l'app mobile (TASK-064) : déplacements et points GPS, reçus (lecture Zéko), dépenses des employés,
administration (retrait, remboursement, exports, taux ARC, bonus, catégories, adresse du bureau)."""
from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import get_current_user, get_current_user_media
from app.core import mobile_expenses as svc
from app.core import mobile_perms as perms
from app.core.database import get_db
from app.core.mobile_receipts import STORAGE
from app.models.company import Company
from app.models.mobile import (EmployeeExpense, EmployeeExpenseCategory, EmployeeExpenseLog, KmBonus, KmRateCra,
                               MobileTrip, MobileTripPoint)
from app.models.ticket import Ticket
from app.models.user import User

router = APIRouter()
MAX_RECEIPT_BYTES = 15 * 1024 * 1024
OFFICE_KEY = "mobile_office_address"
TOLLS_KEY = "mobile_nav_allow_tolls"       # « 1 » = la navigation peut passer par un pont/route à péage (TASK-064.6, décoché par défaut)


def _now():
    return datetime.now(timezone.utc)


def _require_admin(user: User):
    if not perms.is_admin(user):
        raise HTTPException(status_code=403, detail="Réservé à l'administrateur")


async def _names(db) -> dict:
    return {u.id: u.full_name for u in (await db.execute(select(User))).scalars().all()}


async def _labels(db, company_ids, ticket_ids) -> tuple[dict, dict]:
    cos = {c.id: c.name for c in (await db.execute(select(Company).where(Company.id.in_([c for c in company_ids if c])))).scalars().all()} if any(company_ids) else {}
    tks = {t.id: (t.number, t.title) for t in (await db.execute(select(Ticket).where(Ticket.id.in_([t for t in ticket_ids if t])))).scalars().all()} if any(ticket_ids) else {}
    return cos, tks


# ---------------------------------------------------------------- déplacements

class TripIn(BaseModel):
    client_ref: str | None = None
    kind: str = "rapide"                      # ticket | client | rapide
    company_id: uuid.UUID | None = None
    ticket_id: uuid.UUID | None = None
    started_at: datetime | None = None
    start_lat: float | None = None
    start_lon: float | None = None
    dest_label: str | None = None
    dest_unit: str | None = None          # suite / bureau / local (TASK-064.6)
    dest_lat: float | None = None
    dest_lon: float | None = None


class PointIn(BaseModel):
    t: datetime
    lat: float
    lon: float
    acc: float | None = None
    speed: float | None = None


class PointsIn(BaseModel):
    points: list[PointIn]


class StopIn(BaseModel):
    motive: str                               # ticket_client | livraison | materiel | autre
    motive_other: str | None = None
    company_id: uuid.UUID | None = None
    ticket_id: uuid.UUID | None = None
    note: str | None = None
    km_corrected: float | None = None
    ended_at: datetime | None = None
    use_personal_car: bool = False            # D34 : un employé au véhicule de compagnie a pris son auto personnelle


async def _trip(db, tid: uuid.UUID, user: User) -> MobileTrip:
    t = await db.get(MobileTrip, tid)
    if not t or not perms.can_see_owned(user, t.user_id):
        raise HTTPException(status_code=404, detail="Déplacement introuvable")
    return t


@router.post("/trips")
async def start_trip(payload: TripIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Démarre un déplacement (idempotent par client_ref : un renvoi hors-ligne ne crée pas de doublon)."""
    if payload.client_ref:
        t = (await db.execute(select(MobileTrip).where(MobileTrip.client_ref == payload.client_ref))).scalar_one_or_none()
        if t:
            if t.user_id != user.id:
                raise HTTPException(status_code=409, detail="Référence déjà utilisée")
            return {"id": str(t.id), "client_ref": t.client_ref}
    company_id = payload.company_id
    if payload.ticket_id and not company_id:
        tk = await db.get(Ticket, payload.ticket_id)
        company_id = tk.company_id if tk else None
    t = MobileTrip(user_id=user.id, client_ref=payload.client_ref, kind=payload.kind if payload.kind in ("ticket", "client", "rapide") else "rapide",
                   company_id=company_id, ticket_id=payload.ticket_id, started_at=payload.started_at or _now(),
                   start_lat=payload.start_lat, start_lon=payload.start_lon, dest_label=payload.dest_label,
                   dest_unit=payload.dest_unit, dest_lat=payload.dest_lat, dest_lon=payload.dest_lon)
    from app.core.mobile_vehicles import vehicle_of
    v = await vehicle_of(db, user.id)
    if v:                                       # véhicule de compagnie (D34) : registre du véhicule, pas de dépense
        t.vehicle_id = v.id
    db.add(t)
    await db.flush()
    svc.log(db, user.id, "deplacement_demarre", trip_id=t.id, type=t.kind, vehicule=v.name if v else None)
    await db.commit()
    return {"id": str(t.id), "client_ref": t.client_ref}


@router.post("/trips/{tid}/points")
async def add_points(tid: uuid.UUID, payload: PointsIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Lot de points GPS (doublons ignorés : même déplacement, même heure)."""
    t = await _trip(db, tid, user)
    if t.user_id != user.id:
        raise HTTPException(status_code=403, detail="Seul l'employé du déplacement envoie ses points")
    rows = [{"trip_id": t.id, "recorded_at": p.t, "lat": p.lat, "lon": p.lon, "accuracy": p.acc, "speed": p.speed}
            for p in payload.points[:2000] if -90 <= p.lat <= 90 and -180 <= p.lon <= 180]
    if rows:
        await db.execute(pg_insert(MobileTripPoint).values(rows).on_conflict_do_nothing(constraint="uq_trip_point_time"))
        if t.start_lat is None:
            first = min(rows, key=lambda r: r["recorded_at"])
            t.start_lat, t.start_lon = first["lat"], first["lon"]
        await db.commit()
    return {"ok": True, "received": len(rows)}


@router.get("/trips/current")
async def current_trip(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    t = (await db.execute(select(MobileTrip).where(MobileTrip.user_id == user.id, MobileTrip.status == "en_cours")
                          .order_by(MobileTrip.started_at.desc()).limit(1))).scalar_one_or_none()
    if not t:
        return None
    k = await svc.trip_km(db, t)
    return {"id": str(t.id), "client_ref": t.client_ref, "started_at": t.started_at.isoformat(), "km": k["km"], "kind": t.kind,
            "company_id": str(t.company_id) if t.company_id else None, "ticket_id": str(t.ticket_id) if t.ticket_id else None,
            "dest_label": t.dest_label, "dest_unit": t.dest_unit, "dest_lat": t.dest_lat, "dest_lon": t.dest_lon,
            "start_lat": t.start_lat, "start_lon": t.start_lon}


@router.get("/trips/{tid}/preview")
async def preview_trip(tid: uuid.UUID, km_corrected: float | None = None, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Km et montant avant de confirmer l'arrêt."""
    t = await _trip(db, tid, user)
    k = await svc.trip_km(db, t)
    km = km_corrected if km_corrected is not None else k["km"]
    from app.core import clock
    d = t.started_at.astimezone(clock.business_tz()).date()
    vehicle = None
    if t.vehicle_id:                            # D34 : registre du véhicule ; le montant ne sert que si « mon auto personnelle »
        from app.models.mobile import CompanyVehicle
        v = await db.get(CompanyVehicle, t.vehicle_id)
        vehicle = {"id": str(v.id), "name": v.name, "plate": v.plate} if v else None
    try:
        amt = await svc.preview_amount(db, t.user_id, d, km)
    except Exception as ex:   # noqa: BLE001 -- aucun taux ARC entré
        if not vehicle:
            raise HTTPException(status_code=400, detail=str(ex))
        amt = {}
    return {**k, **amt, "km_gps": k["km"], "vehicle": vehicle}


@router.post("/trips/{tid}/stop")
async def stop_trip(tid: uuid.UUID, payload: StopIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Arrête le déplacement : motif, lien client/ticket (aussi après coup), note, km corrigé ; crée la dépense de km."""
    t = await _trip(db, tid, user)
    if t.user_id != user.id and not perms.is_admin(user):
        raise HTTPException(status_code=403, detail="Pas ton déplacement")
    if t.status != "en_cours":
        e = (await db.execute(select(EmployeeExpense).where(EmployeeExpense.trip_id == t.id))).scalar_one_or_none()
        return {"ok": True, "expense_id": str(e.id) if e else None, "trip_id": str(t.id), "already": True}
    if payload.motive not in svc.MOTIVES:
        raise HTTPException(status_code=400, detail="Motif inconnu")
    if payload.motive == "autre" and not (payload.motive_other or "").strip():
        raise HTTPException(status_code=400, detail="Précise le motif « Autre »")
    if payload.km_corrected is not None and payload.km_corrected < 0:
        raise HTTPException(status_code=400, detail="Km invalide")
    k = await svc.trip_km(db, t)
    t.status, t.ended_at = "termine", payload.ended_at or _now()
    t.motive, t.motive_other, t.note = payload.motive, (payload.motive_other or "").strip() or None, (payload.note or "").strip() or None
    if payload.ticket_id:
        tk = await db.get(Ticket, payload.ticket_id)
        t.ticket_id = payload.ticket_id
        t.company_id = payload.company_id or (tk.company_id if tk else t.company_id)
    elif payload.company_id:
        t.company_id = payload.company_id
    t.gps_km, t.estimated_km, t.gaps = k["km"], k["km_estimes"], k["trous"]
    if t.vehicle_id and payload.use_personal_car:
        svc.log(db, user.id, "auto_personnelle", trip_id=t.id)
        t.vehicle_id = None
    if t.vehicle_id:                            # D34 : ligne du registre du véhicule, aucune dépense
        from app.models.mobile import CompanyVehicle
        t.km_corrected = round(float(payload.km_corrected), 2) if payload.km_corrected is not None else None
        v = await db.get(CompanyVehicle, t.vehicle_id)
        svc.log(db, user.id, "deplacement_arrete", trip_id=t.id, km_gps=k["km"], km_estimes=k["km_estimes"],
                km_corrige=payload.km_corrected, motif=payload.motive, vehicule=v.name if v else None)
        await db.commit()
        from app.core.mobile_vehicles import trip_km
        return {"ok": True, "expense_id": None, "trip_id": str(t.id), "vehicle": v.name if v else None, "km": trip_km(t)}
    try:
        e = await svc.create_km_expense(db, t, k["km"], payload.km_corrected, user.id)
    except Exception as ex:   # noqa: BLE001 -- aucun taux ARC
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(ex))
    svc.log(db, user.id, "deplacement_arrete", trip_id=t.id, expense_id=e.id, km_gps=k["km"], km_estimes=k["km_estimes"],
            km_corrige=payload.km_corrected, motif=payload.motive)
    await db.commit()
    return {"ok": True, "expense_id": str(e.id), "amount": float(e.amount), "km": svc.effective_km(e)}


@router.get("/trips/{tid}")
async def trip_detail(tid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Tracé détaillé : l'employé lui-même et l'administrateur seulement (Loi 25)."""
    t = await _trip(db, tid, user)
    pts = (await db.execute(select(MobileTripPoint).where(MobileTripPoint.trip_id == t.id).order_by(MobileTripPoint.recorded_at))).scalars().all()
    cos, tks = await _labels(db, [t.company_id], [t.ticket_id])
    return {"id": str(t.id), "user": (await _names(db)).get(t.user_id), "status": t.status, "kind": t.kind,
            "started_at": t.started_at.isoformat(), "ended_at": t.ended_at.isoformat() if t.ended_at else None,
            "motive": svc.MOTIVES.get(t.motive or "", None), "motive_other": t.motive_other, "note": t.note,
            "company": cos.get(t.company_id), "ticket": (tks.get(t.ticket_id) or (None, None))[1],
            "dest_label": t.dest_label, "gps_km": t.gps_km, "estimated_km": t.estimated_km, "gaps": t.gaps,
            "points": [[p.lat, p.lon] for p in pts]}


# ---------------------------------------------------------------- reçus

@router.post("/receipts")
async def upload_receipt(file: UploadFile = File(...), client_ref: str | None = Form(None),
                         db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Photo (ou PDF) du reçu : gardée sur le serveur (hors dossier public, 6 ans), lue par Zéko en tâche de fond."""
    if client_ref:
        e = (await db.execute(select(EmployeeExpense).where(EmployeeExpense.client_ref == client_ref))).scalar_one_or_none()
        if e:
            return _expense_out(e, {}, {}, {})
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Fichier vide")
    if len(data) > MAX_RECEIPT_BYTES:
        raise HTTPException(status_code=400, detail="Plus de 15 Mo")
    mime = file.content_type or "application/octet-stream"
    if not (mime.startswith("image/") or mime == "application/pdf"):
        raise HTTPException(status_code=400, detail="Image ou PDF seulement")
    ext = {"application/pdf": ".pdf", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}.get(mime, ".jpg")
    from app.core import clock
    today = clock.today()
    folder = STORAGE / str(user.id) / f"{today:%Y}"
    folder.mkdir(parents=True, exist_ok=True)
    eid = uuid.uuid4()
    path = folder / f"{eid}{ext}"
    path.write_bytes(data)
    e = EmployeeExpense(id=eid, user_id=user.id, kind="recu", status="active", expense_date=today, amount=Decimal("0"),
                        receipt_path=str(path), receipt_mime=mime, read_status="a_lire", confirmed=False, client_ref=client_ref)
    db.add(e)
    await db.flush()
    svc.log(db, user.id, "recu_depose", expense_id=e.id, fichier=file.filename)
    await db.commit()
    return _expense_out(e, {}, {}, {})


@router.post("/receipts/{eid}/reread")
async def reread_receipt(eid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    e = await _expense(db, eid, user)
    if e.kind != "recu" or not e.receipt_path:
        raise HTTPException(status_code=400, detail="Pas un reçu")
    e.read_status, e.read_error = "a_lire", None
    await db.commit()
    return {"ok": True}


@router.get("/expenses/{eid}/file")
async def receipt_file(eid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user_media)):
    e = await _expense(db, eid, user)
    if not e.receipt_path or not Path(e.receipt_path).exists():
        raise HTTPException(status_code=404, detail="Photo introuvable")
    return FileResponse(e.receipt_path, media_type=e.receipt_mime or "application/octet-stream")


# ---------------------------------------------------------------- dépenses

async def _expense(db, eid: uuid.UUID, user: User) -> EmployeeExpense:
    e = await db.get(EmployeeExpense, eid)
    if not e or not perms.can_see_owned(user, e.user_id):
        raise HTTPException(status_code=404, detail="Dépense introuvable")
    return e


def _f(v):
    return float(v) if v is not None else None


def _expense_out(e: EmployeeExpense, names: dict, cos: dict, tks: dict) -> dict:
    tk = tks.get(e.ticket_id)
    return {"id": str(e.id), "user_id": str(e.user_id), "user": names.get(e.user_id), "kind": e.kind, "status": e.status,
            "date": e.expense_date.isoformat(), "amount": _f(e.amount), "reimbursable": e.reimbursable, "note": e.note,
            "company_id": str(e.company_id) if e.company_id else None, "company": cos.get(e.company_id),
            "ticket_id": str(e.ticket_id) if e.ticket_id else None, "ticket": f"{tk[0]} {tk[1]}" if tk else None,
            "trip_id": str(e.trip_id) if e.trip_id else None,
            "km_gps": e.km_gps, "km_corrected": e.km_corrected, "km": svc.effective_km(e) if e.kind == "km" else None,
            "km_tier1": e.km_tier1, "km_tier2": e.km_tier2, "rate_year": e.rate_year,
            "rate_cra_tier1": _f(e.rate_cra_tier1), "rate_cra_tier2": _f(e.rate_cra_tier2), "rate_bonus": _f(e.rate_bonus),
            "rate_total_tier1": _f(e.rate_total_tier1), "rate_total_tier2": _f(e.rate_total_tier2), "rate_to_confirm": e.rate_to_confirm,
            "category_id": str(e.category_id) if e.category_id else None, "category": e.category.name if e.category else None,
            "vendor": e.vendor, "subtotal": _f(e.subtotal), "tps": _f(e.tps), "tvq": _f(e.tvq),
            "has_file": bool(e.receipt_path), "receipt_mime": e.receipt_mime, "read_status": e.read_status, "read_result": e.read_result, "read_error": e.read_error,
            "confirmed": e.confirmed, "removed_reason": e.removed_reason, "removed_at": e.removed_at.isoformat() if e.removed_at else None,
            "reimbursed_at": e.reimbursed_at.isoformat() if e.reimbursed_at else None}


@router.get("/expenses")
async def list_expenses(start: date | None = None, end: date | None = None, user_id: uuid.UUID | None = None, all_users: bool = False,
                        pending: bool = False,
                        db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Les siennes ; l'administrateur peut demander un employé (user_id) ou tous (all_users)."""
    stmt = select(EmployeeExpense)
    if perms.is_admin(user) and all_users:
        pass
    elif perms.is_admin(user) and user_id:
        stmt = stmt.where(EmployeeExpense.user_id == user_id)
    else:
        stmt = stmt.where(EmployeeExpense.user_id == user.id)
    if start:
        stmt = stmt.where(EmployeeExpense.expense_date >= start)
    if end:
        stmt = stmt.where(EmployeeExpense.expense_date <= end)
    if pending:                                  # TASK-064.2 : Mes dépenses = seulement ce qui n'est pas encore remboursé
        stmt = stmt.where(EmployeeExpense.status == "active")
    rows = (await db.execute(stmt.order_by(EmployeeExpense.expense_date.desc(), EmployeeExpense.created_at.desc()).limit(2000))).scalars().all()
    names = await _names(db)
    cos, tks = await _labels(db, [e.company_id for e in rows], [e.ticket_id for e in rows])
    active = [e for e in rows if e.status != "retiree" and (e.kind == "km" or e.confirmed)]
    totals = {
        "km": round(sum(svc.effective_km(e) for e in active if e.kind == "km"), 1),
        "km_amount": float(sum((e.amount or 0) for e in active if e.kind == "km")),
        "receipts_amount": float(sum((e.amount or 0) for e in active if e.kind == "recu")),
        "to_reimburse": float(sum((e.amount or 0) for e in active if e.status == "active" and e.reimbursable)),
        "reimbursed": float(sum((e.amount or 0) for e in active if e.status == "remboursee" and e.reimbursable)),
        "receipts_owed": float(sum((e.amount or 0) for e in active if e.kind == "recu" and e.status == "active" and e.reimbursable)),
    }
    out = {"items": [_expense_out(e, names, cos, tks) for e in rows], "totals": totals}
    if not (perms.is_admin(user) and all_users):
        # 2026-12-16 (Philippe : « mes dépenses totales ») : tout ce qu'on lui doit, toutes périodes (app + avant l'app),
        # le même calcul que sa fiche dans l'ERP
        from app.core.employee_reimbursements import last_reimbursement, owed
        uid = user_id if perms.is_admin(user) and user_id else user.id
        out["owed"] = await owed(db, uid)
        last = await last_reimbursement(db, uid)
        out["last_reimbursed"] = last.isoformat() if last else None
    return out


@router.get("/expenses/{eid}")
async def get_expense(eid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    e = await _expense(db, eid, user)
    cos, tks = await _labels(db, [e.company_id], [e.ticket_id])
    out = _expense_out(e, await _names(db), cos, tks)
    if perms.is_admin(user):
        names = await _names(db)
        out["log"] = [{"at": l.created_at.isoformat(), "user": names.get(l.user_id), "action": l.action, "details": l.details}
                      for l in (await db.execute(select(EmployeeExpenseLog).where(EmployeeExpenseLog.expense_id == e.id)
                                                 .order_by(EmployeeExpenseLog.created_at))).scalars().all()]
    return out


class ExpenseUpdate(BaseModel):
    expense_date: date | None = None
    vendor: str | None = None
    subtotal: float | None = None
    tps: float | None = None
    tvq: float | None = None
    amount: float | None = None
    category_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    ticket_id: uuid.UUID | None = None
    note: str | None = None
    reimbursable: bool | None = None
    confirmed: bool | None = None
    km_corrected: float | None = None
    clear_km_correction: bool = False


@router.put("/expenses/{eid}")
async def update_expense(eid: uuid.UUID, payload: ExpenseUpdate, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Vérification d'un reçu, lien client/ticket après coup, correction des km (le km GPS reste gardé)."""
    e = await _expense(db, eid, user)
    if not perms.can_edit_expense(user, e.user_id, e.status):
        raise HTTPException(status_code=403, detail="Cette dépense ne peut plus être modifiée (remboursée ou retirée)")
    upd = payload.model_dump(exclude_unset=True)
    before = {k: getattr(e, k, None) for k in upd if k not in ("clear_km_correction",)}
    old_year = e.expense_date.year
    if upd.get("expense_date"):
        e.expense_date = upd["expense_date"]
    for k in ("vendor", "note"):
        if k in upd:
            setattr(e, k, (upd[k] or "").strip() or None)
    for k in ("subtotal", "tps", "tvq"):
        if k in upd:
            setattr(e, k, Decimal(str(upd[k])).quantize(Decimal("0.01")) if upd[k] is not None else None)
    if "amount" in upd and e.kind == "recu" and upd["amount"] is not None:
        e.amount = Decimal(str(upd["amount"])).quantize(Decimal("0.01"))
    for k in ("category_id", "company_id", "ticket_id"):
        if k in upd:
            setattr(e, k, upd[k])
    if "category_id" in upd and e.kind == "recu":   # D34 : Essence = véhicule de compagnie seulement, reliée au véhicule
        cat = await db.get(EmployeeExpenseCategory, e.category_id) if e.category_id else None
        if cat and cat.company_vehicle_only:
            from app.core.mobile_vehicles import vehicle_of
            v = await vehicle_of(db, e.user_id)
            if not v:
                raise HTTPException(status_code=400, detail=f"« {cat.name} » est réservée aux employés qui ont un véhicule de compagnie "
                                                            "(l'essence de l'auto personnelle est déjà dans le taux au km)")
            e.vehicle_id = v.id
        else:
            e.vehicle_id = None
    if e.ticket_id and "ticket_id" in upd and not upd.get("company_id"):
        tk = await db.get(Ticket, e.ticket_id)
        e.company_id = tk.company_id if tk else e.company_id
    if "reimbursable" in upd and upd["reimbursable"] is not None and e.kind == "recu":
        e.reimbursable = upd["reimbursable"]
    if upd.get("confirmed") and e.kind == "recu":
        if not e.amount or e.amount <= 0:
            raise HTTPException(status_code=400, detail="Entre le total du reçu")
        e.confirmed = True
        if e.read_status in ("a_lire", "lecture"):
            e.read_status = "manuel"          # enregistré avant la fin de la lecture : la lecture ne touchera plus aux champs
    recompute = "expense_date" in upd
    if e.kind == "km":
        if payload.clear_km_correction:
            e.km_corrected, recompute = None, True
        elif "km_corrected" in upd and upd["km_corrected"] is not None:
            if upd["km_corrected"] < 0:
                raise HTTPException(status_code=400, detail="Km invalide")
            e.km_corrected, recompute = round(float(upd["km_corrected"]), 2), True
        if e.trip_id and ("company_id" in upd or "ticket_id" in upd or "note" in upd):
            t = await db.get(MobileTrip, e.trip_id)
            if t:
                t.company_id, t.ticket_id, t.note = e.company_id, e.ticket_id, e.note
    svc.log(db, user.id, "correction_km" if "km_corrected" in upd or payload.clear_km_correction else "modification",
            expense_id=e.id, avant={k: (str(v) if v is not None else None) for k, v in before.items()},
            apres={k: (str(v) if v is not None else None) for k, v in upd.items()})
    await db.flush()
    if e.kind == "km" and recompute:
        await svc.recompute_user_year(db, e.user_id, e.expense_date.year, user.id)
        if old_year != e.expense_date.year:
            await svc.recompute_user_year(db, e.user_id, old_year, user.id)
    await db.commit()
    await db.refresh(e)
    return await get_expense(e.id, db, user)


# ---------------------------------------------------------------- administration

class RemoveIn(BaseModel):
    reason: str


@router.post("/admin/expenses/{eid}/remove")
async def remove_expense(eid: uuid.UUID, payload: RemoveIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Retrait (statut, jamais une suppression), raison obligatoire ; l'employé voit qu'elle est retirée et pourquoi."""
    _require_admin(user)
    e = await _expense(db, eid, user)
    if not payload.reason.strip():
        raise HTTPException(status_code=400, detail="La raison est obligatoire")
    if e.status != "active":
        raise HTTPException(status_code=400, detail="Seule une dépense active peut être retirée")
    e.status, e.removed_reason, e.removed_at, e.removed_by = "retiree", payload.reason.strip(), _now(), user.id
    svc.log(db, user.id, "retrait", expense_id=e.id, raison=e.removed_reason)
    await db.flush()
    if e.kind == "km":
        await svc.recompute_user_year(db, e.user_id, e.expense_date.year, user.id)
    await db.commit()
    return {"ok": True}


@router.post("/admin/expenses/{eid}/restore")
async def restore_expense(eid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    e = await _expense(db, eid, user)
    if e.status != "retiree":
        raise HTTPException(status_code=400, detail="Cette dépense n'est pas retirée")
    svc.log(db, user.id, "annulation_retrait", expense_id=e.id, raison_retiree=e.removed_reason)
    e.status, e.removed_reason, e.removed_at, e.removed_by = "active", None, None, None
    await db.flush()
    if e.kind == "km":
        await svc.recompute_user_year(db, e.user_id, e.expense_date.year, user.id)
    await db.commit()
    return {"ok": True}


@router.delete("/admin/expenses/{eid}")
async def delete_expense(eid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Suppression définitive (Philippe 2026-12-11 : « nettoyer dans mon dossier administrateur ») : seulement une dépense
    déjà RETIRÉE (donc jamais remboursée ni écrite dans les livres). Efface aussi son déplacement et ses points GPS, et la
    photo d'un reçu. Une ligne reste au journal, sans lien (le journal de la dépense part avec elle)."""
    _require_admin(user)
    e = await _expense(db, eid, user)
    if e.status != "retiree":
        raise HTTPException(status_code=400, detail="Retire d'abord la dépense : seule une dépense retirée peut être supprimée")
    trip = await db.get(MobileTrip, e.trip_id) if e.trip_id else None
    names = await _names(db)
    svc.log(db, user.id, "suppression", employe=names.get(e.user_id), genre=e.kind, date=e.expense_date, montant=e.amount,
            km=e.km_corrected if e.km_corrected is not None else e.km_gps, raison_retiree=e.removed_reason,
            depart=trip.started_at if trip else None)
    photo = STORAGE / e.receipt_path if e.receipt_path else None
    await db.delete(e)
    if trip:
        await db.delete(trip)
    await db.commit()
    if photo:
        try:
            if photo.resolve().is_relative_to(STORAGE.resolve()):
                photo.unlink(missing_ok=True)
        except OSError:
            pass
    return {"ok": True}


class ReimburseIn(BaseModel):
    user_id: uuid.UUID
    start: date
    end: date


@router.post("/admin/reimburse")
async def reimburse(payload: ReimburseIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    try:
        res = await svc.reimburse(db, payload.user_id, payload.start, payload.end, user.id)
    except ValueError as ex:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(ex))
    await db.commit()
    return res


# ------------------------------------------------------------------ véhicules de compagnie (D34)

def _vehicle_out(v, names=None) -> dict:
    return {"id": str(v.id), "name": v.name, "plate": v.plate, "is_active": v.is_active,
            "assigned_user_id": str(v.assigned_user_id) if v.assigned_user_id else None,
            "assigned_user": (names or {}).get(v.assigned_user_id)}


@router.get("/vehicle")
async def my_vehicle(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Mon véhicule de compagnie : ce mois-ci (km d'affaires, essence), derniers relevés, déplacements du mois."""
    from app.core import clock
    from app.core import mobile_vehicles as mv
    from app.models.mobile import MobileTrip, VehicleOdometer
    v = await mv.vehicle_of(db, user.id)
    if not v:
        return {"vehicle": None}
    t = clock.today()
    readings = (await db.execute(select(VehicleOdometer).where(VehicleOdometer.vehicle_id == v.id)
                                 .order_by(VehicleOdometer.reading_date.desc()).limit(12))).scalars().all()
    _s, _e, dt0, dt1 = mv._month_bounds(t.year, t.month)
    trips = (await db.execute(select(MobileTrip).where(MobileTrip.vehicle_id == v.id, MobileTrip.status == "termine",
                                                       MobileTrip.started_at >= dt0).order_by(MobileTrip.started_at.desc()))).scalars().all()
    cos, tks = await _labels(db, [x.company_id for x in trips], [x.ticket_id for x in trips])
    return {"vehicle": _vehicle_out(v), "odometer_due": await mv.odometer_due(db, v),
            "month": await mv.month_summary(db, v.id, t.year, t.month),
            "readings": [{"date": r.reading_date.isoformat(), "km": r.km, "note": r.note} for r in readings],
            "trips": [{"id": str(x.id), "at": x.started_at.isoformat(), "km": mv.trip_km(x), "motive": svc.MOTIVES.get(x.motive or "", None),
                       "company": cos.get(x.company_id), "ticket": (tks.get(x.ticket_id) or (None, None))[1]} for x in trips]}


class OdometerIn(BaseModel):
    km: int
    reading_date: date | None = None
    note: str | None = None


@router.post("/vehicle/odometer")
async def add_odometer(payload: OdometerIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Relevé de l'odomètre (début du mois). Jamais plus bas qu'un relevé plus ancien ; un relevé du même jour le remplace."""
    from app.core import clock
    from app.core.mobile_vehicles import vehicle_of
    from app.models.mobile import VehicleOdometer
    v = await vehicle_of(db, user.id)
    if not v:
        raise HTTPException(status_code=400, detail="Aucun véhicule de compagnie ne t'est confié")
    d = payload.reading_date or clock.today()
    if payload.km < 0 or payload.km > 2_000_000:
        raise HTTPException(status_code=400, detail="Odomètre invalide")
    before = (await db.execute(select(VehicleOdometer).where(VehicleOdometer.vehicle_id == v.id, VehicleOdometer.reading_date < d)
                               .order_by(VehicleOdometer.reading_date.desc()).limit(1))).scalar()
    if before and payload.km < before.km:
        raise HTTPException(status_code=400, detail=f"Plus bas que le relevé du {before.reading_date.isoformat()} ({before.km} km)")
    same = (await db.execute(select(VehicleOdometer).where(VehicleOdometer.vehicle_id == v.id, VehicleOdometer.reading_date == d))).scalar()
    if same:
        svc.log(db, user.id, "odometre_corrige", vehicule=v.name, date=d, avant=same.km, apres=payload.km)
        same.km, same.note, same.user_id = payload.km, (payload.note or "").strip() or None, user.id
    else:
        db.add(VehicleOdometer(vehicle_id=v.id, user_id=user.id, reading_date=d, km=payload.km, note=(payload.note or "").strip() or None))
        svc.log(db, user.id, "odometre", vehicule=v.name, date=d, km=payload.km)
    await db.commit()
    return {"ok": True}


@router.get("/admin/vehicles")
async def admin_vehicles(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Véhicules de compagnie ; pour chacun : ce mois-ci, le mois passé, déplacement en cours (tracé)."""
    _require_admin(user)
    from app.core import clock
    from app.core import mobile_vehicles as mv
    from app.models.mobile import CompanyVehicle
    names = await _names(db)
    t = clock.today()
    py, pm = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
    out = []
    for v in (await db.execute(select(CompanyVehicle).order_by(CompanyVehicle.is_active.desc(), CompanyVehicle.name))).scalars().all():
        ot = await mv.open_trip(db, v.id)
        out.append({**_vehicle_out(v, names), "this_month": await mv.month_summary(db, v.id, t.year, t.month),
                    "last_month": await mv.month_summary(db, v.id, py, pm), "odometer_due": await mv.odometer_due(db, v),
                    "open_trip": {"id": str(ot.id), "since": ot.started_at.isoformat()} if ot else None})
    return out


class VehicleIn(BaseModel):
    name: str
    plate: str | None = None
    assigned_user_id: uuid.UUID | None = None
    is_active: bool = True


async def _check_assign(db, uid, vid=None):
    if not uid:
        return
    from app.models.mobile import CompanyVehicle
    if not await db.get(User, uid):
        raise HTTPException(status_code=404, detail="Employé introuvable")
    other = (await db.execute(select(CompanyVehicle).where(CompanyVehicle.assigned_user_id == uid, CompanyVehicle.id != vid))).scalar()
    if other:
        raise HTTPException(status_code=409, detail=f"Cet employé a déjà « {other.name} »")


@router.post("/admin/vehicles")
async def create_vehicle(payload: VehicleIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    from app.models.mobile import CompanyVehicle
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Nom requis")
    await _check_assign(db, payload.assigned_user_id)
    v = CompanyVehicle(name=payload.name.strip(), plate=(payload.plate or "").strip().upper() or None,
                       assigned_user_id=payload.assigned_user_id, is_active=payload.is_active)
    db.add(v)
    svc.log(db, user.id, "vehicule_ajoute", vehicule=v.name, employe=str(payload.assigned_user_id) if payload.assigned_user_id else None)
    await db.commit()
    return {"id": str(v.id)}


@router.put("/admin/vehicles/{vid}")
async def update_vehicle(vid: uuid.UUID, payload: VehicleIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Renommer, plaque, confier à un employé (ou à personne), désactiver (jamais supprimer : le registre y renvoie)."""
    _require_admin(user)
    from app.models.mobile import CompanyVehicle
    v = await db.get(CompanyVehicle, vid)
    if not v:
        raise HTTPException(status_code=404, detail="Véhicule introuvable")
    await _check_assign(db, payload.assigned_user_id, v.id)
    if payload.assigned_user_id != v.assigned_user_id:
        svc.log(db, user.id, "vehicule_confie", vehicule=v.name, avant=str(v.assigned_user_id) if v.assigned_user_id else None,
                apres=str(payload.assigned_user_id) if payload.assigned_user_id else None)
    v.name, v.plate = payload.name.strip() or v.name, (payload.plate or "").strip().upper() or None
    v.assigned_user_id, v.is_active = payload.assigned_user_id, payload.is_active
    await db.commit()
    return {"ok": True}


@router.get("/admin/vehicles/{vid}/report")
async def vehicle_report(vid: uuid.UUID, year: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Les 12 mois de l'année : km totaux (odomètre), d'affaires (registre), personnels, essence."""
    _require_admin(user)
    from app.core import mobile_vehicles as mv
    from app.models.mobile import CompanyVehicle
    v = await db.get(CompanyVehicle, vid)
    if not v:
        raise HTTPException(status_code=404, detail="Véhicule introuvable")
    months = [await mv.month_summary(db, v.id, year, m) for m in range(1, 13)]
    tot = lambda k: round(sum(x[k] or 0 for x in months), 1)
    return {"vehicle": _vehicle_out(v, await _names(db)), "year": year, "months": months,
            "totals": {"business_km": tot("business_km"), "personal_km": tot("personal_km"), "gas": tot("gas")}}


@router.get("/admin/employees")
async def admin_employees(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    return [{"id": str(u.id), "full_name": u.full_name, "role": u.role.value}
            for u in (await db.execute(select(User).where(User.is_active.is_(True)).order_by(User.full_name))).scalars().all()]


@router.get("/admin/log")
async def admin_log(limit: int = 200, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    names = await _names(db)
    return [{"at": l.created_at.isoformat(), "user": names.get(l.user_id), "action": l.action, "details": l.details,
             "expense_id": str(l.expense_id) if l.expense_id else None, "trip_id": str(l.trip_id) if l.trip_id else None}
            for l in (await db.execute(select(EmployeeExpenseLog).order_by(EmployeeExpenseLog.created_at.desc()).limit(min(limit, 1000)))).scalars().all()]


async def _export_rows(db, kind: str, user_id, start, end, current: User):
    if not perms.is_admin(current):
        user_id = current.id
    stmt = select(EmployeeExpense).where(EmployeeExpense.kind == kind, EmployeeExpense.status != "retiree")
    if user_id:
        stmt = stmt.where(EmployeeExpense.user_id == user_id)
    if start:
        stmt = stmt.where(EmployeeExpense.expense_date >= start)
    if end:
        stmt = stmt.where(EmployeeExpense.expense_date <= end)
    if kind == "recu":
        stmt = stmt.where(EmployeeExpense.confirmed.is_(True))
    rows = (await db.execute(stmt.order_by(EmployeeExpense.user_id, EmployeeExpense.expense_date))).scalars().all()
    trips = {t.id: t for t in (await db.execute(select(MobileTrip).where(MobileTrip.id.in_([e.trip_id for e in rows if e.trip_id])))).scalars().all()} if rows else {}
    cos, tks = await _labels(db, [e.company_id for e in rows], [e.ticket_id for e in rows])
    return rows, trips, cos, tks, await _names(db)


def _km_table(rows, trips, cos, tks, names):
    head = ["Employé", "Date", "Départ", "Destination", "Motif", "Client", "Ticket", "Km GPS", "Km corrigé", "Km retenus",
            "Taux palier 1 ($/km)", "Taux palier 2 ($/km)", "Dont bonus ($/km)", "Montant ($)", "Statut", "Taux à confirmer"]
    out = []
    for e in rows:
        t = trips.get(e.trip_id)
        motive = svc.MOTIVES.get(t.motive, "") if t and t.motive else ""
        if t and t.motive == "autre" and t.motive_other:
            motive = f"Autre : {t.motive_other}"
        start = t.start_label or (f"{t.start_lat:.5f}, {t.start_lon:.5f}" if t and t.start_lat is not None else "") if t else ""
        tk = tks.get(e.ticket_id)
        out.append([names.get(e.user_id, ""), e.expense_date.isoformat(), start, (t.dest_label or "") if t else "", motive,
                    cos.get(e.company_id, ""), f"{tk[0]} {tk[1]}" if tk else "", f"{e.km_gps or 0:.1f}",
                    f"{e.km_corrected:.1f}" if e.km_corrected is not None else "", f"{svc.effective_km(e):.1f}",
                    f"{e.rate_total_tier1 or 0:.4f}", f"{e.rate_total_tier2 or 0:.4f}", f"{e.rate_bonus or 0:.4f}",
                    f"{e.amount or 0:.2f}", {"active": "Active", "remboursee": "Remboursée"}.get(e.status, e.status),
                    "oui" if e.rate_to_confirm else ""])
    return head, out


def _receipt_table(rows, cos, tks, names, base_url: str):
    head = ["Employé", "Date", "Fournisseur", "Catégorie", "Sous-total ($)", "TPS ($)", "TVQ ($)", "Total ($)", "Payé par",
            "Client", "Ticket", "Note", "Statut", "Photo"]
    out = []
    for e in rows:
        tk = tks.get(e.ticket_id)
        out.append([names.get(e.user_id, ""), e.expense_date.isoformat(), e.vendor or "", e.category.name if e.category else "",
                    f"{e.subtotal or 0:.2f}", f"{e.tps or 0:.2f}", f"{e.tvq or 0:.2f}", f"{e.amount or 0:.2f}",
                    "Employé (à rembourser)" if e.reimbursable else "Carte de l'entreprise", cos.get(e.company_id, ""),
                    f"{tk[0]} {tk[1]}" if tk else "", e.note or "", {"active": "Active", "remboursee": "Remboursée"}.get(e.status, e.status),
                    f"{base_url}/api/v1/mobile/expenses/{e.id}/file" if e.receipt_path else ""])
    return head, out


@router.get("/export/{kind}.{fmt}")
async def export(kind: str, fmt: str, user_id: uuid.UUID | None = None, start: date | None = None, end: date | None = None,
                 db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user_media)):
    """kind : kilometrage | recus ; fmt : csv | pdf. Registre de kilométrage (ARC / Revenu Québec) ou liste des reçus
    (TPS et TVQ séparées, liens vers les photos)."""
    from app.core.config import settings
    if kind not in ("kilometrage", "recus") or fmt not in ("csv", "pdf"):
        raise HTTPException(status_code=404, detail="Export inconnu")
    rows, trips, cos, tks, names = await _export_rows(db, "km" if kind == "kilometrage" else "recu", user_id, start, end, user)
    if kind == "kilometrage":
        head, data = _km_table(rows, trips, cos, tks, names)
        title = "Registre de kilométrage"
        total = f"Total : {sum(svc.effective_km(e) for e in rows):.1f} km — {sum((e.amount or 0) for e in rows):.2f} $"
    else:
        head, data = _receipt_table(rows, cos, tks, names, settings.PUBLIC_BASE_URL.rstrip("/"))
        title = "Liste des reçus"
        total = (f"Total : {sum((e.amount or 0) for e in rows):.2f} $ — TPS {sum((e.tps or 0) for e in rows):.2f} $ — "
                 f"TVQ {sum((e.tvq or 0) for e in rows):.2f} $")
    who = names.get(user_id, "Tous les employés") if user_id else ("Tous les employés" if perms.is_admin(user) else user.full_name)
    period = f"{start or '…'} au {end or '…'}"
    fname = f"{kind}_{(who or '').replace(' ', '_')}_{start or ''}_{end or ''}".strip("_")
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow([f"{title} — {who} — {period}"])
        w.writerow(head)
        w.writerows(data)
        w.writerow([total])
        return Response(content="﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'})
    import html as h
    rows_html = "".join("<tr>" + "".join(f"<td>{h.escape(str(c))}</td>" for c in r) + "</tr>" for r in data)
    doc = f"""<html><head><meta charset="utf-8"><style>
      @page {{ size: letter landscape; margin: 12mm; }}
      body {{ font-family: sans-serif; font-size: 8pt; }} h1 {{ font-size: 13pt; margin: 0 0 4px; }}
      table {{ border-collapse: collapse; width: 100%; }} th, td {{ border: 1px solid #bbb; padding: 3px 4px; text-align: left; vertical-align: top; }}
      th {{ background: #eef3fa; }} td {{ word-break: break-word; }} .tot {{ margin-top: 6px; font-weight: bold; }}
      .note {{ color: #555; margin-top: 8px; }}</style></head><body>
      <h1>{title} — Simple IP</h1><div>{h.escape(who or '')} — période : {h.escape(period)}</div><br>
      <table><thead><tr>{''.join(f'<th>{h.escape(c)}</th>' for c in head)}</tr></thead><tbody>{rows_html}</tbody></table>
      <div class="tot">{h.escape(total)}</div>
      <div class="note">Dépenses de Simple IP (jamais refacturées au client). Pièces justificatives conservées 6 ans sur le serveur.</div>
      </body></html>"""
    from weasyprint import HTML
    import asyncio
    pdf = await asyncio.to_thread(lambda: HTML(string=doc).write_pdf())
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname}.pdf"'})


# ---------------------------------------------------------------- paramètres (administrateur)

@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Adresse du bureau (tous : bouton Retour) ; taux, bonus et catégories (lecture pour tous, écriture admin)."""
    from app.api.v1.endpoints.settings import get_setting
    from app.models.purchases import ExpenseCategory
    rates = (await db.execute(select(KmRateCra).order_by(KmRateCra.year.desc()))).scalars().all()
    bonuses = (await db.execute(select(KmBonus).order_by(KmBonus.effective_date.desc()))).scalars().all()
    cats = (await db.execute(select(EmployeeExpenseCategory).order_by(EmployeeExpenseCategory.sort_order, EmployeeExpenseCategory.name))).scalars().all()
    acc = {c.id: c.name for c in (await db.execute(select(ExpenseCategory))).scalars().all()}
    out = {"office_address": await get_setting(db, OFFICE_KEY) or "",
           "allow_tolls": (await get_setting(db, TOLLS_KEY)) == "1",
           "rates": [{"year": r.year, "rate_tier1": float(r.rate_tier1), "rate_tier2": float(r.rate_tier2), "tier1_limit_km": r.tier1_limit_km} for r in rates],
           "bonuses": [{"id": str(b.id), "effective_date": b.effective_date.isoformat(), "bonus_per_km": float(b.bonus_per_km)} for b in bonuses],
           "categories": [{"id": str(c.id), "name": c.name, "is_active": c.is_active, "sort_order": c.sort_order,
                           "company_vehicle_only": c.company_vehicle_only,
                           "accounting_category_id": str(c.accounting_category_id) if c.accounting_category_id else None,
                           "accounting_category": acc.get(c.accounting_category_id)} for c in cats],
           "tax_note": "Le bonus au-dessus du taux ARC pourrait être imposable pour l'employé — à valider avec votre comptable."}
    from app.core.mobile_cra_sync import get_state
    out["cra_sync"] = await get_state(db)          # dernière lecture automatique du taux ARC (D32)
    if perms.is_admin(user):
        out["accounting_categories"] = [{"id": str(k), "name": v} for k, v in sorted(acc.items(), key=lambda x: x[1])]
    return out


class OfficeIn(BaseModel):
    address: str


@router.put("/settings/office")
async def put_office(payload: OfficeIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    from app.models.app_settings import AppSetting
    s = await db.get(AppSetting, OFFICE_KEY)
    if s:
        s.value = payload.address.strip()
    else:
        db.add(AppSetting(key=OFFICE_KEY, value=payload.address.strip(), description="App mobile : adresse du bureau (bouton Retour)"))
    await db.commit()
    return {"ok": True}


class TollsIn(BaseModel):
    allow: bool


@router.put("/settings/tolls")
async def put_tolls(payload: TollsIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    from app.models.app_settings import AppSetting
    v = "1" if payload.allow else "0"
    s = await db.get(AppSetting, TOLLS_KEY)
    if s:
        s.value = v
    else:
        db.add(AppSetting(key=TOLLS_KEY, value=v, description="App mobile : la navigation peut passer par les ponts et routes à péage"))
    await db.commit()
    return {"ok": True}


class RateIn(BaseModel):
    year: int
    rate_tier1: float
    rate_tier2: float
    tier1_limit_km: int = 5000


@router.put("/settings/rates")
async def put_rate(payload: RateIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Taux ARC d'une année (ajout ou correction) ; recalcule les dépenses non remboursées de cette année et des suivantes
    (une année sans taux utilise celui-ci)."""
    _require_admin(user)
    if not (2000 <= payload.year <= 2100) or payload.rate_tier1 <= 0 or payload.rate_tier2 <= 0 or payload.tier1_limit_km <= 0:
        raise HTTPException(status_code=400, detail="Valeurs invalides")
    r = await db.get(KmRateCra, payload.year)
    if r:
        r.rate_tier1, r.rate_tier2, r.tier1_limit_km = Decimal(str(payload.rate_tier1)), Decimal(str(payload.rate_tier2)), payload.tier1_limit_km
    else:
        db.add(KmRateCra(year=payload.year, rate_tier1=Decimal(str(payload.rate_tier1)), rate_tier2=Decimal(str(payload.rate_tier2)),
                         tier1_limit_km=payload.tier1_limit_km))
    svc.log(db, user.id, "taux_arc", annee=payload.year, palier1=payload.rate_tier1, palier2=payload.rate_tier2, limite=payload.tier1_limit_km)
    await db.flush()
    from app.core import clock
    n = await svc.recompute_years(db, set(range(payload.year, max(payload.year, clock.today().year) + 1)), user.id)
    await db.commit()
    return {"ok": True, "recalculees": n}


class BonusIn(BaseModel):
    effective_date: date
    bonus_per_km: float


@router.put("/settings/bonus")
async def put_bonus(payload: BonusIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    if payload.bonus_per_km < 0 or payload.bonus_per_km > 5:
        raise HTTPException(status_code=400, detail="Bonus invalide")
    b = (await db.execute(select(KmBonus).where(KmBonus.effective_date == payload.effective_date))).scalar_one_or_none()
    if b:
        b.bonus_per_km = Decimal(str(payload.bonus_per_km))
    else:
        db.add(KmBonus(effective_date=payload.effective_date, bonus_per_km=Decimal(str(payload.bonus_per_km))))
    svc.log(db, user.id, "bonus_km", depuis=payload.effective_date, bonus=payload.bonus_per_km)
    await db.flush()
    from app.core import clock
    n = await svc.recompute_years(db, set(range(payload.effective_date.year, max(payload.effective_date.year, clock.today().year) + 1)), user.id)
    await db.commit()
    return {"ok": True, "recalculees": n}


@router.delete("/settings/bonus/{bid}")
async def delete_bonus(bid: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Retire une ligne de bonus entrée par erreur (paramètre, pas une dépense) ; recalcule les non remboursées."""
    _require_admin(user)
    b = await db.get(KmBonus, bid)
    if not b:
        raise HTTPException(status_code=404, detail="Bonus introuvable")
    year = b.effective_date.year
    svc.log(db, user.id, "bonus_km_retire", depuis=b.effective_date, bonus=b.bonus_per_km)
    await db.delete(b)
    await db.flush()
    from app.core import clock
    n = await svc.recompute_years(db, set(range(year, max(year, clock.today().year) + 1)), user.id)
    await db.commit()
    return {"ok": True, "recalculees": n}


class CategoryIn(BaseModel):
    name: str
    accounting_category_id: uuid.UUID | None = None
    is_active: bool = True
    sort_order: int = 0
    company_vehicle_only: bool | None = None


@router.post("/settings/categories")
async def add_category(payload: CategoryIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _require_admin(user)
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Nom obligatoire")
    db.add(EmployeeExpenseCategory(name=payload.name.strip(), accounting_category_id=payload.accounting_category_id,
                                   is_active=payload.is_active, sort_order=payload.sort_order))
    await db.commit()
    return {"ok": True}


@router.put("/settings/categories/{cid}")
async def update_category(cid: uuid.UUID, payload: CategoryIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Renommer, relier à une catégorie comptable, désactiver (jamais supprimer : des dépenses y renvoient)."""
    _require_admin(user)
    c = await db.get(EmployeeExpenseCategory, cid)
    if not c:
        raise HTTPException(status_code=404, detail="Catégorie introuvable")
    c.name, c.accounting_category_id, c.is_active, c.sort_order = payload.name.strip() or c.name, payload.accounting_category_id, payload.is_active, payload.sort_order
    if payload.company_vehicle_only is not None:
        c.company_vehicle_only = payload.company_vehicle_only
    await db.commit()
    return {"ok": True}
