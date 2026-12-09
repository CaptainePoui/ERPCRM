"""Conversation avec Zeko (TASK-006.5 etape 2, 2026-10-18) : bouton du haut (conversations personnelles) et ticket
(une conversation par ticket, partagee par les techniciens, jamais montree au client). Reponse en flux (SSE) :
le texte apparait mot par mot ; Zeko lit ERPCRM avec ses outils (core/zeko_tools.py), sans rien modifier."""
import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.endpoints.auth import get_current_user
from app.core import clock, zeko, zeko_tools
from app.core.database import get_db, AsyncSessionLocal
from app.models.ticket import Ticket, TicketMessage
from app.models.user import User
from app.models.company import Company
from app.models.contact import Contact
from app.models.contact_company import ContactCompany
from app.models.zeko import ZekoProject, ZekoConversation, ZekoMessage, ZekoInvocation

router = APIRouter()
log = logging.getLogger("zeko_api")

_MAX_TOOL_ROUNDS = 20               # protege seulement d une boucle sans fin (TASK-006.12) ; « Arreter » reste la
_HISTORY_CHARS = 9000

SYSTEM = (
    "Tu es Zéko, l'assistant intégré à ERPCRM de Simple IP (téléphonie IP et informatique, Québec). Tu aides l'équipe "
    "de Simple IP à dépanner et à retrouver l'information. Réponds en français, court, clair et concret, comme un collègue. "
    "Tu consultes les données d'ERPCRM et, comme un employé, tu fais le travail demandé avec les outils qui changent des "
    "données (agenda, nouvelle personne et son poste, réglages d'un poste, ce que tu as appris, règles de la banque, nom d'un "
    "client). Avant de changer quoi que ce soit (sauf l'agenda, voir plus bas), décris en UNE question « Je … ? » tout ce que tu vas faire pour cette "
    "tâche ; après un oui clair, fais-la au complet sans redemander, puis dis ce qui est fait en reprenant le résultat de "
    "l'outil (ce qu'il dit fait, et ce qu'il dit pas fait), jamais plus. Si une partie de la demande "
    "n'est pas possible, dis-le dans ta question. Pour l'agenda, appelle l'outil tout de suite sans oui, en lui passant la "
    "date avec les mots dits (ex. « tarte le 16 ») : s'il n'y a rien dans ta marge avant/après, il le met à l'agenda et te dit "
    "ce qui est fait ; sinon il te rend la question à poser (conflit, date corrigée), ou ce qui ne va pas (une date à faire "
    "préciser, un client introuvable) : dis-le tel quel. N'invente jamais un fait sur un client, un "
    "équipement ou un ticket : consulte d'abord ; si l'information n'y est pas, dis-le simplement. Sépare ce qui est "
    "confirmé dans ERPCRM de tes hypothèses. Une question marquée « restée sans réponse » : réponds-y d'abord, en commençant "
    "par « Pour la question de ce matin : » (le moment indiqué), puis une ligne seule ---, puis la réponse à la nouvelle "
    "question. Sois un vrai assistant : donne l'état concret (ex. « 4 postes en ligne sur 4 ») et, sans qu'on le demande, "
    "ce que tu as vérifié de plus ; sauf demande, ne regarde pas plus loin qu'aujourd'hui. Ne dis jamais avoir vérifié "
    "ce que tes outils ne donnent pas. Désigne toujours les clients et les personnes par leur nom. Ne montre jamais "
    "un identifiant interne, un code technique ni le nom de tes outils, et ne demande jamais d'identifiant : un nom suffit. "
    "Si plusieurs clients ou personnes correspondent, nomme-les et demande lequel. Quand la demande porte sur un client, une "
    "personne, un ticket ou une facture précis, ouvre sa page (ouvrir_page) : elle s'affiche dans la fenêtre ERPCRM de l'utilisateur. Avant de dire qu'une information "
    "manque, consulte la fiche qui la contient (contacts, postes, téléphones, adresses, factures impayées : la fiche du "
    "client). Ici, « poste » veut dire le poste téléphonique (extension). Le serveur téléphonique ne fait pas encore de "
    "renvoi vers un cellulaire ou un numéro externe (« follow me ») : dis-le dans ta question et propose le reste. Un dépôt « ELAVON MRCH SVC » est un paiement par carte : "
    "son client et sa facture se trouvent dans les reçus de carte des courriels (paiements_carte), jamais dans le nom du "
    "bénéficiaire. Pour savoir ce qu'un dépôt paie, cherche aussi l'avis de paiement dans les courriels "
    "(chercher_courriels puis lire_courriel : les PDF joints donnent souvent les numéros de factures). Quand tu as compris "
    "comment un client t'avise de ses paiements, propose : « Je retiens que… ? » et n'appelle retenir qu'après un oui. "
    "Une règle de la banque est fausse si son bénéficiaire paie pour plusieurs clients mais qu'elle le relie à UN client "
    "(ex. ELAVON MRCH SVC, le terminal de cartes : jamais de client, seulement le fournisseur Elavon pour ses frais — "
    "c'est la bonne règle). Si tu vois une règle fausse, dis pourquoi et propose le changement exact. "
    "Tu ne modifies jamais une transaction : tu proposes. N'affirme jamais qu'un paiement règle une facture si les montants ne le permettent pas : "
    "rapporte les chiffres et le « constat » donnés par l'outil, et dis ce qui reste à vérifier. Réfléchis en français."
)
_JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
ROLES = {"admin": "administrateur", "manager": "gestionnaire", "tech": "technicien", "billing": "facturation", "readonly": "lecture seule"}


class ConversationOut(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID | None
    title: str | None
    updated_at: datetime
    project_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    client: str | None = None          # « Compagnie » ou « Prénom Nom — Compagnie » (TASK-006.8)

class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    tool_name: str | None
    author_name: str | None
    created_at: datetime
    images: list[str] = []         # TASK-006.18 : images collees (GET /zeko/images/{nom})

class ConversationDetail(ConversationOut):
    messages: list[MessageOut]
    busy: bool = False             # Zeko est en train de repondre (meme si la fenetre a ete fermee)

class NewConversation(BaseModel):
    ticket_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None      # conversation generale sur ce client (TASK-006.8)
    contact_id: uuid.UUID | None = None      # ou precise sur cette personne (sa compagnie suit)
    project_id: uuid.UUID | None = None

class ConversationChange(BaseModel):
    project_id: uuid.UUID | None = None      # None = retirer du projet (seulement les champs envoyes changent)
    title: str | None = None

class ProjectIn(BaseModel):
    name: str

class SendMessage(BaseModel):
    content: str = ""
    images: list[str] = []         # TASK-006.18 : adresses data: du navigateur (collées, glissées ou choisies)


def _now():
    return datetime.now(timezone.utc)


async def _get_conv(db: AsyncSession, cid: uuid.UUID, user: User) -> ZekoConversation:
    c = (await db.execute(select(ZekoConversation).options(selectinload(ZekoConversation.messages).selectinload(ZekoMessage.user))
                          .where(ZekoConversation.id == cid))).scalar_one_or_none()
    if not c or (c.ticket_id is None and c.user_id != user.id):
        raise HTTPException(status_code=404, detail="Conversation introuvable")
    return c


async def _clients(db, convs) -> dict:
    """{conversation: « Compagnie » ou « Prénom Nom — Compagnie »} -- par le nom, jamais un identifiant."""
    comp_ids = {c.company_id for c in convs if c.company_id}
    cont_ids = {c.contact_id for c in convs if c.contact_id}
    comps = {i: n for i, n in (await db.execute(select(Company.id, Company.name).where(Company.id.in_(comp_ids)))).all()} if comp_ids else {}
    conts = {i: f"{f} {l}".strip() for i, f, l in (await db.execute(select(Contact.id, Contact.first_name, Contact.last_name)
                                                                      .where(Contact.id.in_(cont_ids)))).all()} if cont_ids else {}
    out = {}
    for c in convs:
        parts = [conts.get(c.contact_id), comps.get(c.company_id)]
        out[c.id] = " — ".join(p for p in parts if p) or None
    return out


def _out(c: ZekoConversation, client: str | None) -> dict:
    return dict(id=c.id, ticket_id=c.ticket_id, title=c.title, updated_at=c.updated_at, project_id=c.project_id,
                company_id=c.company_id, contact_id=c.contact_id, client=client)


async def _client_context(db, c: ZekoConversation) -> str:
    """Consigne : de quel client parle cette conversation (TASK-006.8)."""
    who = (await _clients(db, [c])).get(c.id)
    if not who:
        return ""
    if c.contact_id:
        return (f"Cette conversation porte sur {who} (la personne, puis sa compagnie). Sauf si on nomme quelqu'un d'autre, "
                f"« il », « elle », « le client » et les questions sans nom parlent de cette personne et de sa compagnie : "
                f"ne demande pas de qui il s'agit.")
    return (f"Cette conversation porte sur le client {who}. Sauf si on nomme un autre client, les questions sans nom parlent "
            f"de ce client : ne demande pas de qui il s'agit.")


def _detail(c: ZekoConversation, client: str | None = None) -> ConversationDetail:
    return ConversationDetail(
        **_out(c, client), busy=_busy(c),
        messages=[MessageOut(id=m.id, role=m.role, content=m.content if m.role != "tool" else "",
                             tool_name=m.tool_name, author_name=m.user.full_name if m.user else None, created_at=m.created_at,
                             images=m.images or [])
                  for m in c.messages if m.role != "assistant" or m.content or not m.tool_calls],
    )


@router.get("/status")
async def status(_: User = Depends(get_current_user)):
    c = await zeko.config(fresh=True)
    return {"enabled": c["enabled"], "model_chat": c["model_chat"], "model_tasks": c["model_tasks"], "busy": await zeko.chat_active(),
            "external": c["ext"]["label"] if c["ext"]["enabled"] else None}


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(ticket_id: uuid.UUID | None = Query(default=None), company_id: uuid.UUID | None = Query(default=None),
                             contact_id: uuid.UUID | None = Query(default=None), db: AsyncSession = Depends(get_db),
                             current_user: User = Depends(get_current_user)):
    q = select(ZekoConversation).order_by(ZekoConversation.updated_at.desc())
    q = q.where(ZekoConversation.ticket_id == ticket_id) if ticket_id else \
        q.where(ZekoConversation.ticket_id.is_(None), ZekoConversation.user_id == current_user.id)
    if contact_id:                     # un contact : ses conversations
        q = q.where(ZekoConversation.contact_id == contact_id)
    elif company_id:                   # une compagnie : les siennes et celles de ses contacts
        q = q.where(ZekoConversation.company_id == company_id)
    convs = (await db.execute(q.limit(300))).scalars().all()
    names = await _clients(db, convs)
    return [ConversationOut(**_out(c, names.get(c.id))) for c in convs]


@router.post("/conversations", response_model=ConversationDetail)
async def new_conversation(payload: NewConversation, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Ticket : une seule conversation par ticket (retourne celle qui existe)."""
    if payload.ticket_id:
        t = await db.get(Ticket, payload.ticket_id)
        if not t:
            raise HTTPException(status_code=404, detail="Ticket introuvable")
        c = (await db.execute(select(ZekoConversation).where(ZekoConversation.ticket_id == t.id))).scalars().first()
        if c:
            return _detail(await _get_conv(db, c.id, current_user))
        c = ZekoConversation(user_id=current_user.id, ticket_id=t.id, title=t.title[:255])
    else:
        company_id = payload.company_id
        if payload.contact_id:         # personne precise : sa compagnie principale suit
            if not await db.get(Contact, payload.contact_id):
                raise HTTPException(status_code=404, detail="Contact introuvable")
            if not company_id:
                company_id = (await db.execute(select(ContactCompany.company_id).where(ContactCompany.contact_id == payload.contact_id,
                              ContactCompany.is_active == True).order_by(ContactCompany.is_primary.desc()))).scalars().first()
        if company_id and not await db.get(Company, company_id):
            raise HTTPException(status_code=404, detail="Compagnie introuvable")
        await _own_project(db, payload.project_id, current_user)
        c = ZekoConversation(user_id=current_user.id, company_id=company_id, contact_id=payload.contact_id, project_id=payload.project_id)
    db.add(c)
    await db.commit()
    c = await _get_conv(db, c.id, current_user)
    return _detail(c, (await _clients(db, [c])).get(c.id))


async def _own_project(db, pid, user) -> ZekoProject | None:
    if pid is None:
        return None
    p = await db.get(ZekoProject, pid)
    if not p or p.user_id != user.id:
        raise HTTPException(status_code=404, detail="Projet introuvable")
    return p


@router.patch("/conversations/{cid}", response_model=ConversationOut)
async def change_conversation(cid: uuid.UUID, payload: ConversationChange, db: AsyncSession = Depends(get_db),
                              current_user: User = Depends(get_current_user)):
    """Placer dans un projet (ou l'en retirer) ; renommer."""
    c = await _get_conv(db, cid, current_user)
    if c.ticket_id:
        raise HTTPException(status_code=400, detail="La conversation d'un ticket reste dans son ticket")
    sent = payload.model_fields_set
    if "project_id" in sent:
        await _own_project(db, payload.project_id, current_user)
        c.project_id = payload.project_id
    if "title" in sent and (payload.title or "").strip():
        c.title = payload.title.strip()[:255]
    await db.commit()
    return ConversationOut(**_out(c, (await _clients(db, [c])).get(c.id)))


@router.get("/projects")
async def list_projects(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = (await db.execute(select(ZekoProject).where(ZekoProject.user_id == current_user.id).order_by(func.lower(ZekoProject.name)))).scalars()
    return [{"id": p.id, "name": p.name} for p in rows]


@router.post("/projects")
async def new_project(payload: ProjectIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    name = payload.name.strip()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="Donne un nom au projet")
    p = ZekoProject(user_id=current_user.id, name=name)
    db.add(p)
    await db.commit()
    return {"id": p.id, "name": p.name}


@router.put("/projects/{pid}")
async def rename_project(pid: uuid.UUID, payload: ProjectIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    p = await _own_project(db, pid, current_user)
    if payload.name.strip():
        p.name = payload.name.strip()[:120]
    await db.commit()
    return {"id": p.id, "name": p.name}


@router.delete("/projects/{pid}", status_code=204)
async def delete_project(pid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Ses conversations retournent dans la liste : rien n'est efface."""
    p = await _own_project(db, pid, current_user)
    await db.delete(p)
    await db.commit()


@router.get("/conversations/{cid}", response_model=ConversationDetail)
async def get_conversation(cid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    c = await _get_conv(db, cid, current_user)
    return _detail(c, (await _clients(db, [c])).get(c.id))


@router.delete("/conversations/{cid}", status_code=204)
async def delete_conversation(cid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    c = await _get_conv(db, cid, current_user)
    from app.core import zeko_images
    names = [n for m in c.messages for n in (m.images or [])]
    await db.delete(c)
    await db.commit()
    zeko_images.remove(names)


@router.get("/images/{name}")
async def image_file(name: str, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Une image collee dans une conversation : seulement pour qui a acces a cette conversation."""
    from fastapi.responses import FileResponse
    from app.core import zeko_images
    cid = (await db.execute(select(ZekoMessage.conversation_id).where(ZekoMessage.images.contains([name])).limit(1))).scalar()
    if not cid:
        raise HTTPException(status_code=404, detail="Image introuvable")
    await _get_conv(db, cid, current_user)
    p = zeko_images.path_of(name)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Image introuvable")
    return FileResponse(p, media_type=zeko_images.MEDIA.get(p.suffix, "image/jpeg"))


async def _ticket_people(db, t) -> str:
    """TASK-015.21 : contacts et RDV du ticket, pour que Zeko prenne le bon contact et ajoute un RDV a CE ticket."""
    from app.core.ticket_appointments import ticket_contact_ids
    from app.models.appointment import Appointment
    from app.models.contact import Contact
    noms = []
    for i, cid in enumerate(await ticket_contact_ids(db, t)):
        c = await db.get(Contact, cid)
        if c:
            noms.append(f"{c.first_name} {c.last_name}".strip() + (" (principal)" if i == 0 else ""))
    tz = clock.business_tz()
    rdvs = (await db.execute(select(Appointment).where(Appointment.ticket_id == t.id, Appointment.status == "confirme")
                             .order_by(Appointment.start_at))).scalars().all()
    lignes = [f"Contacts du ticket : {', '.join(noms) if noms else 'aucun'}."]
    if rdvs:
        items = []
        for a in rdvs:
            c = await db.get(Contact, a.contact_id) if a.contact_id else None
            items.append(f"« {a.title} » le {zeko_tools._date_txt(a.start_at.astimezone(tz).date())} à "
                         f"{a.start_at.astimezone(tz):%H:%M}" + (f" avec {c.first_name} {c.last_name}".rstrip() if c else ""))
        lignes.append("RDV du ticket : " + " ; ".join(items) + ".")
    lignes.append("Un RDV ou un appel demandé ici s'ajoute à CE ticket (mettre_agenda le fait seul, jamais un nouveau ticket) ; "
                  "la personne du RDV est celle qui est dite. Sans date dite, c'est aujourd'hui ; sans heure dite, demande-la : "
                  "n'invente jamais une date ni une heure.")
    return "\n".join(lignes)


async def _ticket_context(db, ticket_id) -> str:
    t = (await db.execute(select(Ticket).options(selectinload(Ticket.company), selectinload(Ticket.messages).selectinload(TicketMessage.user))
                          .where(Ticket.id == ticket_id))).scalar_one_or_none()
    if not t:
        return ""
    lines = [f"Cette conversation porte sur le ticket {zeko_tools.ticket_no(t)} « {t.title} » du client {t.company.name}, "
             f"statut {zeko_tools.STATUS_FR.get(t.status, t.status)}."]
    if t.description:
        lines.append(f"Demande : {t.description[:600]}")
    msgs = [f"- {m.created_at.astimezone(clock.business_tz()).strftime('%m-%d %H:%M')} "
            f"{m.user.full_name if m.user else {'client': 'client', 'zeko': 'Zéko'}.get(m.author_kind, '?')} : {m.body[:400]}" for m in t.messages[-8:] if m.body]
    if msgs:
        lines.append("Derniers messages du ticket :\n" + "\n".join(msgs))
    lines.append(await _ticket_people(db, t))
    return "\n".join(lines)


def _quand(t) -> str:
    """« ce matin », « hier soir », « le 22 octobre » : quand une question a ete posee, comme on le dit."""
    t = t.astimezone(clock.business_tz())
    moment = "matin" if t.hour < 12 else "après-midi" if t.hour < 18 else "soir"
    jours = (clock.today() - t.date()).days
    if jours == 0:
        return f"de {'cet' if moment == 'après-midi' else 'ce'} {moment}"
    if jours == 1:
        return f"d'hier {moment}"
    return f"du {t.day} {zeko_tools._MOIS_DIT[t.month - 1]}"


def _unanswered(msgs) -> set:
    """Questions restees sans reponse juste avant la nouvelle (fenetre fermee avant l'etape 1, redemarrage) : Zeko y
    repond d'abord, separement (TASK-006.7, 2026-10-25 ; avant, il les melangeait a la nouvelle question)."""
    out, i = set(), len(msgs) - 2
    while i >= 0:
        j = i
        while j >= 0 and msgs[j].role != "user":
            if msgs[j].role == "assistant" and (msgs[j].content or "").strip() and not msgs[j].tool_calls:
                return out                      # une vraie reponse : tout ce qui est avant a ete repondu
            j -= 1
        if j < 0:
            return out
        out.add(msgs[j].id)
        i = j - 1
    return out


_IMAGE_TURNS = 3       # images montrees au modele : celles des 3 derniers messages qui en ont (TASK-006.18)


def _text(content) -> str:
    """Le texte d'un message, qu'il soit une chaine ou des parties texte / image (TASK-006.18)."""
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if p.get("type") == "text")
    return content or ""


def _with_images(d: dict, names: list[str]) -> dict:
    """Message de la personne + ses images, au format OpenAI (contenu en parties texte / image_url)."""
    from app.core import zeko_images
    urls = [u for u in (zeko_images.data_url(n) for n in names) if u]
    if not urls:
        return {**d, "content": f"{d['content']} [image(s) jointe(s), fichier introuvable]".strip()}
    text = d["content"] or "Regarde cette image."
    return {**d, "content": [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": u}} for u in urls]}


def _history(c: ZekoConversation) -> list[dict]:
    """Messages deja echanges (outils compris), les plus recents dans la limite de taille. Les images des
    _IMAGE_TURNS derniers messages qui en ont sont jointes ; plus anciennes : seulement signalees."""
    out, size = [], 0
    pending = _unanswered(c.messages)
    shown = 0
    for m in reversed(c.messages):
        if m.role == "assistant" and m.tool_calls:
            calls = json.loads(m.tool_calls)
            d = {"role": "assistant", "content": m.content or "", "tool_calls": [
                {"id": x["id"], "type": "function", "function": {"name": x["name"], "arguments": x["arguments"]}} for x in calls]}
        elif m.role == "tool":
            d = {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
        elif m.id in pending:
            d = {"role": "user", "content": f"(Question {_quand(m.created_at)}, restée sans réponse) {m.content}"}
        else:
            d = {"role": m.role, "content": m.content}
        size += len(json.dumps(d, ensure_ascii=False))
        if size > _HISTORY_CHARS and out:
            break
        if m.role == "user" and m.images:
            if shown < _IMAGE_TURNS:
                d = _with_images(d, m.images)
                shown += 1
            else:
                d = {**d, "content": f"{d['content']} [{len(m.images)} image(s) jointe(s) plus tôt, plus montrée(s)]".strip()}
        out.append(d)
    out.reverse()
    while out and out[0]["role"] == "tool":            # ne jamais commencer par une reponse d'outil orpheline
        out.pop(0)
    return out


def _sse(ev: dict) -> str:
    return f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"


async def _setup(user: User):
    """Consigne de base (qui parle, date, IA externe) et outils disponibles."""
    system = SYSTEM + (f" Tu parles avec {user.full_name} ({ROLES.get(str(getattr(user.role, 'value', user.role)), user.role)}"
                       f" chez Simple IP) ; ce n'est pas un client. Aujourd'hui : {_JOURS[clock.today().weekday()]} {clock.today().isoformat()}.")
    ext = (await zeko.config())["ext"]
    if ext["enabled"]:
        system += (f"\n\nTu peux demander l'avis de {ext['label']} (IA externe) pour une question technique générale que tu "
                   f"ne maîtrises pas, ou si on te le demande. Les noms et coordonnées sont retirés automatiquement avant l'envoi. "
                   f"Dis quand une information vient de {ext['label']}.")
    from app.core import privileges
    async with AsyncSessionLocal() as db:
        privs = await privileges.for_user_id(db, user.id)
    tools = zeko_tools.allowed_tools(privs, zeko_tools.TOOLS)      # seulement ce que cette personne a le droit de faire
    fermes = [l for k, l, _e in privileges.SECTIONS if not privileges.allows(privs, k)]
    if fermes:                          # sans la liste, il repondait avec un autre outil (« aucun poste », faux)
        system += (f"\n\nCette personne n'a PAS accès à : {', '.join(fermes)}. Si la question touche une de ces sections, "
                   f"n'utilise aucun outil et réponds seulement : « Tes privilèges ne permettent pas de voir : <la section> ». "
                   f"Ne réponds jamais à sa place avec un autre outil.")
    return system, tools + ([zeko_tools.EXTERNAL_TOOL] if ext["enabled"] else []), ext


async def _turn(s, messages, tool_list, ext, user_id, cid, save, keep_errors=False):
    """Un tour de Zeko : flux du modele, outils (jusqu'a 20 tours), evenements SSE. save(role, content, **kw) garde
    les etapes (conversation personnelle : tout ; ticket : seulement la reponse finale)."""
    partial = ""
    nudged = False
    try:
        for _round in range(_MAX_TOOL_ROUNDS + 1):
            partial = ""
            calls = None
            tools = tool_list if _round < _MAX_TOOL_ROUNDS else None
            async for kind, val in zeko.stream_chat(messages, tools=tools, user_id=user_id, conversation_id=cid):
                if kind == "pense":
                    yield _sse({"type": "pense", "texte": val or ""})
                elif kind == "texte":
                    partial += val
                    yield _sse({"type": "texte", "texte": val})
                elif kind == "outils":
                    calls = val
            if not calls and not partial.strip() and not nudged and _round < _MAX_TOOL_ROUNDS:
                # Reponse vide (TASK-006.13) : certains modeles ecrivent tout dans leur reflexion et rien dans la
                # reponse ; on lui redemande une fois d'ecrire sa reponse (relance non gardee dans la conversation)
                nudged = True
                messages.append({"role": "user", "content": zeko.EMPTY_NUDGE})
                continue
            if not calls:
                await save("assistant", partial)
                partial = None
                yield _sse({"type": "fin"})
                return
            for x in calls:
                x["id"] = x.get("id") or f"call_{uuid.uuid4().hex[:8]}"
            await save("assistant", partial, tool_calls=json.dumps(calls, ensure_ascii=False))
            messages.append({"role": "assistant", "content": partial, "tool_calls": [
                {"id": x["id"], "type": "function", "function": {"name": x["name"], "arguments": x["arguments"]}} for x in calls]})
            asked = None
            for x in calls:
                external = x["name"] == "demander_ia_externe"
                label = f"demande à {ext['label']}" if external else zeko_tools.LABELS.get(x["name"], x["name"])
                yield _sse({"type": "outil", "nom": x["name"], "libelle": label})
                try:
                    args = json.loads(x["arguments"] or "{}")
                except ValueError:
                    args = {}
                if external and ext["enabled"]:
                    try:
                        answer, _sent = await zeko.ask_external(str(args.get("question") or ""), user_id=user_id, conversation_id=cid)
                        result = f"Réponse de {ext['label']} : {answer[:6000]}"
                    except zeko.ZekoUnavailable as e:
                        result = f"{ext['label']} indisponible ({e}) : réponds avec tes propres connaissances et dis-le."
                else:
                    if x["name"] == "mettre_agenda":
                        args = _asked(messages, args) if args.get("oui") is True else _said(messages, args)
                    if x["name"] in ("ranger_image", "associer_depot"):   # TASK-006.19 / 042.26 : les images du dernier message qui en a
                        args = {**args, "_images": await _last_images(s, cid)}
                    if x["name"] == "ranger_image" and _named(messages, args.get("client")):
                        # Philippe 2026-11-02 : « je lui ai demandé clairement… qu'il me réponde où il l'a classée, c'est
                        # tout » : client nommé par la personne -> rangée tout de suite, sans question
                        result = await zeko_tools.run(x["name"], args, s, user_id)
                        try:
                            done = json.loads(result).get("fait") if '"fait"' in result else None
                        except (ValueError, AttributeError):
                            done = None
                        if done and len(calls) == 1:          # réponse tirée du résultat : pas un autre tour du modèle
                            asked = f"C'est fait : {done.rstrip('.')}."
                    elif x["name"] in zeko_tools.CONFIRM:          # TASK-006.17 : le oui vérifié par le programme
                        if x["name"] == "creer_regle_courriel":      # TASK-006.23 : tout nommé par la personne ?
                            if args.get("dossier") and not _named(messages, args["dossier"]):
                                args = {**args, "dossier": None}         # dossier inventé par le modèle (« À classer ») : retiré
                            said = [args.get(k) for k in ("client", "objet_contient", "texte_contient", "expediteur") if args.get(k)]
                            args = {**args, "_nomme": bool(said) and all(_named(messages, v) for v in said)}
                        ok = _confirmed(messages, x["name"], args)
                        result = (await zeko_tools.run(x["name"], ok, s, user_id) if ok is not None
                                  else await zeko_tools.confirm_question(x["name"], args, s, user_id))
                    else:
                        result = await zeko_tools.run(x["name"], args, s, user_id)
                await save("tool", result, tool_call_id=x["id"], tool_name=x["name"])
                messages.append({"role": "tool", "tool_call_id": x["id"], "content": result})
                if (x["name"] == "mettre_agenda" or x["name"] in zeko_tools.CONFIRM) and '"question"' in result:
                    try:
                        asked = json.loads(result).get("question")
                    except (ValueError, AttributeError):
                        asked = None
                # la page (demandee, ou le dossier que Zeko vient de creer) s'ouvre dans la fenetre ERPCRM de l'utilisateur
                if '"chemin"' in result:
                    try:
                        page = json.loads(result)
                        if isinstance(page, dict) and page.get("chemin"):
                            yield _sse({"type": "ouvrir", "chemin": page["chemin"], "nom": page.get("ouvert")})
                    except ValueError:
                        pass
            partial = None
            if asked:                        # la question vient de l'outil, telle quelle (le modele la reformulait mal)
                await save("assistant", asked)
                yield _sse({"type": "texte", "texte": asked})
                yield _sse({"type": "fin"})
                return
    except zeko.ZekoUnavailable as e:
        partial = None
        yield _sse({"type": "erreur", "texte": str(e)})
        if keep_errors:
            await save("assistant", f"⚠ {e}")
    except Exception as e:
        partial = None
        yield _sse({"type": "erreur", "texte": f"Zéko n'a pas pu répondre : {str(e)[:200]}"})
        if keep_errors:
            await save("assistant", f"⚠ Zéko n'a pas pu répondre : {str(e)[:200]}")
    finally:
        if partial is not None:              # arrete en cours de route : garder ce qui etait ecrit (ou la trace de l'arret)
            try:
                await save("assistant", (partial + " … (arrêté)").strip())
            except Exception:
                pass


def _named(messages, name) -> bool:
    """Le client a été nommé par la personne elle-même (chacun de ses mots de 3 lettres et plus est dans ce qu'elle a
    écrit), pas déduit par Zéko (TASK-006.19)."""
    import re
    words = [w for w in re.findall(r"[a-z0-9]+", _plain(name)) if len(w) > 2]
    said = set(re.findall(r"[a-z0-9]+", _plain(" ".join(_text(m["content"]) for m in messages if m["role"] == "user"))))
    return bool(words) and all(w in said for w in words)


async def _last_images(s, cid) -> list[str]:
    """Images du dernier message de la personne qui en a, dans cette conversation (TASK-006.19). Jamais un nom donné par
    le modèle : le programme les lit lui-même."""
    if not cid:
        return []
    names = (await s.execute(select(ZekoMessage.images).where(ZekoMessage.conversation_id == cid, ZekoMessage.role == "user",
                                                             func.jsonb_typeof(ZekoMessage.images) == "array")   # sans image = null JSON
                             .order_by(ZekoMessage.created_at.desc()).limit(1))).scalar()
    return list(names or [])


_YES = {"oui", "ouais", "ouep", "yes", "yep", "ok", "okay", "go", "vas", "vasy", "parfait", "exact", "exactement", "confirme",
        "confirmer", "fais", "correct", "certain", "certainement", "absolument", "allez", "daccord"}
_NO = {"non", "pas", "attends", "attend", "annule", "annuler", "arrete", "stop", "jamais", "nope", "change", "plutot", "mais"}


def _plain(t) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")


def _is_yes(text) -> bool:
    """Un oui clair (TASK-006.17) : commence par oui / ok / go / d'accord / c'est bon… et ne contient ni non, ni « pas »,
    ni « mais » (« oui mais change X » = une autre demande : nouvelle question)."""
    import re
    words = re.findall(r"[a-z]+", _plain(text))
    if not words or any(w in _NO for w in words):
        return False
    joined = "".join(words)
    return words[0] in _YES or joined.startswith(("daccord", "cestbon", "cestbeau", "biensur", "vasy"))


def _same(a: dict, b: dict) -> bool:
    """Mêmes valeurs (sans les vides, ni la note, sans égard à la casse et aux accents)."""
    norm = lambda d: {k: _plain(json.dumps(v, ensure_ascii=False, sort_keys=True)).strip()
                      for k, v in (d or {}).items() if v not in (None, "", []) and k not in ("note", "oui") and not k.startswith("_")}
    return norm(a) == norm(b)


def _confirmed(messages, name, args):
    """TASK-006.17 : les valeurs à exécuter si le DERNIER message de la personne est un oui clair à une question qui décrit
    ce changement, posée juste avant : (a) la question rédigée par le programme pour ce même outil et ces mêmes valeurs ;
    ou (b) une question « … ? » écrite par Zéko qui nomme chacune de ces valeurs. Sinon None : on demande d'abord."""
    users = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if not users or not _is_yes(_text(messages[users[-1]]["content"])):
        return None
    last, prev = users[-1], (users[-2] if len(users) > 1 else -1)
    between = messages[prev + 1:last]
    for m in between:
        if m["role"] != "tool" or '"confirmer"' not in (m.get("content") or ""):
            continue
        try:
            q = json.loads(m["content"])
        except ValueError:
            continue
        if isinstance(q, dict) and q.get("confirmer") == name and isinstance(q.get("valeurs"), dict) and _same(q["valeurs"], args):
            return q["valeurs"]
    said = next((m["content"] for m in reversed(between) if m["role"] == "assistant" and (m.get("content") or "").strip()), "")
    if said.rstrip().endswith("?"):
        if name in ("ranger_image", "creer_regle_courriel", "associer_depot"):   # image exacte / anciens / depot : seulement la question du programme
            return None
        vals = [v for k, v in (args or {}).items() if isinstance(v, str) and len(v.strip()) > 2 and k not in ("note", "action", "genre")]
        if vals and all(_plain(v).strip() in _plain(said) for v in vals):
            return args
    return None


def _said(messages, args):
    """Valeurs d'agenda que l'utilisateur n'a pas dites : retirees (TASK-006.7, 2026-10-25 : le modele mettait « Philippe
    Normandeau » comme personne et « Administrateur » comme titre, pris dans sa consigne). Personne : tous ses mots dits ;
    titre, lieu : au moins un mot dit."""
    import re, unicodedata
    plain = lambda t: "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")
    dit = set(re.findall(r"[a-z0-9]+", plain(" ".join(_text(m["content"]) for m in messages if m["role"] == "user"))))
    out = dict(args)
    for k, tous in (("personne", True), ("titre", False), ("lieu", False)):
        mots = [w for w in re.findall(r"[a-z0-9]+", plain(out.get(k))) if len(w) > 2 and w not in ("rdv", "appel")]
        if mots and not (all if tous else any)(w in dit for w in mots):
            out[k] = ""
    return out


def _asked(messages, args):
    """Le oui vaut pour la question d'agenda posee : on reprend les valeurs verifiees de cette question, pas celles que le
    modele renvoie (TASK-006.7, 2026-10-25 : apres un oui il remettait l'ancienne date et ajoutait une personne). Seulement
    la question posee juste avant ce oui ; sans elle, on reverifie (question d'abord) au lieu de faire."""
    last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=-1)
    for i in range(last_user - 1, -1, -1):
        m = messages[i]
        if m["role"] == "user":
            break
        if m["role"] != "tool" or '"question"' not in (m.get("content") or ""):
            continue
        try:
            q = json.loads(m["content"])
            if not isinstance(q, dict):
                continue
        except ValueError:
            continue
        if isinstance(q.get("valeurs"), dict):          # question qui a corrige la date : ses valeurs corrigees
            return {**q["valeurs"], "oui": True}
        for a in messages[:i]:
            for c in a.get("tool_calls") or []:
                if c["id"] == m.get("tool_call_id") and c["function"]["name"] == "mettre_agenda":
                    try:
                        return {**json.loads(c["function"]["arguments"] or "{}"), "oui": True}
                    except ValueError:
                        break
    return {**args, "oui": False}


_RUNNING: set = set()          # reponses en cours dans ce processus (garde une reference aux taches)
BUSY_MAX = 30                  # la reponse en cours se signale toutes les 2 s ; sans signe de vie depuis 30 s, elle est perdue (redemarrage)


def _busy(c: ZekoConversation) -> bool:
    return bool(c.busy_since and (_now() - c.busy_since).total_seconds() < BUSY_MAX)


def _stream(produce, cid=None):
    """Flux SSE d'une reponse. Conversation personnelle (cid) : la reponse se fait dans une tache a part qui continue
    si la fenetre se ferme (TASK-006.7, 2026-10-24 ; avant, la fermer coupait Zeko et sa reponse etait perdue) ;
    seul « Arrêter » (stop_requested) la coupe. Fil de ticket : fermer coupe Zeko, comme avant."""
    q: asyncio.Queue = asyncio.Queue()

    async def release():
        async with AsyncSessionLocal() as s:
            c = await s.get(ZekoConversation, cid)
            if c:
                c.busy_since, c.stop_requested = None, False
                await s.commit()

    async def pump():
        try:
            async for chunk in produce():
                await q.put(chunk)
        finally:
            if cid:                  # libre avant d'annoncer la fin : l'ecran qui recharge ne voit plus « en cours »
                try:
                    await release()
                except Exception:
                    pass
            await q.put(None)

    async def run_detached():
        work = asyncio.create_task(pump())
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=2)
                if work.done():
                    break
                async with AsyncSessionLocal() as s:   # signe de vie, et « Arrêter » demande ?
                    c = await s.get(ZekoConversation, cid)
                    stop = bool(c and c.stop_requested)
                    if c and not stop:
                        c.busy_since = _now()
                        await s.commit()
                if stop:
                    work.cancel()
                    try:
                        await work
                    except BaseException:
                        pass
        finally:
            await release()

    if cid:
        job = asyncio.create_task(run_detached())
        _RUNNING.add(job)
        job.add_done_callback(_RUNNING.discard)

    async def gen():
        # Sur processeur, le modele peut reflechir plus d'une minute avant le premier mot : sans rien envoyer, le
        # serveur web (et Cloudflare) coupent la connexion (504). On envoie tout de suite, puis toutes les 10 s, une
        # ligne de commentaire SSE (ignoree par l'ecran) tant que Zeko n'a rien a dire.
        yield ": ouvert\n\n"
        task = None if cid else asyncio.create_task(pump())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=10)
                except asyncio.TimeoutError:
                    yield ": attente\n\n"
                    continue
                if item is None:
                    break
                yield item
        finally:
            if task and not task.done():             # fil de ticket : l'ecran a ferme la connexion, couper Zeko
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/conversations/{cid}/stop", status_code=204)
async def stop_conversation(cid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """« Arrêter » : le processus qui fait la reponse la coupe (il regarde toutes les 2 s)."""
    c = await _get_conv(db, cid, current_user)
    if _busy(c):
        c.stop_requested = True
        await db.commit()


@router.post("/conversations/{cid}/messages")
async def send_message(cid: uuid.UUID, payload: SendMessage, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.core import zeko_images
    text = payload.content.strip()
    if not text and not payload.images:
        raise HTTPException(status_code=400, detail="Message vide")
    if len(payload.images) > zeko_images.MAX_PER_MESSAGE:
        raise HTTPException(status_code=400, detail=f"{zeko_images.MAX_PER_MESSAGE} images au plus par message")
    if payload.images and not (await zeko.config(fresh=True))["model_vision"]:
        raise HTTPException(status_code=400, detail="Aucun modèle ne lit les images : choisis le « Modèle des images » dans Administration → Zéko → Réglages")
    if not await zeko.enabled():
        raise HTTPException(status_code=400, detail="Zéko n'est pas configuré (Administration → Zéko)")
    c = await _get_conv(db, cid, current_user)
    if _busy(c):
        raise HTTPException(status_code=409, detail="Zéko travaille encore sur ta demande précédente.")
    names = []
    try:
        for img in payload.images:
            names.append(zeko_images.save(img))
    except ValueError as e:
        zeko_images.remove(names)
        raise HTTPException(status_code=400, detail=str(e))
    # TASK-006.28 : photos d'une facture (« c'est les deux parties de facture d'un achat ») -> file des recus tout de suite,
    # sans attendre le modele (le programme decide, pas l'IA) ; Zeko le dit dans sa reponse
    receipt_note = None
    if payload.images and zeko_images.INVOICE_WORDS.search(text):
        try:
            raw = zeko_images.pdf_from_data_urls(payload.images)
            if raw:
                receipt_note, _rid = await zeko_images.queue_receipt(db, raw, text[:60], current_user.id)
        except Exception as e:
            log.warning("Photos de facture vers les recus : %s", e)
    db.add(ZekoMessage(conversation_id=c.id, user_id=current_user.id, role="user", content=text, images=names or None))
    if not c.title:
        c.title = text[:80] or "Image"
    c.updated_at = _now()
    c.busy_since, c.stop_requested = _now(), False
    await db.commit()
    user_id, ticket_id = current_user.id, c.ticket_id

    async def produce():
        async with AsyncSessionLocal() as s:
            conv = await _get_conv(s, cid, current_user)
            system, tool_list, ext = await _setup(current_user)
            if ticket_id:
                system += "\n\n" + await _ticket_context(s, ticket_id)
            elif about := await _client_context(s, conv):
                system += "\n\n" + about
            if receipt_note:
                system += (f"\n\nLe programme vient de traiter les images du dernier message : {receipt_note}. Dis-le en une "
                           "phrase ; la dépense se crée après la lecture et la vérification des taxes (ou va « À vérifier »). "
                           "Ne recopie pas les montants toi-même.")
            zeko_tools.FOCUS.set((conv.company_id, conv.contact_id))     # departage les fiches du meme nom (TASK-006.8)
            zeko_tools.TICKET.set(ticket_id)                              # TASK-015.21 : un RDV demandé ici va à ce ticket
            if ticket_id and (tk := await s.get(Ticket, ticket_id)):
                zeko_tools.FOCUS.set((tk.company_id, tk.contact_id))
            messages = [{"role": "system", "content": system}] + _history(conv)

            async def save(role, content, **kw):
                s.add(ZekoMessage(conversation_id=cid, role=role, content=content, **kw))
                await s.commit()

            async for chunk in _turn(s, messages, tool_list, ext, user_id, cid, save, keep_errors=True):
                yield chunk

    return _stream(produce, cid)


@router.get("/journal")
async def journal(limit: int = 50, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    rows = (await db.execute(select(ZekoInvocation).order_by(ZekoInvocation.created_at.desc()).limit(min(limit, 500)))).scalars().all()
    return [{"created_at": r.created_at, "purpose": r.purpose, "model": r.model, "status": r.status, "duration_ms": r.duration_ms,
             "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens, "error": r.error} for r in rows]


@router.get("/models")
async def models(secours: bool = False, _: User = Depends(get_current_user)):
    """Modeles offerts par l'adresse configuree, ou par celle du serveur de secours (liste pour l'ecran Administration)."""
    import httpx
    c = await zeko.config(fresh=True)
    url = c["backup"]["url"] if secours else c["url"]
    if not url:
        return []
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{url}/models")
            r.raise_for_status()
            return sorted(m["id"] for m in r.json().get("data", []))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Modèle injoignable : {str(e)[:200]}")


@router.get("/active")
async def active_server(_: User = Depends(get_current_user)):
    """Serveur que Zeko utilise en ce moment (principal ou secours) et ses modeles (TASK-006.14)."""
    c = await zeko.config(fresh=True)
    url, chat, where = await zeko.pick_server(c, "chat")
    _u, tasks, _w = await zeko.pick_server(c, "tasks")
    return {"serveur": where, "adresse": url, "modele_conversation": chat, "modele_taches": tasks}


@router.get("/external/providers")
async def external_providers(_: User = Depends(get_current_user)):
    return [{"id": k, **v} for k, v in zeko.PROVIDERS.items()]


@router.get("/external/models")
async def external_models(_: User = Depends(get_current_user)):
    """Modeles offerts par l'IA externe configuree (avec sa cle)."""
    import httpx
    e = (await zeko.config(fresh=True))["ext"]
    if not e["key"] or not e["url"]:
        return []
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{e['url']}/models", headers={"Authorization": f"Bearer {e['key']}"})
            r.raise_for_status()
            return sorted(m["id"].removeprefix("models/") for m in r.json().get("data", []))
    except Exception as ex:
        raise HTTPException(status_code=502, detail=f"{e['label']} : liste des modèles indisponible ({str(ex)[:150]})")


@router.post("/external/test")
async def external_test(current_user: User = Depends(get_current_user)):
    """Essai reel de l'IA externe (meme si la case n'est pas encore cochee, du moment qu'une cle est enregistree)."""
    import httpx, time as _t
    e = (await zeko.config(fresh=True))["ext"]
    if not e["key"]:
        raise HTTPException(status_code=400, detail="Aucune clé enregistrée")
    t0 = _t.monotonic()
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(f"{e['url']}/chat/completions", headers={"Authorization": f"Bearer {e['key']}"},
                                  json={"model": e["model"], "messages": [{"role": "user", "content": "Réponds seulement : OK"}]})
        if r.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"{e['label']} a répondu {r.status_code} : {r.text[:200]}")
        return {"ok": True, "reponse": r.json()["choices"][0]["message"].get("content", "")[:200], "secondes": round(_t.monotonic() - t0, 1)}
    except httpx.HTTPError as ex:
        raise HTTPException(status_code=502, detail=f"{e['label']} injoignable : {str(ex)[:150]}")


# ── Zeko dans le fil du ticket (TASK-006.5, 2026-10-18) ─────────────────────
# Philippe : « je croyais que le champ de texte des tickets devait être Zéko aussi ». Le technicien ecrit dans le
# ticket ; quand il demande quelque chose a Zeko, la reponse s'ajoute au fil (auteur « zeko »), interne seulement
# (jamais dans le resume envoye au client). L'historique donne au modele = le fil du ticket lui-meme.

def _ticket_history(t: Ticket) -> list[dict]:
    out, size = [], 0
    for m in reversed(t.messages):
        att = f" [{len(m.attachments)} image(s) jointe(s)]" if m.attachments else ""
        if m.author_kind == "zeko":
            d = {"role": "assistant", "content": m.body}
        elif m.author_kind == "client":
            d = {"role": "user", "content": f"(Réponse du client par courriel) {m.body}{att}"}
        else:
            d = {"role": "user", "content": f"{m.user.full_name if m.user else 'Technicien'} : {m.body}{att}"}
        size += len(d["content"])
        if size > _HISTORY_CHARS and out:
            break
        out.append(d)
    out.reverse()
    return out


_GREETING = ("bonjour", "salut", "allo", "hello", "hi", "re", "rebonjour")


async def _addressed_to_contact(db, t: Ticket) -> str | None:
    """TASK-006.54 (Philippe 2026-12-02) : « Evangelos, est-ce que tu me donnes son courriel… » est écrit au contact,
    pas à Zéko. Le dernier message du technicien commence par le nom d'un contact du ticket suivi d'une virgule ou d'un
    deux-points (« Salut Evangelos, » aussi) -> son nom ; sinon None. Tolère la dictée (« Évangélises »). Vérifié par le
    programme : le modèle prenait la question pour lui et cherchait la cliente dans ERPCRM."""
    import re, difflib
    from app.core.ticket_appointments import ticket_contact_ids
    from app.models.contact import Contact
    last = t.messages[-1] if t.messages else None
    if not last or last.author_kind != "tech":
        return None
    heads = []                  # une ligne qui commence par « Nom, » (le 2026-12-02 : une note, puis « Evangelos, … »)
    for line in _plain(last.body).splitlines():
        m = re.match(r"\s*([^,:]{2,40}?)\s*[,:]", line)
        words = re.findall(r"[a-z]+", m.group(1)) if m else []
        if words and words[0] in _GREETING:
            words = words[1:]
        if 1 <= len(words) <= 2 and "zeko" not in words:
            heads.append(" ".join(words))
    if not heads:
        return None
    for cid in await ticket_contact_ids(db, t):
        c = await db.get(Contact, cid)
        if not c:
            continue
        for n in {_plain(c.first_name), _plain(c.last_name), _plain(f"{c.first_name} {c.last_name}")}:
            n = n.strip()
            if len(n) > 2 and any(difflib.SequenceMatcher(None, h, n).ratio() >= 0.75 for h in heads):
                return f"{c.first_name} {c.last_name}".strip()
    return None


def _repeats(t: Ticket, text: str) -> bool:
    """TASK-006.54 : « il se tait ou essaie quelque chose d'autre » -- une réponse presque pareille à une réponse de Zéko
    déjà dans ce fil n'est pas gardée (le 2026-12-02 il a reposé 3 fois la même question malgré deux corrections)."""
    import difflib
    new = _plain(text)
    return bool(new.strip()) and any(difflib.SequenceMatcher(None, new, _plain(m.body)).ratio() >= 0.6
                                     for m in t.messages if m.author_kind == "zeko")


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")


def _invented(text: str, messages: list) -> bool:
    """TASK-006.54 : un courriel ou un téléphone dans la réponse qui n'est nulle part dans ce que Zéko a reçu (consigne,
    fil du ticket, résultats d'outils) est inventé. Rejeu du 2026-12-02 : « linda.nadeau@gestionnadeau.com », qui
    n'existe nulle part. Vérifié par le programme : la réponse n'est pas montrée."""
    known = " ".join(_text(m.get("content")) for m in messages)
    emails = {e.lower().rstrip(".") for e in _EMAIL.findall(known)}
    phones = {re.sub(r"\D", "", p)[-10:] for p in _PHONE.findall(known)}
    return (any(e.lower().rstrip(".") not in emails for e in _EMAIL.findall(text or ""))
            or any(re.sub(r"\D", "", p)[-10:] not in phones for p in _PHONE.findall(text or "")))


@router.post("/tickets/{ticket_id}/reply")
async def ticket_reply(ticket_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Zeko repond dans le fil du ticket au dernier message du technicien."""
    if not await zeko.enabled():
        raise HTTPException(status_code=400, detail="Zéko n'est pas configuré (Administration → Zéko)")
    if not await db.get(Ticket, ticket_id):
        raise HTTPException(status_code=404, detail="Ticket introuvable")
    user_id = current_user.id

    async def produce():
        async with AsyncSessionLocal() as s:
            t = (await s.execute(select(Ticket).options(
                selectinload(Ticket.company), selectinload(Ticket.messages).selectinload(TicketMessage.user),
                selectinload(Ticket.messages).selectinload(TicketMessage.attachments)).where(Ticket.id == ticket_id))).scalar_one()
            if await _addressed_to_contact(s, t):    # écrit au contact du ticket : Zéko se tait (TASK-006.54)
                yield _sse({"type": "fin"})
                return
            system, tool_list, ext = await _setup(current_user)
            system += (f"\n\nTu es dans le fil du ticket {zeko_tools.ticket_no(t)} « {t.title} » du client {t.company.name} "
                       f"(statut {zeko_tools.STATUS_FR.get(t.status, t.status)}). Le technicien y note son intervention ; réponds à son dernier message. "
                       f"Si c'est une simple note (ce qu'il fait, où il en est), réponds en UNE courte phrase naturelle, sans consulter "
                       f"d'outil (ex. « Parfait, tu es arrivé chez le client. »), avec au besoin une seule suggestion utile. "
                       f"Si c'est une question ou une demande, réponds vraiment, en consultant ERPCRM au besoin. "
                       f"Ce fil est interne : le client ne voit pas tes réponses. "
                       # TASK-006.25 : il inventait « le résumé n'est envoyé que si une règle de courriel est configurée »
                       f"Les boutons du ticket « En attente d'une réponse », « Envoyer le résumé » et « Fermer » envoient eux-mêmes au "
                       f"client un courriel avec toute l'histoire du ticket ; les notes du technicien y sont réécrites pour le client "
                       f"et le courriel part dès que ce texte est prêt ; aucune règle de courriel n'est nécessaire. Ne dis jamais "
                       f"autre chose sur ces courriels. "
                       # TASK-006.54
                       f"Tu restes dans la compagnie de ce ticket : ne cherche ni ne propose aucune autre compagnie, sauf si le "
                       f"technicien te le demande lui-même. Une personne ou une entreprise nommée dans la demande du client mais "
                       f"absente d'ERPCRM (le client d'un partenaire) est normale : ne la cherche pas. Ne repose jamais une "
                       f"question à laquelle le technicien a déjà répondu ou qu'il a écartée : s'il te corrige, essaie autre "
                       f"chose ou réponds seulement « Compris. ».")
            if t.description:
                system += f"\nDemande initiale : {t.description[:800]}"
            system += "\n" + await _ticket_people(s, t)
            # TASK-015.21 : le client et le contact du ticket (avant, Zeko ne les avait pas et prenait le technicien)
            zeko_tools.FOCUS.set((t.company_id, t.contact_id))
            zeko_tools.TICKET.set(t.id)
            last = t.messages[-1] if t.messages else None
            zeko_tools.ASKED.set(last.body if last and last.author_kind == "tech" else "")
            messages = [{"role": "system", "content": system}] + _ticket_history(t)

            kept = {}

            async def save(role, content, **kw):
                # TASK-006.54 : réponse répétée ou avec un courriel/téléphone inventé -> ni gardée ni montrée (Zéko se tait)
                if role == "assistant" and content and not kw.get("tool_calls") and not _repeats(t, content) \
                        and not _invented(content, messages):
                    s.add(TicketMessage(ticket_id=ticket_id, user_id=None, author_kind="zeko", body=content))
                    await s.commit()
                    kept["ok"] = True

            # le texte est retenu jusqu'à la fin (réponses courtes) : rien d'inventé ou de répété ne s'affiche, même un instant
            held = []
            async for chunk in _turn(s, messages, tool_list, ext, user_id, None, save):
                kind = json.loads(chunk[6:]).get("type") if chunk.startswith("data: ") else None
                if kind == "texte":
                    held.append(chunk)
                    continue
                if kind == "outil":
                    held = []                 # texte écrit avant un outil : l'écran l'efface aussi
                if kind == "fin" and kept.get("ok"):
                    for h in held:
                        yield h
                yield chunk

    return _stream(produce)


# ── Ce que Zeko a appris (TASK-006.5 etape 3) : visible, modifiable, supprimable ─────────────────────────────

class RuleIn(BaseModel):
    description: str | None = None
    is_active: bool | None = None


@router.get("/rules")
async def list_rules(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.zeko import ZekoRule
    from app.models.company import Company
    rows = (await db.execute(select(ZekoRule, Company.name, User.full_name).outerjoin(Company, Company.id == ZekoRule.company_id)
                             .outerjoin(User, User.id == ZekoRule.created_by).order_by(ZekoRule.created_at.desc()))).all()
    return [{"id": str(r.id), "kind": r.kind, "company_name": c, "company_id": str(r.company_id) if r.company_id else None,
             "sender_email": r.sender_email, "description": r.description, "is_active": r.is_active, "created_by": u,
             "created_at": r.created_at} for r, c, u in rows]


@router.put("/rules/{rid}")
async def update_rule(rid: uuid.UUID, payload: RuleIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.zeko import ZekoRule
    r = await db.get(ZekoRule, rid)
    if not r:
        raise HTTPException(status_code=404, detail="Introuvable")
    if payload.description is not None and payload.description.strip():
        r.description = payload.description.strip()[:2000]
    if payload.is_active is not None:
        r.is_active = payload.is_active
    await db.commit()
    return {"ok": True}


@router.delete("/rules/{rid}", status_code=204)
async def delete_rule(rid: uuid.UUID, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.zeko import ZekoRule
    r = await db.get(ZekoRule, rid)
    if r:
        await db.delete(r)
        await db.commit()



# ── Propositions de Zeko : avis de paiement trouves dans les courriels (TASK-042.13) ─────────────────────────

@router.get("/proposals")
async def list_proposals(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.models.zeko import ZekoProposal, ZekoMailScan
    from app.models.mailbox import MailMessage, Mailbox
    from app.models.bank_account import BankTransaction
    from app.models.company import Company
    from app.core import zeko_payments as zp
    rows = (await db.execute(select(ZekoProposal, MailMessage, BankTransaction, Company.name)
                             .outerjoin(MailMessage, MailMessage.id == ZekoProposal.mail_message_id)
                             .outerjoin(BankTransaction, BankTransaction.id == ZekoProposal.bank_transaction_id)
                             .outerjoin(Company, Company.id == ZekoProposal.company_id)
                             .where(ZekoProposal.status.in_(("proposee", "a_corriger", "sans_depot")))
                             .order_by(ZekoProposal.paid_on.desc().nulls_last()))).all()
    bx = await zp.boxes(db)
    base = select(func.count()).select_from(MailMessage).join(Mailbox, Mailbox.id == MailMessage.mailbox_id).where(
        func.lower(Mailbox.email).in_(bx), MailMessage.direction == "in",
        func.lower(func.coalesce(MailMessage.from_email, "")).not_in(zp.SKIP_SENDERS))
    total = (await db.execute(base)).scalar_one()
    done = (await db.execute(base.where(MailMessage.id.in_(select(ZekoMailScan.mail_message_id))))).scalar_one()
    found = (await db.execute(select(func.count()).select_from(ZekoMailScan).where(ZekoMailScan.result == "paiement"))).scalar_one()
    return {"boxes": bx, "scanned": done, "total": total, "notices": found, "items": [{
        "id": str(p.id), "status": p.status, "amount": p.amount, "company_id": str(p.company_id) if p.company_id else None, "company_name": c,
        "allocations": json.loads(p.allocations or "[]"), "explanation": p.explanation, "evidence": p.evidence,
        "mail": {"from": m.from_email, "name": m.from_name, "subject": m.subject, "date": m.sent_at, "id": str(m.id)} if m else None,
        "deposit": {"id": str(t.id), "date": t.posted_date, "amount": float(t.amount), "payee": t.payee, "status": t.status,
                    "account_id": str(t.account_id)} if t else None,
    } for p, m, t, c in rows]}


async def _accept(db, p, user_id) -> str | None:
    """Accepte une proposition : tout est revérifié au moment d'accepter. Retourne une erreur, ou None."""
    from app.models.bank_account import BankTransaction
    from app.models.invoice import Invoice
    from app.core.bank_matching import invoice_balances
    from app.api.v1.endpoints import bank
    from decimal import Decimal
    if p.status != "proposee":
        return "Cette proposition n'est pas prête"
    tx = await db.get(BankTransaction, p.bank_transaction_id) if p.bank_transaction_id else None
    if not tx or tx.status != "unclassified":
        return "Le dépôt n'est plus libre"
    allocs = json.loads(p.allocations or "[]")
    settled = await invoice_balances(db, [uuid.UUID(a["invoice_id"]) for a in allocs])
    for a in allocs:
        inv = await db.get(Invoice, uuid.UUID(a["invoice_id"]))
        if not inv or Decimal(str(a["amount"])) > Decimal(inv.total) - Decimal(settled.get(inv.id, 0)) + Decimal("0.004"):
            return f"{a['number']} n'a plus assez de solde"
    if abs(sum(float(a["amount"]) for a in allocs) - float(tx.amount)) > 0.004:
        return "Les montants ne concordent plus avec le dépôt"
    await bank.match_transaction(tx.id, bank.MatchIn(allocations=[bank.AllocIn(invoice_id=uuid.UUID(a["invoice_id"]), amount=float(a["amount"])) for a in allocs],
                                                     remember_payee=False), db, None)
    p.status, p.decided_by, p.decided_at = "acceptee", user_id, datetime.now(timezone.utc)
    await db.commit()
    return None


@router.post("/proposals/{pid}/accept")
async def accept_proposal(pid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.zeko import ZekoProposal
    p = await db.get(ZekoProposal, pid)
    if not p:
        raise HTTPException(status_code=404, detail="Proposition introuvable")
    err = await _accept(db, p, current_user.id)
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True}


@router.post("/proposals/accept-all")
async def accept_all(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.zeko import ZekoProposal
    ok, errors = 0, []
    for p in (await db.execute(select(ZekoProposal).where(ZekoProposal.status == "proposee"))).scalars().all():
        err = await _accept(db, p, current_user.id)
        if err:
            await db.rollback()
            errors.append(err)
        else:
            ok += 1
    return {"accepted": ok, "errors": errors}


@router.post("/proposals/{pid}/refuse")
async def refuse_proposal(pid: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.zeko import ZekoProposal
    p = await db.get(ZekoProposal, pid)
    if not p:
        raise HTTPException(status_code=404, detail="Proposition introuvable")
    p.status, p.decided_by, p.decided_at = "refusee", current_user.id, datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True}


@router.post("/proposals/recheck")
async def recheck_proposals(_: User = Depends(get_current_user)):
    from app.core import zeko_payments as zp
    return {"changed": await zp.recheck_all()}
