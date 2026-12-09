"""Cloudflare : bannir une IP chez Cloudflare (règle d'accès IP « block » de la zone) -- TASK-017.2 (Philippe, 2026-12-04 :
« clé d'API Cloudflare, à entrer dans Administration → Intégrations : ok on fait ça »).

Réglages dans app_settings (configurables depuis l'écran : logiciel destiné à être vendu) : cloudflare_token_enc (jeton
chiffré, jamais renvoyé à l'écran), cloudflare_zone (nom de domaine, ex. simpleip.tel). Jeton : Zone -> Firewall Services
-> Edit sur cette zone. Sans Cloudflare configuré, une IP bannie l'est quand même dans ERPCRM (core/ip_block.py).
"""
from __future__ import annotations

import httpx

API = "https://api.cloudflare.com/client/v4"


async def _cfg(db) -> tuple[str, str]:
    from app.api.v1.endpoints.settings import get_setting
    from app.core.crypto import decrypt
    enc = await get_setting(db, "cloudflare_token_enc")
    zone = (await get_setting(db, "cloudflare_zone") or "").strip()
    try:
        tok = decrypt(enc) if enc else ""
    except Exception:                                    # noqa: BLE001 -- clé de chiffrement changée
        tok = ""
    return tok, zone


def _why(r) -> str:
    try:
        errs = r.json().get("errors") or []
        if errs:
            return "; ".join(f"{e.get('code')} {e.get('message')}" for e in errs)[:300]
    except ValueError:
        pass
    return f"HTTP {r.status_code}"


async def _zone_id(client, tok: str, zone: str) -> str:
    r = await client.get(f"{API}/zones", params={"name": zone}, headers={"Authorization": f"Bearer {tok}"})
    if r.status_code >= 300:
        raise RuntimeError(_why(r))
    res = r.json().get("result") or []
    if not res:
        raise RuntimeError(f"zone « {zone} » introuvable avec ce jeton")
    return res[0]["id"]


async def configured(db) -> bool:
    tok, zone = await _cfg(db)
    return bool(tok and zone)


async def test(db) -> str:
    """Texte lisible du résultat (« Jeton valide, zone simpleip.tel trouvée ») ; RuntimeError sinon."""
    tok, zone = await _cfg(db)
    if not tok:
        raise RuntimeError("aucun jeton enregistré")
    if not zone:
        raise RuntimeError("aucune zone (nom de domaine) enregistrée")
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(f"{API}/user/tokens/verify", headers={"Authorization": f"Bearer {tok}"})
        if r.status_code >= 300 or (r.json().get("result") or {}).get("status") != "active":
            raise RuntimeError(f"jeton refusé : {_why(r)}")
        zid = await _zone_id(c, tok, zone)
        r = await c.get(f"{API}/zones/{zid}/firewall/access_rules/rules", params={"per_page": 1},
                        headers={"Authorization": f"Bearer {tok}"})
        if r.status_code >= 300:
            raise RuntimeError(f"le jeton ne peut pas lire les règles d'accès IP (permission Zone → Firewall Services → Edit) : {_why(r)}")
    return f"Jeton valide, zone {zone} trouvée, règles d'accès IP permises."


async def block(db, ip: str, note: str) -> str:
    """Crée la règle « block » ; retourne son id. RuntimeError si Cloudflare refuse."""
    tok, zone = await _cfg(db)
    async with httpx.AsyncClient(timeout=15) as c:
        zid = await _zone_id(c, tok, zone)
        target = "ip6" if ":" in ip else "ip"
        r = await c.post(f"{API}/zones/{zid}/firewall/access_rules/rules", headers={"Authorization": f"Bearer {tok}"},
                         json={"mode": "block", "configuration": {"target": target, "value": ip}, "notes": note[:500]})
        if r.status_code >= 300:
            raise RuntimeError(_why(r))
        return r.json()["result"]["id"]


async def unblock(db, rule_id: str) -> None:
    tok, zone = await _cfg(db)
    async with httpx.AsyncClient(timeout=15) as c:
        zid = await _zone_id(c, tok, zone)
        r = await c.delete(f"{API}/zones/{zid}/firewall/access_rules/rules/{rule_id}", headers={"Authorization": f"Bearer {tok}"})
        if r.status_code >= 300 and r.status_code != 404:
            raise RuntimeError(_why(r))
