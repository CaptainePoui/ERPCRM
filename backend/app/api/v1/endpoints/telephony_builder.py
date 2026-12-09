"""
Constructeur de configuration téléphonique : brouillon, verrou, « Appliquer » -- TASK-063 étape 3 (côté SIPV : TASK-S065).

Philippe (2026-12-06) :
  - « rien ne change pour les appels tant que tu n'as pas cliqué « Appliquer » » ;
  - « si j'ouvre la page de construction tant que je ne clique pas sur modifier, je peux voir le brouillon de mon client
    … si je clique modifier, je prends le contrôle du brouillon » ; « je ne trouve pas si intéressant que le client me
    voit travailler … si je prends le contrôle, les écrans sont barrés » ; « entre deux gestionnaires de la même
    compagnie, le deuxième ne peut pas prendre le contrôle, c'est le premier connecté qui prime » ;
  - journal « qui, quelle entreprise, quand, quelle ressource, avant, après » (écrit par SIPV à « Appliquer »).

Verrou = TelephonyLock (TASK-020) : premier arrivé entre pairs, un technicien prend toujours la place d'un client.
Ici, côté employés (technicien) ; le portail du client utilisera les mêmes fonctions (étape 6). Le brouillon
(TelephonyDraft) est la liste des changements proposés ; la mise à jour en direct (TASK-058) annonce chaque changement
de telephony_drafts / telephony_locks aux écrans ouverts.
"""
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import get_current_user
from app.core import sipv_client
from app.core.database import get_db
from app.core.telephony_lock import LOCK_TIMEOUT, acquire_telephony_lock, release_telephony_lock
from app.models.company import Company
from app.models.telephony import DID
from app.models.telephony_draft import TelephonyDraft
from app.models.telephony_lock import TelephonyLock
from app.models.user import User

router = APIRouter()


def _sipv_error(e: httpx.HTTPError) -> HTTPException:
    return sipv_client.refused(e) or HTTPException(status_code=502, detail="SIPV injoignable")


async def _tenant(db: AsyncSession, company_id: uuid.UUID) -> str:
    company = await db.get(Company, company_id)
    if not company or not company.sipv_enabled or not company.sipv_tenant_id:
        raise HTTPException(status_code=400, detail="Cette compagnie n'a pas de tenant SIPV actif")
    return str(company.sipv_tenant_id)


async def _lock(db: AsyncSession, company_id: uuid.UUID) -> TelephonyLock | None:
    lock = (await db.execute(select(TelephonyLock).where(TelephonyLock.company_id == company_id))).scalar_one_or_none()
    if lock and (datetime.now(timezone.utc) - lock.last_activity_at) > LOCK_TIMEOUT:
        return None  # expiré : libre
    return lock


async def _draft(db: AsyncSession, company_id: uuid.UUID) -> TelephonyDraft | None:
    return (await db.execute(select(TelephonyDraft).where(TelephonyDraft.company_id == company_id))).scalar_one_or_none()


def _mine(lock: TelephonyLock | None, user: User) -> bool:
    return bool(lock and lock.holder_type == "tech" and lock.holder_id == user.id)


async def _require_control(db: AsyncSession, company_id: uuid.UUID, user: User) -> None:
    """Modifier le brouillon = tenir le verrou (et le garder vivant)."""
    if not _mine(await _lock(db, company_id), user):
        raise HTTPException(status_code=423, detail="Cliquez « Modifier » pour prendre le contrôle avant de changer la configuration")
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)


async def _state(db: AsyncSession, company_id: uuid.UUID, user: User) -> dict:
    lock = await _lock(db, company_id)
    draft = await _draft(db, company_id)
    return {
        "lock": ({"holder_type": lock.holder_type, "holder_label": lock.holder_label, "mine": _mine(lock, user),
                  "since": lock.acquired_at.isoformat()} if lock else None),
        "editing": _mine(lock, user),
        "draft": {"edits": draft.edits if draft else [], "count": len(draft.edits) if draft else 0,
                  "updated_by_label": draft.updated_by_label if draft else None,
                  "updated_at": draft.updated_at.isoformat() if draft and draft.edits else None},
    }


@router.get("/company/{company_id}/builder")
async def builder_state(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await _state(db, company_id, user)


@router.post("/company/{company_id}/builder/take")
async def builder_take(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """« Modifier » : le technicien prend le contrôle (un client en place passe en lecture seule ; un autre technicien
    déjà en place garde la main : 423 avec son nom)."""
    await _tenant(db, company_id)
    await acquire_telephony_lock(db, company_id, "tech", user.id, user.full_name)
    return await _state(db, company_id, user)


@router.post("/company/{company_id}/builder/release")
async def builder_release(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """« Terminer » : rend la main ; le brouillon non appliqué reste (personne ne perd son travail)."""
    await release_telephony_lock(db, company_id, "tech", user.id)
    return await _state(db, company_id, user)


class EditIn(BaseModel):
    op: str
    owner_kind: str
    owner_id: str
    slot: str
    target_type: str | None = None
    target_value: str | None = None
    ring_seconds: int | None = None   # étape « sans réponse » : temps de sonnerie avant l'étape


def _same_link(a: dict, b: dict) -> bool:
    return (a.get("owner_kind"), str(a.get("owner_id")), a.get("slot")) == (b.get("owner_kind"), str(b.get("owner_id")), b.get("slot"))


@router.put("/company/{company_id}/builder/draft")
async def builder_add_edit(company_id: uuid.UUID, payload: EditIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Ajoute un changement au brouillon (un changement sur le même lien remplace le précédent). Refusé seulement si le
    changement lui-même est impossible ; les règles qu'il casserait sont renvoyées et bloqueront « Appliquer »."""
    tenant_id = await _tenant(db, company_id)
    await _require_control(db, company_id, user)
    edit = payload.model_dump()
    draft = await _draft(db, company_id)
    edits = [e for e in (draft.edits if draft else []) if not _same_link(e, edit)] + [edit]
    try:
        check = await sipv_client.check_flow_draft(tenant_id, edits)
    except httpx.HTTPError as e:
        raise _sipv_error(e)
    mine = [x for x in check["edit_errors"] if x["edit"] == len(edits) - 1]
    if mine:
        raise HTTPException(status_code=400, detail=mine[0]["message"])
    if draft is None:
        draft = TelephonyDraft(company_id=company_id)
        db.add(draft)
    draft.edits = edits
    draft.updated_by_type, draft.updated_by_label = "tech", user.full_name
    await db.commit()
    return {**(await _state(db, company_id, user)), "check": check}


class LinkIn(BaseModel):
    owner_kind: str
    owner_id: str
    slot: str


@router.post("/company/{company_id}/builder/draft/undo")
async def builder_undo_edit(company_id: uuid.UUID, payload: LinkIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Annule le changement en brouillon sur ce lien (le lien redevient comme dans la configuration réelle)."""
    await _require_control(db, company_id, user)
    draft = await _draft(db, company_id)
    if draft:
        draft.edits = [e for e in draft.edits if not _same_link(e, payload.model_dump())]
        draft.updated_by_type, draft.updated_by_label = "tech", user.full_name
        await db.commit()
    return await _state(db, company_id, user)


@router.delete("/company/{company_id}/builder/draft")
async def builder_discard(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """« Abandonner » : vide le brouillon ; la configuration réelle n'a jamais bougé."""
    await _require_control(db, company_id, user)
    draft = await _draft(db, company_id)
    if draft:
        draft.edits = []
        draft.updated_by_type, draft.updated_by_label = "tech", user.full_name
        await db.commit()
    return await _state(db, company_id, user)


@router.post("/company/{company_id}/builder/apply")
async def builder_apply(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """« Appliquer » : SIPV revérifie et écrit tout d'un coup (journal avant / après à son nom) ; les numéros changés
    sont remis à jour ici aussi (ERPCRM en garde encore la fiche ; source du cheminement = SIPV, décision 2026-12-06)."""
    tenant_id = await _tenant(db, company_id)
    await _require_control(db, company_id, user)
    draft = await _draft(db, company_id)
    if not draft or not draft.edits:
        raise HTTPException(status_code=400, detail="Le brouillon est vide")
    try:
        result = await sipv_client.apply_flow_draft(tenant_id, draft.edits, f"{user.full_name} (Simple IP)")
    except httpx.HTTPError as e:
        raise _sipv_error(e)
    await _update_did_copies(db, company_id, result.get("dids", []))
    draft.edits = []
    draft.updated_by_type, draft.updated_by_label = "tech", user.full_name
    await db.commit()
    return {**(await _state(db, company_id, user)), "applied": result.get("applied", 0)}


async def _update_did_copies(db: AsyncSession, company_id: uuid.UUID, dids: list[dict]) -> None:
    """Les numéros changés dans SIPV (plan appliqué, groupe) : la fiche ERPCRM du numéro suit (source : SIPV)."""
    for d in dids or []:
        row = None
        if d.get("erpcrm_did_id"):
            row = await db.get(DID, uuid.UUID(d["erpcrm_did_id"]))
        if row is None:
            row = (await db.execute(select(DID).where(DID.sipv_tenant_did_id == uuid.UUID(d["tenant_did_id"])))).scalar_one_or_none()
        if row is not None and row.company_id == company_id:
            row.destination_type, row.destination = d["destination_type"], d["destination"]
            row.after_message_destination_type = d["after_message_destination_type"]
            row.after_message_destination = d["after_message_destination"]


@router.get("/company/{company_id}/builder/map/did/{did_id}")
async def builder_map(company_id: uuid.UUID, did_id: uuid.UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """La carte du numéro avec le brouillon de la compagnie par-dessus (le technicien voit le brouillon du client)."""
    tenant_id = await _tenant(db, company_id)
    draft = await _draft(db, company_id)
    try:
        if draft and draft.edits:
            return await sipv_client.preview_did_flow(str(did_id), tenant_id, draft.edits)
        return await sipv_client.get_did_flow(str(did_id), tenant_id)
    except httpx.HTTPError as e:
        raise _sipv_error(e)


@router.get("/company/{company_id}/builder/library")
async def builder_library(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    tenant_id = await _tenant(db, company_id)
    try:
        return await sipv_client.get_flow_library(tenant_id)
    except httpx.HTTPError as e:
        raise _sipv_error(e)


@router.get("/company/{company_id}/builder/extension/{ext_id}")
async def builder_inspect_extension(company_id: uuid.UUID, ext_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """« Inspecter le poste » : sa configuration (SIPV) et s'il est connecté en ce moment."""
    tenant_id = await _tenant(db, company_id)
    try:
        info = await sipv_client.get_extension_details(str(ext_id), tenant_id)
    except httpx.HTTPError as e:
        raise _sipv_error(e)
    try:
        regs = await sipv_client.tenant_registrations(tenant_id)
        company = await db.get(Company, company_id)
        username = f"{company.account_number}-{info['number']}".lower() if company and company.account_number else None
        reg = next((r for r in regs if username and str(r.get("username", "")).lower() == username), None)
        info["registered"] = bool(reg and reg.get("registered"))
    except httpx.HTTPError:
        info["registered"] = None
    return info


class NewIvrIn(BaseModel):
    name: str


@router.post("/company/{company_id}/builder/ivr", status_code=201)
async def builder_create_ivr(company_id: uuid.UUID, payload: NewIvrIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Créer un réceptionniste depuis le plan des appels (Philippe, 2026-12-07 : « un bouton créer une nouvelle réceptionniste
    … ou quand je marque un nouveau nom il me permet de la créer, pareil comme la recherche de contact »). Créé tout de
    suite dans SIPV (12 touches vides, message par défaut) : ça ne change rien pour les appels tant qu'il n'est pas branché
    et appliqué. Nom obligatoire et unique dans la compagnie."""
    tenant_id = await _tenant(db, company_id)
    await _require_control(db, company_id, user)
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Le nom du réceptionniste est obligatoire")
    try:
        existing = await sipv_client.list_ivrs(tenant_id)
    except httpx.HTTPError as e:
        raise _sipv_error(e)
    if any((i.get("name") or "").strip().lower() == name.lower() for i in existing):
        raise HTTPException(status_code=409, detail=f"Un réceptionniste s'appelle déjà « {name} » dans cette compagnie")
    try:
        ivr = await sipv_client.create_ivr(tenant_id, name=name, description=f"Créé dans le plan des appels par {user.full_name}", options=[])
    except httpx.HTTPError as e:
        raise _sipv_error(e)
    return {"id": ivr["id"], "label": f"Réceptionniste {ivr['name']}", "as": {"ivr": ivr["id"]}}



# ── Groupes de numéros (Philippe, 2026-12-09 : « un numéro qui entre dans un groupe prend le plan du groupe, avec une
# confirmation si son propre plan est remplacé » ; « s'il sort : s'il avait un plan il le reprend, sinon il copie le plan
# du groupe ») — l'écran Numéros les gère ; le plan du groupe se construit dans le plan des appels.

class GroupCreateIn(BaseModel):
    receiver_id: uuid.UUID      # numéro SIPV qui reçoit (le groupe prend son plan)
    joiner_id: uuid.UUID        # numéro SIPV glissé dessus
    name: str | None = None


class GroupJoinIn(BaseModel):
    did_id: uuid.UUID


class GroupRenameIn(BaseModel):
    name: str


async def _group_call(db, company_id, method, path="", json=None):
    tenant_id = await _tenant(db, company_id)
    try:
        r = await sipv_client.number_groups_call(method, tenant_id, path, json)
    except httpx.HTTPError as e:
        raise _sipv_error(e)
    if isinstance(r, dict) and r.get("dids"):
        await _update_did_copies(db, company_id, r["dids"])
        await db.commit()
    return r


@router.get("/company/{company_id}/number-groups")
async def company_number_groups(company_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _group_call(db, company_id, "GET")


@router.post("/company/{company_id}/number-groups")
async def company_create_number_group(company_id: uuid.UUID, payload: GroupCreateIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _group_call(db, company_id, "POST", "", {"receiver_id": str(payload.receiver_id), "joiner_id": str(payload.joiner_id), "name": payload.name})


@router.post("/company/{company_id}/number-groups/{group_id}/members")
async def company_join_number_group(company_id: uuid.UUID, group_id: uuid.UUID, payload: GroupJoinIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _group_call(db, company_id, "POST", f"/{group_id}/members", {"did_id": str(payload.did_id)})


@router.delete("/company/{company_id}/number-groups/members/{did_id}")
async def company_leave_number_group(company_id: uuid.UUID, did_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _group_call(db, company_id, "DELETE", f"/members/{did_id}")


@router.put("/company/{company_id}/number-groups/{group_id}")
async def company_rename_number_group(company_id: uuid.UUID, group_id: uuid.UUID, payload: GroupRenameIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _group_call(db, company_id, "PUT", f"/{group_id}", {"name": payload.name})
