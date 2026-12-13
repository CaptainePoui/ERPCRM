"""Serveurs VoIP externes (Admin → Intégrations → « Serveur VoIP ») : connexion aux API d'un serveur
téléphonique hébergé ailleurs, en lecture pour commencer. Philippe 2026-11-19 : « une section Serveur VoIP… on installe
les API de ScopServ, mais dans un autre futur on pourrait installer les API d'un autre serveur ».

Distinct de SIPV (notre serveur, page « Serveur » / endpoints telephony) : ici, des serveurs de fournisseurs.
Plusieurs serveurs possibles, chacun avec son type (PROVIDERS) ; mot de passe chiffré (core/crypto), jamais renvoyé.

ScopServ (ScopTEL) : API REST {adresse}/api/ ; POST /authenticate {type: "api", user, password} -> jeton, envoyé
ensuite dans l'en-tête X-Access-Token. Utilisateur créé dans ScopTEL : Configuration > Telephony > Configuration >
API Users.

Grandstream UCM (UCM6300…) : API HTTPS {adresse}/api (port 8089 par défaut) ; {"request": {"action": "challenge", user}}
puis login avec token = md5(challenge + mot de passe) -> cookie, envoyé dans chaque requête. À activer dans le UCM :
Intégrations > Configuration API > Paramètres API HTTPS (nouveau) : utilisateur, mot de passe, adresses permises.
Serveur local : certificat souvent auto-signé, donc pas vérifié pour ce type.
"""
import json
import uuid

import httpx

KEY = "voip_servers"
PROVIDERS = {"scoptel": "ScopServ (ScopTEL)", "ucm": "Grandstream UCM"}
_TOKENS: dict = {}          # id du serveur -> jeton (mémoire)


async def _raw(db) -> list[dict]:
    from app.api.v1.endpoints.settings import get_setting
    try:
        v = json.loads(await get_setting(db, KEY) or "[]")
    except (TypeError, ValueError):
        v = []
    return v if isinstance(v, list) else []


async def _write(db, servers: list[dict]):
    from app.api.v1.endpoints.settings import set_setting
    await set_setting(db, KEY, json.dumps(servers))


def _public(s: dict) -> dict:
    return {"id": s["id"], "name": s.get("name") or "", "provider": s.get("provider"),
            "provider_label": PROVIDERS.get(s.get("provider"), s.get("provider")), "base_url": s.get("base_url") or "",
            "username": s.get("username") or "", "has_password": bool(s.get("password")),
            "has_phone_password": bool(s.get("phone_password")), "public_address": s.get("public_address") or "",
            "turn_key_id": s.get("turn_key_id") or "", "has_turn_token": bool(s.get("turn_api_token")),
            "last_test": s.get("last_test")}


async def public(db) -> dict:
    return {"providers": PROVIDERS, "servers": [_public(s) for s in await _raw(db)]}


def _clean_url(v: str) -> str:
    u = (v or "").strip().rstrip("/")
    if u and not u.startswith(("http://", "https://")):
        u = "https://" + u
    if u.endswith("/api"):
        u = u[:-4]
    return u


async def save(db, data: dict) -> dict:
    """Ajoute (sans id) ou modifie un serveur. Mot de passe vide = gardé."""
    from app.core.crypto import encrypt
    servers = await _raw(db)
    sid = data.get("id")
    s = next((x for x in servers if x["id"] == sid), None) if sid else None
    if sid and not s:
        raise ValueError("Serveur introuvable")
    provider = data.get("provider") or (s or {}).get("provider") or "scoptel"
    if provider not in PROVIDERS:
        raise ValueError("Type de serveur inconnu")
    url = _clean_url(data.get("base_url") if data.get("base_url") is not None else (s or {}).get("base_url", ""))
    name = (data.get("name") if data.get("name") is not None else (s or {}).get("name", "")).strip()
    user = (data.get("username") if data.get("username") is not None else (s or {}).get("username", "")).strip()
    if not url:
        raise ValueError("L'adresse du serveur est obligatoire")
    if not user:
        raise ValueError("L'utilisateur API est obligatoire")
    if not s:
        if not data.get("password"):
            raise ValueError("Le mot de passe est obligatoire")
        s = {"id": str(uuid.uuid4())}
        servers.append(s)
    s.update(provider=provider, base_url=url, name=name or url.split("//")[-1].split(":")[0], username=user)
    if data.get("password"):
        s["password"] = encrypt(data["password"])
        s.pop("last_test", None)
    if data.get("public_address") is not None:   # UCM : adresse publique (IP fixe ou nom) pour la voix de l'app cellulaire hors du bureau
        pa = data["public_address"].strip().split("//")[-1].split("/")[0].split(":")[0]
        if pa and (" " in pa or "." not in pa):
            raise ValueError("Adresse publique invalide (ex. : 203.0.113.10 ou voip.exemple.com)")
        s["public_address"] = pa
    if data.get("phone_password"):         # UCM : mot de passe admin des téléphones (bouton « Répondre », API du téléphone)
        s["phone_password"] = encrypt(data["phone_password"])
    elif data.get("remove_phone_password"):
        s.pop("phone_password", None)
    if data.get("turn_key_id") is not None:     # UCM : relais de voix Cloudflare (TURN) pour l'app cellulaire hors du bureau
        s["turn_key_id"] = data["turn_key_id"].strip()
        _TURN.pop(s["id"], None)
    if data.get("turn_api_token"):
        s["turn_api_token"] = encrypt(data["turn_api_token"].strip())
        _TURN.pop(s["id"], None)
    elif data.get("remove_turn"):
        s.pop("turn_api_token", None); s.pop("turn_key_id", None)
        _TURN.pop(s["id"], None)
    _TOKENS.pop(s["id"], None)
    await _write(db, servers)
    return _public(s)


# ------------------------------------------------------------------ relais de voix (TURN Cloudflare)
# 2026-12-13 (Philippe, voix jamais connectée en LTE : 95 demandes vers l'adresse publique du bureau, 0 réponse) :
# le cellulaire et le UCM se rejoignent sur un relais Cloudflare en SORTANT chacun de leur réseau. Le jeton API reste
# chiffré ici ; le cellulaire ne reçoit que des identifiants temporaires (24 h), demandés à Cloudflare par le serveur.
TURN_URL = "https://rtc.live.cloudflare.com/v1/turn/keys/{key}/credentials/generate-ice-servers"
TURN_TTL = 86400
_TURN: dict = {}                                   # id du serveur -> (expire_a, ice_servers)


async def turn_ice_servers(s: dict, fresh: bool = False) -> list[dict]:
    """Serveurs du relais pour WebRTC ([] si pas réglé). Gardés 12 h (valides 24 h). Erreur -> ValueError."""
    import time
    import httpx
    from app.core.crypto import decrypt
    if not s.get("turn_key_id") or not s.get("turn_api_token"):
        return []
    hit = _TURN.get(s["id"])
    if hit and hit[0] > time.time() and not fresh:
        return hit[1]
    async with httpx.AsyncClient(timeout=8) as c:
        r = await c.post(TURN_URL.format(key=s["turn_key_id"]), json={"ttl": TURN_TTL},
                         headers={"Authorization": f"Bearer {decrypt(s['turn_api_token'])}"})
    if r.status_code >= 400:
        raise ValueError(f"Cloudflare a refusé le relais (HTTP {r.status_code}) : vérifie le Turn Token ID et le API Token")
    ice = r.json().get("iceServers") or []
    ice = [ice] if isinstance(ice, dict) else ice
    out = []
    for e in ice:                                  # le port 53 est bloqué par les navigateurs : retiré
        urls = e.get("urls") or []
        urls = [urls] if isinstance(urls, str) else urls
        urls = [u for u in urls if not u.split("?")[0].endswith(":53")]
        if urls:
            out.append({**e, "urls": urls})
    _TURN[s["id"]] = (time.time() + TURN_TTL / 2, out)
    return out


async def remove(db, sid: str):
    servers = [x for x in await _raw(db) if x["id"] != sid]
    _TOKENS.pop(sid, None)
    await _write(db, servers)


async def get(db, sid: str) -> dict:
    s = next((x for x in await _raw(db) if x["id"] == sid), None)
    if not s:
        raise ValueError("Serveur introuvable")
    return s


def _msg(r: httpx.Response) -> str:
    try:
        j = r.json()
        return str(j.get("message") or j.get("error") or j)[:200]
    except ValueError:
        return r.text[:200]


class ScopTel:
    """Client lecture ScopTEL (un serveur)."""

    def __init__(self, client: httpx.AsyncClient, s: dict):
        self.client, self.s = client, s
        self.base = s["base_url"].rstrip("/") + "/api"

    async def login(self):
        from app.core.crypto import decrypt
        r = await self.client.post(f"{self.base}/authenticate",
                                   json={"type": "api", "user": self.s["username"], "password": decrypt(self.s["password"])})
        if r.status_code == 401:
            raise ValueError(f"Le serveur refuse cet utilisateur ou ce mot de passe ({_msg(r)})")
        r.raise_for_status()
        j = r.json()
        d = j.get("data") if isinstance(j.get("data"), dict) else j
        tok = d.get("auth_token") or d.get("token") or d.get("accessToken") or d.get("access_token") or d.get("Token")
        if not tok:
            raise ValueError("Le serveur n'a pas donné de jeton (réponse inattendue)")
        _TOKENS[self.s["id"]] = tok
        return j

    async def get(self, path: str, **params):
        if not _TOKENS.get(self.s["id"]):
            await self.login()
        r = await self.client.get(f"{self.base}{path}", headers={"X-Access-Token": _TOKENS[self.s["id"]]}, params=params)
        if r.status_code == 401:                      # jeton expiré : une reconnexion
            await self.login()
            r = await self.client.get(f"{self.base}{path}", headers={"X-Access-Token": _TOKENS[self.s["id"]]}, params=params)
        if r.status_code == 403:
            raise ValueError(f"Cet utilisateur API n'a pas accès à {path} ({_msg(r)})")
        r.raise_for_status()
        return r.json()


class Ucm:
    """Client lecture Grandstream UCM (un serveur)."""

    def __init__(self, client: httpx.AsyncClient, s: dict):
        self.client, self.s = client, s
        self.url = s["base_url"].rstrip("/") + "/api"

    async def _post(self, req: dict) -> dict:
        r = await self.client.post(self.url, json={"request": req})
        r.raise_for_status()
        j = r.json()
        st = str(j.get("status"))
        if st != "0":
            why = {"-37": "utilisateur ou mot de passe refusé", "-68": "connexion limitée (adresse d'ERPCRM non permise ?)",
                   "-70": "connexion interdite", "-47": "pas la permission pour cette action", "-15": "valeur refusée",
                   "-6": "session expirée", "-8": "délai dépassé"}.get(st)
            raise ValueError(f"Le UCM refuse : code {st}" + (f" ({why})" if why else ""))
        return j.get("response") or {}

    async def login(self):
        import hashlib
        from app.core.crypto import decrypt
        ch = (await self._post({"action": "challenge", "user": self.s["username"], "version": "1.0"})).get("challenge")
        if not ch:
            raise ValueError("Le UCM n'a pas donné de défi de connexion (API HTTPS activée ?)")
        tok = hashlib.md5((ch + decrypt(self.s["password"])).encode()).hexdigest()
        cookie = (await self._post({"action": "login", "user": self.s["username"], "token": tok})).get("cookie")
        if not cookie:
            raise ValueError("Le UCM n'a pas donné de session (réponse inattendue)")
        _TOKENS[self.s["id"]] = cookie

    async def action(self, action: str, **params) -> dict:
        if not _TOKENS.get(self.s["id"]):
            await self.login()
        try:
            return await self._post({"action": action, "cookie": _TOKENS[self.s["id"]], **params})
        except ValueError:                             # session expirée : une reconnexion
            await self.login()
            return await self._post({"action": action, "cookie": _TOKENS[self.s["id"]], **params})


def _items(j) -> list:
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        for k in ("data", "tenants", "items", "results", "rows"):
            if isinstance(j.get(k), list):
                return j[k]
    return []


async def test(db, sid: str) -> dict:
    """Connexion + version + nombre de tenants visibles. Garde le résultat (date, version) pour l'écran."""
    from datetime import datetime, timezone
    servers = await _raw(db)
    s = next((x for x in servers if x["id"] == sid), None)
    if not s:
        raise ValueError("Serveur introuvable")
    out = {"ok": False}
    try:
        async with httpx.AsyncClient(timeout=30, verify=s.get("provider") != "ucm") as client:
            _TOKENS.pop(sid, None)
            if s.get("provider") == "ucm":
                c = Ucm(client, s)
                await c.login()
                try:
                    st = await c.action("getSystemStatus")
                    out["version"] = st.get("prog-version") or st.get("version")
                    out["model"] = st.get("product-model") or st.get("model")
                except (ValueError, httpx.HTTPError):
                    out["version"] = None
                try:
                    acc = await c.action("listAccount", options="extension,fullname", item_num="1000", page="1", sidx="extension")
                    out["extensions"] = len(acc.get("account") or [])
                except (ValueError, httpx.HTTPError):
                    out["extensions"] = None
            else:
                c = ScopTel(client, s)
                await c.login()
                try:
                    out["version"] = (await c.get("/version")).get("version")
                except (ValueError, httpx.HTTPError):
                    out["version"] = None
                try:
                    tenants = _items(await c.get("/tenants", pageSize=500))
                    out["tenants"] = len(tenants)
                    out["tenant_names"] = [str(t.get("name") or t.get("tenant") or t.get("description") or "")
                                           for t in tenants[:500] if isinstance(t, dict)]
                except ValueError as e:
                    out["tenants"], out["tenants_error"] = None, str(e)
        out["ok"] = True
    except ValueError as e:
        out["error"] = str(e)
    except httpx.HTTPError as e:
        out["error"] = f"Le serveur ne répond pas ({type(e).__name__})"
    s["last_test"] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": out["ok"],
                      "version": out.get("version"), "tenants": out.get("tenants"), "model": out.get("model"),
                      "extensions": out.get("extensions"), "error": out.get("error")}
    await _write(db, servers)
    return out
