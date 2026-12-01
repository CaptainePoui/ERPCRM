"""Moteur d'assistance a distance MeshCentral (TASK-060), pilote par ERPCRM. Le client et le technicien ne voient jamais
MeshCentral : ERPCRM cree le groupe de la compagnie, fournit l'agent temporaire a l'application Simple IP et suit la
connexion. Reglages (.env) : MESH_INTERNAL_URL (ex. http://127.0.0.1:4440/assist), MESH_PUBLIC_URL, MESH_USER,
MESH_PASSWORD."""
import asyncio
import base64
import json
import uuid
import httpx
import websockets
from app.core.config import settings

CONSENT_NOTIFY_PRIVACY_BAR = 1 | 64      # avis au client + barre « session en cours » pendant le bureau a distance
AGENT_WIN64 = 4
TEMPORARY = 1                            # installflags : agent temporaire (rien d'installe)


def configured() -> bool:
    return bool(settings.MESH_INTERNAL_URL and settings.MESH_USER and settings.MESH_PASSWORD)


def _ws_url() -> str:
    return settings.MESH_INTERNAL_URL.rstrip("/").replace("http://", "ws://").replace("https://", "wss://") + "/control.ashx"


async def _call(action: dict, want: str | None, timeout: float = 15) -> dict:
    """Envoie une action a la console MeshCentral et attend la reponse `want` (meme responseid) ; want=None : envoie,
    laisse le serveur la traiter, ne lit rien."""
    auth = base64.b64encode(settings.MESH_USER.encode()).decode() + "," + base64.b64encode(settings.MESH_PASSWORD.encode()).decode()
    rid = uuid.uuid4().hex
    async with websockets.connect(_ws_url(), additional_headers={"x-meshauth": auth}, open_timeout=10) as ws:
        await ws.send(json.dumps({**action, "responseid": rid}))
        if want is None:
            await asyncio.sleep(1)
            return {}
        async with asyncio.timeout(timeout):
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("action") == want and (msg.get("responseid") in (rid, None) or want == "nodes"):
                    return msg


async def create_group(name: str) -> str:
    r = await _call({"action": "createmesh", "meshname": name, "meshtype": 2, "desc": "ERPCRM"}, "createmesh")
    if r.get("result") != "ok":
        raise RuntimeError(f"MeshCentral : groupe non cree ({r.get('result')})")
    mesh_id = r["meshid"]
    await _call({"action": "editmesh", "meshid": mesh_id, "consent": CONSENT_NOTIFY_PRIVACY_BAR}, None)
    await add_console_user(mesh_id)
    return mesh_id


async def add_console_user(mesh_id: str) -> None:
    """Le compte de la console (technicien) doit etre membre du groupe pour voir l'appareil (tous les droits)."""
    if settings.MESH_CONSOLE_USER:
        await _call({"action": "addmeshuser", "meshid": mesh_id, "usernames": [settings.MESH_CONSOLE_USER.lower()],
                     "meshadmin": 0xFFFFFFFF}, None)


async def group_nodes(mesh_id: str) -> list[dict]:
    r = await _call({"action": "nodes", "meshid": mesh_id}, "nodes")
    return (r.get("nodes") or {}).get(mesh_id, [])


async def temporary_agent(mesh_id: str) -> bytes:
    """Agent Windows 64 bits temporaire, configure pour ce groupe (lu sur le serveur interne, jamais expose)."""
    short = mesh_id.split("/")[-1]
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.get(settings.MESH_INTERNAL_URL.rstrip("/") + "/meshagents",
                        params={"id": AGENT_WIN64, "meshid": short, "installflags": TEMPORARY})
        r.raise_for_status()
        if len(r.content) < 100_000:
            raise RuntimeError("MeshCentral : agent introuvable")
        return r.content


def login_token(user: str) -> str | None:
    """Jeton de connexion de la console (1 h) : meme format que MeshCentral encodeCookie (AES-256-GCM, cle[:32],
    iv 12 + tag 16 + donnees, base64 avec + -> @ et / -> $) ; {a: 3, u: user/<domaine>/<compte>}."""
    import os, time
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not (settings.MESH_LOGIN_KEY and user):
        return None
    key = bytes.fromhex(settings.MESH_LOGIN_KEY)[:32]
    domain = settings.MESH_INTERNAL_URL.rstrip("/").rsplit("/", 1)[-1]
    data = json.dumps({"a": 3, "u": f"user/{domain}/{user.lower()}", "time": int(time.time())}, separators=(",", ":")).encode()
    iv = os.urandom(12)
    ct = AESGCM(key).encrypt(iv, data, None)            # chiffre + etiquette (16 derniers octets)
    raw = iv + ct[-16:] + ct[:-16]
    return base64.b64encode(raw).decode().replace("+", "@").replace("/", "$")


def console_url(node_id: str) -> str:
    """Bureau a distance de cet appareil, console deja connectee (jeton d'une heure) : aucun mot de passe a entrer."""
    from urllib.parse import quote
    # identifiant tel quel (avec $ et @), comme les liens de la console elle-meme : encode, il n'est pas reconnu
    # connect=1 : le script du pied de page de la console (config.json, domaine assist) clique « Connect » et met le
    # bureau en plein ecran dans la fenetre
    # hide=15 (Philippe 2026-11-17, page plein ecran) : cache l'en-tete, les onglets, le pied de page et les titres de la
    # console -- il ne reste que l'ecran du client et sa barre d'outils
    url = f"{settings.MESH_PUBLIC_URL.rstrip('/')}/?gotonode={node_id.split('/')[-1]}&viewmode=11&hide=15&connect=1"
    tok = login_token(settings.MESH_CONSOLE_USER)
    return url + (f"&login={quote(tok, safe='')}" if tok else "")
