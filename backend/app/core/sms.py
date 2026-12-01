"""Textos sortants (TASK-047.20, GO de Philippe 2026-11-19 ; demande d'origine TASK-047.12 : « on va régler les textos
avec les API de ScopServ, on changera pour les miens quand j'aurai les services avec l'ISP »).

Un seul point d'entrée, `send(db, numero, texte)`, pour que le fournisseur se change sans toucher aux appelants.
Fournisseur actuel : ScopChat (ScopServ) -- clé de canal `sck_chn_…` (permission messages:send), POST
{base_url}/channel-api/messages. Réglages : Administration -> Intégrations (app_settings « sms_config », clé chiffrée).
"""
import json
import re

import httpx

KEY = "sms_config"
PROVIDERS = {"scopchat": "ScopChat (ScopServ)"}
DEFAULT_URL = {"scopchat": "https://scopchat.com/api/v1"}


async def _raw(db) -> dict:
    from app.api.v1.endpoints.settings import get_setting
    try:
        return json.loads(await get_setting(db, KEY) or "{}")
    except (TypeError, ValueError):
        return {}


async def public(db) -> dict:
    """Ce que l'écran voit : jamais la clé, seulement si elle est là et ses 4 derniers caractères."""
    c = await _raw(db)
    p = c.get("provider") or "scopchat"
    return {"provider": p, "providers": PROVIDERS, "base_url": c.get("base_url") or DEFAULT_URL[p],
            "has_key": bool(c.get("api_key") or c.get("login_password")), "key_hint": c.get("key_hint") or "",
            "mode": "clé" if c.get("api_key") else "utilisateur" if c.get("login_password") else "",
            "channel": c.get("channel_name") if c.get("channel_number") and c.get("channel_number") in (c.get("channel_name") or "")
                       else " ".join(x for x in (c.get("channel_name"), c.get("channel_number")) if x)}


async def save(db, data: dict) -> dict:
    from app.api.v1.endpoints.settings import set_setting
    from app.core.crypto import encrypt
    c = await _raw(db)
    p = data.get("provider") or "scopchat"
    if p not in PROVIDERS:
        raise ValueError("Fournisseur de textos inconnu")
    url = str(data.get("base_url") or DEFAULT_URL[p]).strip().rstrip("/")
    if not url.startswith("https://"):
        raise ValueError("L'adresse de l'API commence par https://")
    c.update(provider=p, base_url=url)
    key = str(data.get("api_key") or "").strip()
    if data.get("remove_key"):
        for k in ("api_key", "key_hint", "login_user", "login_password", "channel_id", "channel_name", "channel_number"):
            c.pop(k, None)
        _TOKEN.clear()
    elif key:                                      # vide = on garde la clé déjà enregistrée
        if " " in key or len(key) < 12:
            raise ValueError("Clé invalide")
        c.update(api_key=encrypt(key), key_hint=key[-4:])
    await set_setting(db, KEY, json.dumps(c))
    await db.commit()
    return await public(db)


def normalize(number: str) -> str | None:
    """Numéro nord-américain -> +1XXXXXXXXXX ; autre numéro déjà écrit avec + gardé tel quel."""
    s = str(number or "").strip()
    d = re.sub(r"\D", "", s)
    if len(d) == 10:
        return "+1" + d
    if len(d) == 11 and d.startswith("1"):
        return "+" + d
    if s.startswith("+") and 8 <= len(d) <= 15:
        return "+" + d
    return None


async def configured(db) -> bool:
    c = await _raw(db)
    return bool(c.get("api_key") or c.get("login_password"))


_TOKEN: dict = {}       # jeton de connexion ScopChat gardé en mémoire (mode utilisateur) : une connexion par jeton, pas par texto


def _why(r) -> str:
    try:
        j = r.json()
        w = j.get("message") or j.get("errors") or j.get("error") or str(j)[:150]
    except ValueError:
        w = r.text[:150]
    return f"refusé ({r.status_code}) : {w}"


async def _send_as_user(c: dict, to: str, text: str) -> tuple[bool, str]:
    """Mode utilisateur (Philippe 2026-11-19 : son utilisateur n'a pas le droit de créer une clé) : connexion avec son
    utilisateur, puis POST /messages/send (channel_id, recipient, message) ; reconnexion une fois si le jeton a expiré."""
    from app.core.crypto import decrypt
    base = (c.get("base_url") or DEFAULT_URL["scopchat"]).rstrip("/")
    try:
        pw = decrypt(c["login_password"])
    except Exception:                               # noqa: BLE001
        return False, "mot de passe illisible : reconnecte ScopChat"
    async with httpx.AsyncClient(timeout=25) as client:
        for attempt in (1, 2):
            if not _TOKEN.get("t") or attempt == 2:
                r = await client.post(f"{base}/login", json={"username": c["login_user"], "password": pw})
                if r.status_code >= 300:
                    return False, "ScopChat refuse l'utilisateur ou le mot de passe enregistré : reconnecte ScopChat"
                _TOKEN["t"] = _token_of(r.json())
            r = await client.post(f"{base}/messages/send", headers={"Authorization": f"Bearer {_TOKEN['t']}"},
                                  # multipart/form-data, comme la doc l'exige (champs texte sans fichier)
                                  files=[("channel_id", (None, c["channel_id"])), ("recipient", (None, to)), ("message", (None, text))])
            if r.status_code == 401 and attempt == 1:
                continue
            if r.status_code < 300:
                return True, "envoyé"
            if r.status_code == 403:
                return False, "ScopChat refuse l'envoi sur ce numéro (droit manquant ou destinataire bloqué)"
            return False, _why(r)
    return False, "envoi impossible"


async def send(db, number: str, text: str) -> tuple[bool, str]:
    """Envoie un texto. Retourne (envoyé, détail lisible) -- n'échoue jamais par une exception."""
    from app.core.crypto import decrypt
    c = await _raw(db)
    if not c.get("api_key") and not c.get("login_password"):
        return False, "textos non configurés (Administration → Intégrations)"
    to = normalize(number)
    if not to:
        return False, f"numéro invalide : {number}"
    if not c.get("api_key"):
        try:
            return await _send_as_user(c, to, text)
        except httpx.HTTPError as e:
            return False, f"ScopChat injoignable ({e.__class__.__name__})"
    try:
        key = decrypt(c["api_key"])
    except Exception:                               # noqa: BLE001 -- clé de chiffrement changée
        return False, "clé illisible : entre-la de nouveau"
    url = (c.get("base_url") or DEFAULT_URL["scopchat"]).rstrip("/") + "/channel-api/messages"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(url, headers={"X-API-Key": key}, json={"recipient": to, "message": text})
    except httpx.HTTPError as e:
        return False, f"ScopChat injoignable ({e.__class__.__name__})"
    if r.status_code < 300:
        return True, "envoyé"
    return False, {401: "clé refusée (invalide, expirée ou révoquée)", 403: "permission messages:send manquante, ou numéro bloqué",
                   429: "limite atteinte (trop d'envois ou quota du mois)"}.get(r.status_code) or _why(r)


def _find(obj, test):
    """Premiere chaine qui passe `test` dans une reponse JSON (le format exact de la reponse n'est pas documente)."""
    if isinstance(obj, str):
        return obj if test(obj) else None
    if isinstance(obj, dict):
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            r = _find(v, test)
            if r:
                return r
    return None


def _token_of(j) -> str | None:
    for src in (j, j.get("data") if isinstance(j, dict) else None):
        if isinstance(src, dict):
            for k in ("token", "accessToken", "access_token"):
                if isinstance(src.get(k), str) and src[k]:
                    return src[k]
    return _find(j, lambda s: s.count(".") == 2 and len(s) > 60 and " " not in s)


def _list(j) -> list:
    if isinstance(j, list):
        return j
    if isinstance(j, dict) and isinstance(j.get("data"), list):
        return j["data"]
    return []


async def _all_channels(client, base: str, h: dict) -> list:
    """Canaux de l'utilisateur et de SON tenant (Philippe 2026-11-19 : administrateur revendeur ACC1974 -- /channels/me
    était vide ; jamais les sous-tenants, ce sont ses clients)."""
    seen, out = set(), []
    def add(lst, tenant=""):
        for x in _list(lst):
            if isinstance(x, dict) and x.get("id") and not x.get("deletedAt") and x["id"] not in seen:
                seen.add(x["id"]); out.append({**x, "_tenant": tenant})
    r = await client.get(f"{base}/channels/me", headers=h)
    if r.status_code < 300:
        add(r.json())
    r = await client.get(f"{base}/tenant/me", headers=h)
    if r.status_code >= 300:
        return out
    me = r.json().get("data", r.json()) if isinstance(r.json(), dict) else {}
    # son tenant seulement : les sous-tenants sont SES CLIENTS (Philippe 2026-11-19 : « ça c'est mes clients, va pas là »)
    tenants = [(me["id"], me.get("name") or "")] if me.get("id") else []
    done = set()
    for tid, name in tenants:
        if tid in done:
            continue
        done.add(tid)
        r = await client.get(f"{base}/channels/tenant/{tid}", headers=h)
        if r.status_code < 300:
            add(r.json(), name)
    return out


async def connect_scopchat(db, username: str, password: str, channel_id: str | None = None, number: str | None = None) -> dict:
    """Philippe 2026-11-19 : « je n'ai aucune idée comment faire une clé » -> il entre son utilisateur et son mot de
    passe ScopChat UNE fois ; ERPCRM se connecte, trouve son canal (son numéro) et crée lui-même la clé de canal
    (messages:send + messages:read) ; seule la clé est gardée (chiffrée). Si ScopChat refuse de créer la clé (403, son cas),
    le mot de passe est gardé chiffré et chaque envoi se connecte avec (mode utilisateur, `_send_as_user`).
    Plusieurs canaux et aucun choisi -> {"channels": [...]} pour que l'écran demande lequel."""
    from app.core.crypto import encrypt
    from app.api.v1.endpoints.settings import set_setting
    c = await _raw(db)
    base = (c.get("base_url") or DEFAULT_URL["scopchat"]).rstrip("/")
    if not username.strip() or not password:
        raise ValueError("Entre ton utilisateur et ton mot de passe ScopChat")
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            r = await client.post(f"{base}/login", json={"username": username.strip(), "password": password})
            if r.status_code in (400, 401, 403, 404):
                raise ValueError("ScopChat refuse cet utilisateur ou ce mot de passe")
            r.raise_for_status()
            tok = _token_of(r.json())
            if not tok:
                raise ValueError("ScopChat a accepté la connexion mais n'a pas donné de jeton : avertis Claude")
            h = {"Authorization": f"Bearer {tok}"}
            chans = await _all_channels(client, base, h)
            if not chans:
                raise ValueError("Aucun numéro de textos dans ton tenant ScopChat (seulement chez tes clients) : demande à ScopServ de mettre ton numéro dans ton tenant")
            want = re.sub(r"\D", "", normalize(number) or "") if number else ""
            if want:                                 # le numéro dit par Philippe (ex. 514 282-2009)
                match = [x for x in chans if re.sub(r"\D", "", str(x.get("accountId") or "")).endswith(want[-10:])]
                if not match:
                    raise ValueError(f"Le numéro {number} n'est pas un canal de ton tenant dans ScopChat. Numéros trouvés : "
                                     + (", ".join(str(x.get("accountId") or x.get("name")) for x in chans)))
                chans = match
            if not channel_id and len(chans) > 1:
                return {"channels": [{"id": x["id"], "name": x.get("name") or "", "number": x.get("accountId") or "",
                                      "tenant": x.get("_tenant") or ""} for x in chans]}
            ch = next((x for x in chans if x["id"] == channel_id), None) if channel_id else chans[0]
            # (si aucun canal dans son tenant : message ci-dessus « Aucun canal »)
            if not ch:
                raise ValueError("Canal introuvable")
            r = await client.post(f"{base}/api-keys/channel", headers=h, json={
                "name": "ERPCRM", "description": "Textos envoyés et reçus par ERPCRM", "channel_id": ch["id"],
                "permissions": ["messages:send", "messages:read"]})
            key = None
            if r.status_code < 300:
                key = _find(r.json(), lambda s: s.startswith("sck_"))
            elif r.status_code not in (401, 403):
                r.raise_for_status()
            # 403 : son utilisateur n'a pas le droit de créer une clé (2026-11-19) -> mode utilisateur, sans clé
    except httpx.HTTPError as e:
        raise ValueError(f"ScopChat : {e.__class__.__name__} {getattr(getattr(e, 'response', None), 'status_code', '')}".strip())
    for k in ("api_key", "key_hint", "login_user", "login_password"):
        c.pop(k, None)
    if key:
        c.update(api_key=encrypt(key), key_hint=key[-4:])
    else:           # mot de passe gardé chiffré : seul moyen d'envoyer sans clé
        c.update(login_user=username.strip(), login_password=encrypt(password))
    _TOKEN.clear()
    c.update(provider="scopchat", base_url=base, channel_id=ch["id"],
             channel_name=" — ".join(x for x in (ch.get("_tenant"), ch.get("name")) if x), channel_number=ch.get("accountId") or "")
    await set_setting(db, KEY, json.dumps(c))
    await db.commit()
    return await public(db)
