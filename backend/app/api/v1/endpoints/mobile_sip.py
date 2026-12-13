"""Poste SIP dans l'app mobile (TASK-064 point 2, Philippe 2026-12-10 : « on commence le point 2 avec ton idée »).

Le téléphone (navigateur, JsSIP + WebRTC) ne peut pas ouvrir lui-même une connexion vers l'adresse IP du UCM : le
certificat du UCM est auto-signé et le navigateur refuse sans recours. La signalisation SIP passe donc par ERPCRM, qui a
un vrai certificat (portail.simpleip.tel) et qui est sur le même réseau que le UCM :
    téléphone --wss--> /api/v1/mobile/sip-ws (ERPCRM, jeton de l'employé) --wss--> {serveur VoIP}/ws (UCM, réseau interne)
La voix, elle, ne passe pas par ERPCRM : WebRTC essaie à chaque appel les adresses du UCM (privée à la maison/au bureau,
publique 142.x en LTE) et garde la première qui répond. Le serveur VoIP vient d'Admin -> Intégrations (pas d'IP en dur).
"""
from __future__ import annotations

import asyncio
import logging
import ssl
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from jose import JWTError
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import get_current_user
from app.core.config import settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.security import decode_token
from app.models.mobile import MobileSipAccount
from app.models.user import User

log = logging.getLogger(__name__)
router = APIRouter()
WS_PATH = "/api/v1/mobile/sip-ws"


async def _ucm(db, user) -> dict:
    from app.core.voip_calls import server_for
    try:
        return await server_for(db, user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/sip/config")
async def sip_config(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Ce qu'il faut au téléphone pour s'enregistrer : poste, mot de passe (à son propriétaire seulement, en HTTPS),
    domaine SIP du serveur, chemin du relais, serveurs STUN (pour que la voix trouve son chemin hors du réseau)."""
    from app.core.crypto import decrypt
    acc = await db.get(MobileSipAccount, user.id)
    if not acc or not user.voip_extension:      # réglé par l'administrateur : Admin › Utilisateurs (poste + mot de passe SIP)
        return {"configured": False, "extension": user.voip_extension}
    s = await _ucm(db, user)
    from app.core.voip_servers import turn_ice_servers
    try:                                           # relais de voix (TURN) si réglé : la voix passe hors du bureau
        relay = await turn_ice_servers(s)
    except Exception as e:                         # sans relais, le poste marche quand même (voix directe)
        log.warning("SIP %s : relais de voix indisponible (%s)", user.voip_extension, e)
        relay = []
    return {"configured": True, "extension": user.voip_extension, "password": decrypt(acc.password_enc),
            "domain": urlparse(s["base_url"]).hostname, "ws_path": WS_PATH, "display_name": user.full_name,
            "ice_servers": [{"urls": u} for u in settings.SIP_STUN_URLS] + relay, "server": s.get("name")}


class DiagIn(BaseModel):
    events: list[dict]


@router.post("/sip/diag")
async def sip_diag(payload: DiagIn, user: User = Depends(get_current_user)):
    """Ce que le téléphone a vécu de son côté (2026-12-11, essai sur LTE : des connexions au relais qui n'arrivaient
    jamais au serveur) : tentative, connecté, coupé (code), enregistré, réseau du téléphone. Envoyé par HTTP (qui passe
    même quand le relais ne passe pas) ; écrit au journal comme les lignes « SIP 221 » du relais. Jamais de mot de passe."""
    ext = user.voip_extension or "?"
    for ev in payload.events[:30]:
        clean = {k: str(v)[:400] for k, v in ev.items() if k in ("at", "event", "code", "reason", "ms", "online", "net", "visible")}
        log.warning("SIP %s app : %s", ext, " ".join(f"{k}={v}" for k, v in clean.items()))
    return {"ok": True}


@router.get("/caller")
async def caller(number: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Qui appelle (écran d'appel entrant) : contact, compagnie, ticket en cours, factures en souffrance (TASK-012.5)."""
    from app.core.caller_card import card, fmt_phone
    from app.core.voip_calls import match_caller
    ids = await match_caller(db, number) if number else (None, None)
    return {"number": number, "number_fmt": fmt_phone(number), **await card(db, *ids)}


_KEEP = ("from:", "to:", "cseq:", "reason:", "warning:", "contact:", "user-agent:", "server:")


def _trace(ext, way, data):
    """Journal du relais (diagnostic du premier vrai appel, 2026-12-10) : la 1re ligne de chaque message SIP et quelques
    en-têtes utiles. Jamais les en-têtes d'authentification ni le corps (SDP). Les OPTIONS de maintien ne sont pas notés."""
    if not isinstance(data, str) or not data.strip():
        return
    lines = data.split("\r\n")
    first = lines[0]
    # maintien (OPTIONS) et sa réponse : reconnus par la méthode du CSeq (2026-12-11 : le test précédent cherchait
    # « OPTIONS » dans tous les en-têtes et cachait aussi le 200 OK de l'appel, qui l'a dans « Allow: »)
    cseq = next((l for l in lines[1:] if l.lower().startswith("cseq:")), "")
    if first.startswith("OPTIONS") or cseq.rstrip().upper().endswith(" OPTIONS"):
        return
    keep = [l for l in lines[1:] if l.lower().startswith(_KEEP)]
    sdp = data.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in data else ""
    cands = [l.split()[4] + ":" + l.split()[5] + " " + l.split()[7] for l in sdp.split("\r\n") if l.startswith("a=candidate") and len(l.split()) > 7]
    conn = [l for l in sdp.split("\r\n") if l.startswith(("c=", "m=audio"))]
    log.warning("SIP %s %s %s | %s%s", ext, way, first, " | ".join(keep)[:600],
                (" | SDP " + " ".join(conn + cands[:6])) if sdp else "")


def _private(ip: str) -> bool:
    import ipaddress
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def _publicize(data, pub: str | None):
    """Voix hors du bureau (2026-12-11, premier vrai essai) : le UCM n'annonce que son adresse privée (192.168.x) dans ses
    candidats ICE ; un cellulaire en LTE ne peut pas la joindre. Pour chaque candidat privé du UCM, on ajoute le même
    port sur l'adresse publique du bureau (Admin › Intégrations › Serveur VoIP › Adresse publique ; ports RTP redirigés
    vers le UCM). Le cellulaire garde celui qui répond : privé au bureau, public ailleurs (idée de Philippe 2026-12-10)."""
    if not pub or not isinstance(data, str) or "a=candidate" not in data or "\r\n\r\n" not in data:
        return data
    head, body = data.split("\r\n\r\n", 1)
    out, added = [], 0
    for line in body.split("\r\n"):
        out.append(line)
        p = line.split()
        if line.startswith("a=candidate:") and len(p) >= 8 and p[2].lower() == "udp" and p[7] == "host" and _private(p[4]):
            out.append(f"a=candidate:{p[0][12:]}9 {p[1]} {p[2]} {max(int(p[3]) - 1000, 1)} {pub} {p[5]} typ srflx raddr {p[4]} rport {p[5]}")
            added += 1
    if not added:
        return data
    body = "\r\n".join(out)
    lines = [l for l in head.split("\r\n") if not l.lower().startswith(("content-length:", "l:"))]
    lines.append(f"Content-Length: {len(body.encode())}")
    return "\r\n".join(lines) + "\r\n\r\n" + body


def _unregister_msg(last: str, cseq: int, auth: str = "") -> str:
    """Le dernier REGISTER du cellulaire, refait avec expiration 0 (même Contact, même connexion au UCM)."""
    import re
    import uuid
    head = last.split("\r\n\r\n", 1)[0]
    out = []
    for line in head.split("\r\n"):
        low = line.lower()
        if low.startswith(("authorization:", "proxy-authorization:", "content-length:", "l:", "expires:")):
            continue
        if low.startswith(("via:", "v:")):
            line = re.sub(r"branch=[^;\s]+", f"branch=z9hG4bK{uuid.uuid4().hex[:12]}", line)
        elif low.startswith("cseq:"):
            line = f"CSeq: {cseq} REGISTER"
        elif low.startswith(("contact:", "m:")):
            line = re.sub(r";expires=\d+", "", line) + ";expires=0"
        out.append(line)
    return "\r\n".join(out) + f"\r\nExpires: 0\r\n{auth}Content-Length: 0\r\n\r\n"


def _digest(challenge: str, method: str, uri: str, user: str, pwd: str) -> str:
    import hashlib
    import re
    import uuid
    md5 = lambda x: hashlib.md5(x.encode()).hexdigest()   # noqa: E731
    h = next((l for l in challenge.split("\r\n") if l.lower().startswith(("www-authenticate:", "proxy-authenticate:"))), "")
    hdr = "Proxy-Authorization" if h.lower().startswith("proxy") else "Authorization"
    realm, nonce = re.search(r'realm="([^"]*)"', h), re.search(r'nonce="([^"]*)"', h)
    if not realm or not nonce:
        return ""
    realm, nonce = realm.group(1), nonce.group(1)
    ha1, ha2 = md5(f"{user}:{realm}:{pwd}"), md5(f"{method}:{uri}")
    if re.search(r'qop="?[^"]*auth', h):
        cn = uuid.uuid4().hex[:8]
        resp = md5(f"{ha1}:{nonce}:00000001:{cn}:auth:{ha2}")
        return (f'{hdr}: Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{resp}", '
                f'algorithm=MD5, qop=auth, nc=00000001, cnonce="{cn}"\r\n')
    return f'{hdr}: Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{md5(f"{ha1}:{nonce}:{ha2}")}", algorithm=MD5\r\n'


async def _release(upstream, last: str, ext: str, pwd: str):
    """Libère la place du cellulaire sur le poste dès qu'il se déconnecte (2026-12-11 : le UCM refusait « 403 Max
    configured contacts reached » : poste 221 limité à 2 enregistrements, l'ancien restait 5 min après chaque
    reconnexion de l'app). Sur la MÊME connexion au UCM, sinon il ne reconnaît pas le Contact."""
    import re
    uri = last.split(" ", 2)[1]
    cseq = int((re.search(r"(?im)^cseq:\s*(\d+)", last) or [0, "1"])[1]) + 50
    try:
        await upstream.send(_unregister_msg(last, cseq))
        for _ in range(6):
            r = await asyncio.wait_for(upstream.recv(), 3)
            if not isinstance(r, str) or not r.startswith("SIP/2.0") or "REGISTER" not in (re.search(r"(?im)^cseq:.*$", r) or [""])[0]:
                continue
            code = r.split(" ", 2)[1]
            if code in ("401", "407"):
                cseq += 1
                await upstream.send(_unregister_msg(last, cseq, _digest(r, "REGISTER", uri, ext, pwd)))
                continue
            if code.startswith("1"):
                continue
            log.warning("SIP %s : place du cellulaire libérée (%s)", ext, r.split("\r\n")[0])
            return
    except Exception as e:   # noqa: BLE001 -- au pire, l'enregistrement expire tout seul (5 min)
        log.warning("SIP %s : libération non confirmée : %s", ext, e)


@router.websocket("/sip-ws")
async def sip_ws(ws: WebSocket, token: str = ""):
    """Relais SIP-sur-WebSocket : employé connecté avec un poste entré -> WebSocket du UCM (réseau interne)."""
    import websockets
    try:
        uid = decode_token(token).get("sub")
    except (JWTError, AttributeError):
        await ws.close(code=4401)
        return
    async with AsyncSessionLocal() as db:
        user = await db.get(User, uid) if uid else None
        acc = await db.get(MobileSipAccount, user.id) if user and user.is_active else None
        if not acc:
            await ws.close(code=4403)
            return
        try:
            from app.core.voip_calls import server_for
            s = await server_for(db, user)
        except ValueError:
            await ws.close(code=4404)
            return
    u = urlparse(s["base_url"])
    target = f"wss://{u.hostname}:{u.port or 443}/ws"
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE        # UCM interne, certificat auto-signé
    try:
        upstream = await websockets.connect(target, ssl=ctx, subprotocols=["sip"], open_timeout=8, ping_interval=20, max_size=2**20)
    except Exception as e:   # noqa: BLE001
        log.warning("Relais SIP : UCM injoignable (%s) : %s", target, e)
        await ws.close(code=4502)
        return
    await ws.accept(subprotocol="sip")
    ext = user.voip_extension
    pub = (s.get("public_address") or "").strip() or None
    log.warning("SIP %s : relais ouvert vers %s", ext, target)
    reg = {"last": None}          # dernier REGISTER du cellulaire (pour libérer sa place à la déconnexion)

    seen_calls = set()

    async def _note_outgoing(data):
        """Historique des appels de l'app : 1er INVITE d'un appel (sans tag dans To ; le 2e, authentifié, a le même Call-ID)."""
        import re
        head = data.split("\r\n\r\n", 1)[0]
        cid = (re.search(r"(?im)^(?:call-id|i):\s*(\S+)", head) or [None, None])[1]
        to = (re.search(r"(?im)^(?:to|t):.*$", head) or [""])[0]
        num = (re.match(r"INVITE sip:([^@;>\s]+)", head) or [None, None])[1]
        if not cid or cid in seen_calls or ";tag=" in to or not num:
            return
        seen_calls.add(cid)
        try:
            from app.core.caller_card import log_outgoing
            await log_outgoing(user.id, ext, num)
        except Exception as e:   # noqa: BLE001 -- l'historique ne doit jamais bloquer l'appel
            log.warning("SIP %s : appel sortant non noté : %s", ext, e)

    async def phone_to_ucm():
        while True:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                return
            data = m.get("text") if m.get("text") is not None else m.get("bytes")
            _trace(ext, "->", data)
            if isinstance(data, str) and data.startswith("INVITE "):
                await _note_outgoing(data)
            if isinstance(data, str) and data.startswith("REGISTER "):
                import re
                exp = re.search(r"(?im)^expires:\s*(\d+)", data) or re.search(r";expires=(\d+)", data)
                reg["last"] = None if exp and exp.group(1) == "0" else data
            await upstream.send(data)

    async def ucm_to_phone():
        async for m in upstream:
            m = _publicize(m, pub)
            _trace(ext, "<-", m)
            await (ws.send_text(m) if isinstance(m, str) else ws.send_bytes(m))

    tasks = [asyncio.create_task(phone_to_ucm()), asyncio.create_task(ucm_to_phone())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        log.warning("SIP %s : relais fermé", ext)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if reg["last"]:
            from app.core.crypto import decrypt
            await _release(upstream, reg["last"], ext, decrypt(acc.password_enc))
        await upstream.close()
        try:
            await ws.close()
        except RuntimeError:
            pass
