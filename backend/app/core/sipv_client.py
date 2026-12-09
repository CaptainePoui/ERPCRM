"""
Client HTTP ERPCRM -> SIPV.
Utilise pour creer/activer/desactiver le tenant telephonique d'une compagnie.
Authentification par X-Api-Key (settings.ERPCRM_API_KEY) — jamais de compte utilisateur.
"""
import logging
from contextlib import asynccontextmanager

import httpx
from app.core.config import settings

logger = logging.getLogger(__name__)

# CA privee ERPCRM<->SIPV (TASK-039 TLS inter-serveurs) -- verifie le certificat du
# port TLS dedie de SIPV (8022), distinct du port HTTP existant (8020, inchange,
# reste utilise par le frontend).
_CA_PATH = "/home/simpleip/erpcrm/backend/certs/ca.pem"


def refused(e: "httpx.HTTPError"):
    """TASK-S065 : un refus de SIPV (4xx, ex. « encore utilisé par … ») est rendu tel quel ; sinon None (l'appelant
    garde son message « SIPV injoignable »)."""
    from fastapi import HTTPException
    if isinstance(e, httpx.HTTPStatusError) and 400 <= e.response.status_code < 500:
        try:
            detail = e.response.json().get("detail")
        except Exception:
            detail = None
        if isinstance(detail, str):
            return HTTPException(status_code=e.response.status_code, detail=detail)
    return None


def _headers() -> dict:
    return {"X-Api-Key": settings.ERPCRM_API_KEY}


@asynccontextmanager
async def _client():
    """Point d'entree UNIQUE de tous les appels SIPV (~50 fonctions ici, 126
    endpoints en aval qui retombent tous sur `except httpx.HTTPError: raise
    HTTPException(502, "SIPV injoignable")`). Avant ce correctif, cette
    exception etait avalee sans trace -- un vrai incident (ex: 2026-08-29
    18h48, commande "ecouter message" sur poste 102) ne laissait aucune preuve
    exploitable. Logger ici, une seule fois, couvre les 126 endroits sans
    y toucher : chacun garde son 502 tel quel, mais precede desormais d'une
    ligne de log exploitable (type d'erreur reel + methode/URL visee)."""
    async with httpx.AsyncClient(timeout=5.0, verify=_CA_PATH) as client:
        try:
            yield client
        except httpx.HTTPError as e:
            req = getattr(e, "request", None)
            where = f"{req.method} {req.url}" if req is not None else "?"
            logger.error(f"Appel SIPV echoue ({type(e).__name__}) sur {where} : {e}")
            raise


async def sync_company(account_number: str, company_name: str, erpcrm_company_id: str, is_active: bool) -> dict:
    """
    Cree ou met a jour le tenant SIPV correspondant a cette compagnie.
    is_active=False desactive le tenant (les postes ne peuvent plus s'enregistrer)
    sans le supprimer — reversible en rappelant avec is_active=True.
    """
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/sync/company",
            json={
                "account_number": account_number,
                "company_name": company_name,
                "erpcrm_company_id": erpcrm_company_id,
                "is_active": is_active,
            },
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def sync_site(tenant_id: str, erpcrm_site_id: str, label: str, civic_number: str, street_name: str,
                     unit: str | None, city: str, province: str, postal_code: str, country: str, is_active: bool) -> dict:
    """
    Cree ou met a jour la copie SIPV (E911Address) d'une succursale ERPCRM.
    ERPCRM est maitre pour company_sites -- comme sync_company, cet appel est
    bloquant : si SIPV ne repond pas, rien n'est sauvegarde ni cote ERPCRM ni
    cote SIPV (pas d'etat divergent possible entre les deux bases).
    """
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/sync/site",
            json={
                "erpcrm_site_id": erpcrm_site_id, "tenant_id": tenant_id, "label": label,
                "civic_number": civic_number, "street_name": street_name, "unit": unit,
                "city": city, "province": province, "postal_code": postal_code,
                "country": country, "is_active": is_active,
            },
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def sync_did(tenant_id: str, erpcrm_did_id: str, number: str, label: str | None,
                    destination_type: str | None, destination: str | None, is_active: bool,
                    schedule_id: str | None = None,
                    after_message_destination_type: str | None = None,
                    after_message_destination: str | None = None) -> dict:
    """
    Cree ou met a jour la copie SIPV (TenantDID) d'un DID ERPCRM. ERPCRM est
    maitre (numero/destination/succursale/horaire), SIPV reste la source reelle
    du routage d'appel. Bloquant comme sync_company/sync_site.
    `after_message_destination_type/destination` (TASK-023.32) : action apres la
    lecture d'une phrase quand destination_type == "message" ("Ajouter une
    destination" cote UI) -- ignore par SIPV pour tout autre type.
    """
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/sync/did",
            json={
                "erpcrm_did_id": erpcrm_did_id, "tenant_id": tenant_id, "number": number,
                "label": label, "destination_type": destination_type, "destination": destination,
                "is_active": is_active, "schedule_id": schedule_id,
                "after_message_destination_type": after_message_destination_type,
                "after_message_destination": after_message_destination,
            },
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


# ── Horaires (Schedule/ScheduleRule/Holiday, TASK-S016/S010.7) -- simple proxy,
# pas de copie maitre cote ERPCRM : le routage d'appel n'a besoin d'exister que
# dans SIPV, contrairement aux succursales (aussi utilisees pour la facturation).
async def list_prompts(tenant_id: str) -> list[dict]:
    """TASK-023.32 : phrases/annonces disponibles pour ce tenant (bibliotheque
    AudioPrompt, TASKSIPV TASK-S046) -- alimente le selecteur de destination
    "Message enregistre" cote CompanyDetail.jsx."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/prompts/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def upload_prompt(tenant_id: str, name: str, filename: str, content: bytes, content_type: str) -> dict:
    """TASK-029 : cree une phrase (upload direct OU audio genere par Voicebox)."""
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/prompts/tenant/{tenant_id}",
            data={"name": name},
            files={"file": (filename, content, content_type or "application/octet-stream")},
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def rename_prompt(prompt_id: str, name: str) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/prompts/{prompt_id}", json={"name": name}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_prompt(prompt_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/prompts/{prompt_id}", headers=_headers())
        resp.raise_for_status()


async def download_prompt(prompt_id: str) -> tuple[bytes, str]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/prompts/{prompt_id}/file", headers=_headers())
        resp.raise_for_status()
        filename = "phrase.wav"
        cd = resp.headers.get("content-disposition", "")
        if "filename=" in cd:
            filename = cd.split("filename=", 1)[1].strip('"; ')
        return resp.content, filename


async def call_prompt(prompt_id: str, extension_id: str) -> dict:
    """TASK-S055 : appelle un poste et joue cette phrase des que ca decroche."""
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/prompts/{prompt_id}/call",
            json={"extension_id": extension_id},
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def call_moh(moh_id: str, extension_id: str) -> dict:
    """Meme principe que call_prompt : appelle un poste et joue ce fichier MOH
    des que ca decroche, pour l'ecouter au telephone."""
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/moh/{moh_id}/call",
            json={"extension_id": extension_id},
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def list_schedules(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/schedules/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_schedule(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/schedules/tenant/{tenant_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_schedule(sched_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/schedules/{sched_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_schedule(sched_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/schedules/{sched_id}", headers=_headers())
        resp.raise_for_status()


async def add_schedule_rule(sched_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/schedules/{sched_id}/rules", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_schedule_rule(rule_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/schedules/rules/{rule_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_schedule_rule(rule_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/schedules/rules/{rule_id}", headers=_headers())
        resp.raise_for_status()


async def delete_tenant_did(tenant_did_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/dids/{tenant_did_id}", headers=_headers())
        if resp.status_code == 404:
            return
        resp.raise_for_status()


async def get_extensions_by_contact(erpcrm_contact_id: str) -> list[dict]:
    """
    Retourne les postes SIP lies a ce contact (normalement 0 ou 1, mais SIPV ne
    l'impose pas strictement, donc on retourne une liste).
    """
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/extensions/by-contact/{erpcrm_contact_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def create_extension(tenant_id: str, **fields) -> dict:
    """TASK-033 : cree un vrai poste SIP dans SIPV depuis ERPCRM (n'existait
    pas avant -- la creation ne se faisait que directement dans SIPV)."""
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/extensions/tenant/{tenant_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def list_extensions(tenant_id: str) -> list[dict]:
    """Liste des postes SIP d'un tenant (pour l'onglet Telephonie de la fiche compagnie)."""
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/extensions/tenant/{tenant_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def get_connection_info(extension_id: str) -> dict:
    """
    Infos de connexion completes (avec mot de passe en clair) d'un poste SIP, pour
    configuration manuelle d'un telephone quand le provisioning automatique echoue.
    Mot de passe chiffre (Fernet) au repos cote SIPV, dechiffre uniquement a l'appel.
    """
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/extensions/{extension_id}/connection-info",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_extension(extension_id: str, **fields) -> dict:
    """Met a jour un poste SIP (enregistrement d'appel, renvois, etc.) depuis ERPCRM."""
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/extensions/{extension_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_extension(extension_id: str) -> None:
    """TASK-033 : supprime reellement un poste SIP dans SIPV -- SIPV gere lui-meme
    la notification de retrait pour le prorata de facturation (extension_removed)."""
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/extensions/{extension_id}", headers=_headers())
        resp.raise_for_status()


# ── Groupes de pickup (interception *8, TASK-023.15.1) ─────────────────────────
async def list_pickup_groups(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/extensions/pickup-groups/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_pickup_group(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/extensions/pickup-groups/tenant/{tenant_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_pickup_group(group_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/extensions/pickup-groups/{group_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_pickup_group(group_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/extensions/pickup-groups/{group_id}", headers=_headers())
        resp.raise_for_status()


async def get_tenant(tenant_id: str) -> dict:
    """Fiche complete du tenant SIPV (TASK-S011.5 -- lecture des options telephonie compagnie)."""
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/tenants/{tenant_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_tenant(tenant_id: str, **fields) -> dict:
    """Met a jour le tenant SIPV (TASK-S011.5 -- ecriture des options telephonie compagnie)."""
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/tenants/{tenant_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def tenant_registrations(tenant_id: str) -> list[dict]:
    """Statut d'enregistrement en direct (via ESL) de chaque poste d'un tenant."""
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/esl/registrations/tenant/{tenant_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def get_esl_status() -> dict:
    """
    Connexion SIPV<->FreeSWITCH (ESL), un fait GLOBAL au serveur, pas par poste
    (TASK-023.32) -- distinct du statut d'enregistrement d'un poste precis
    (tenant_registrations). Retourne {"connected": False} plutot que de lever si
    SIPV est injoignable -- c'est justement l'info qu'on veut afficher.
    """
    try:
        async with _client() as client:
            resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/esl/status", headers=_headers())
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPError:
        return {"connected": False, "sofia_status": None, "error": "SIPV injoignable"}


async def list_phone_models() -> list[dict]:
    """Catalogue des modeles de telephones (TASK-023.19), pour les dropdowns marque/modele."""
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/models",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def get_phone_by_extension(extension_id: str) -> dict | None:
    """Telephone physique attribue a ce poste, ou None si aucun."""
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/by-extension/{extension_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def create_provisioned_phone(tenant_id: str, **fields) -> dict:
    """Attribue un nouvel appareil physique a un poste (marque/modele/MAC/serie)."""
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/tenant/{tenant_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_provisioned_phone(phone_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/{phone_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def list_phone_buttons(phone_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/{phone_id}/buttons",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def create_phone_button(phone_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/{phone_id}/buttons",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_phone_button(button_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/buttons/{button_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_phone_button(button_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/provisioning/buttons/{button_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def list_cdr_for_extension(tenant_id: str, extension: str, page: int = 1, page_size: int = 50) -> dict:
    """TASK-S055 : historique d'appels personnel, portail Mon poste."""
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/cdr/tenant/{tenant_id}",
            params={"extension": extension, "page": page, "page_size": page_size},
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def list_cdr(tenant_id: str, page: int = 1, page_size: int = 50, extension: str | None = None,
                    direction: str | None = None, disposition: str | None = None,
                    date_from: str | None = None, date_to: str | None = None, search: str | None = None) -> dict:
    """TASK-032 : historique d'appels de toute la compagnie (fiche compagnie ERPCRM),
    avec filtre optionnel par poste -- meme endpoint SIPV que list_cdr_for_extension,
    juste sans forcer le filtre extension. TASK-032.5 : search = recherche partielle
    sur src/dst (ex: '514')."""
    params = {"page": page, "page_size": page_size}
    if extension:
        params["extension"] = extension
    if direction:
        params["direction"] = direction
    if disposition:
        params["disposition"] = disposition
    if date_from:
        params["date_from"] = date_from
    if date_to:
        params["date_to"] = date_to
    if search:
        params["search"] = search
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/cdr/tenant/{tenant_id}",
            params=params,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def list_trunks(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/trunks/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_trunk(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/trunks/tenant/{tenant_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_trunk(trunk_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/trunks/{trunk_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_trunk(trunk_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/trunks/{trunk_id}", headers=_headers())
        resp.raise_for_status()


async def get_trunk_status(trunk_id: str) -> dict:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/trunks/{trunk_id}/status", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_trunk_routes(trunk_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/trunks/{trunk_id}/routes", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def list_ivrs(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/ivr/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_ivr(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/tenant/{tenant_id}", json=fields, headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_ivr(ivr_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/{ivr_id}", json=fields, headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_ivr(ivr_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/ivr/{ivr_id}", headers=_headers())
        resp.raise_for_status()


async def list_queues(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/ivr/queues/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_queue(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/queues/tenant/{tenant_id}", json=fields, headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_queue(queue_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/ivr/queues/{queue_id}", headers=_headers())
        resp.raise_for_status()


async def list_ring_groups(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/tenant/{tenant_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def create_ring_group(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/tenant/{tenant_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_ring_group(rg_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/{rg_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_ring_group(rg_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/{rg_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def list_parking_lots(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/ivr/parking-lots/tenant/{tenant_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def create_parking_lot(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/parking-lots/tenant/{tenant_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_parking_lot(lot_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/parking-lots/{lot_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_parking_lot(lot_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/ivr/parking-lots/{lot_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def add_ring_group_member(rg_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/{rg_id}/members",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_ring_group_member(member_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/members/{member_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def remove_ring_group_member(member_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/members/{member_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def add_ring_group_failover_step(rg_id: str, **fields) -> dict:
    """TASK-S051 : etape de la chaine de destinations de secours (illimitee)."""
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/{rg_id}/failover-steps",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_ring_group_failover_step(step_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/failover-steps/{step_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def remove_ring_group_failover_step(step_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/ivr/ring-groups/failover-steps/{step_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def list_paging_groups(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/tenant/{tenant_id}",
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def create_paging_group(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/tenant/{tenant_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_paging_group(pg_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/{pg_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def delete_paging_group(pg_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/{pg_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def add_paging_group_member(pg_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/{pg_id}/members",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_paging_group_member(member_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/members/{member_id}",
            json=fields,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def remove_paging_group_member(member_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(
            f"{settings.SIPV_API_URL}/api/v1/ivr/paging-groups/members/{member_id}",
            headers=_headers(),
        )
        resp.raise_for_status()


async def provisioning_form(method: str, path: str, data: dict, files: dict) -> tuple[int, dict | None]:
    """Envoi d'images (fonds d'ecran, TASK-051) : formulaire multipart vers SIPV ; refus (404, 422) remontes tels quels."""
    async with _client() as client:
        resp = await client.request(method, f"{settings.SIPV_API_URL}/api/v1/provisioning{path}", data=data, files=files,
                                    headers=_headers())
        if resp.status_code in (404, 422):
            return resp.status_code, resp.json()
        resp.raise_for_status()
        return resp.status_code, resp.json()


async def provisioning_bytes(path: str) -> tuple[int, bytes, str]:
    """Fichier (image) lu chez SIPV : (statut, contenu, type)."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/provisioning{path}", headers=_headers())
        return resp.status_code, resp.content, resp.headers.get("content-type", "application/octet-stream")


async def provisioning(method: str, path: str, json: dict | None = None, params: dict | None = None) -> tuple[int, dict | list | None]:
    """Modeles de provisionnement (TASK-051) : (statut, reponse) ; les refus de SIPV (404, 422) remontent tels quels."""
    async with _client() as client:
        resp = await client.request(method, f"{settings.SIPV_API_URL}/api/v1/provisioning{path}", json=json, params=params,
                                    headers=_headers())
        if resp.status_code in (404, 422):
            return resp.status_code, resp.json()
        resp.raise_for_status()
        return resp.status_code, (resp.json() if resp.content else None)


# ── Tenant/Tenant-Model/Global Templates -- chaine d'heritage (TASK-S044) ──────
async def list_servers() -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/servers", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_server(server_id: str, **fields) -> dict:
    """TASK-S054 : édition des champs serveur (dont sip_inbound_ip/sip_outbound_ip)."""
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/servers/{server_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def list_global_templates(server_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/servers/{server_id}/global-templates", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_global_template(**fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/servers/global-templates", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_global_template(template_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/servers/global-templates/{template_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_global_template(template_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/servers/global-templates/{template_id}", headers=_headers())
        resp.raise_for_status()


async def list_tenant_templates(server_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/servers/{server_id}/tenant-templates", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_tenant_template(**fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/servers/tenant-templates", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_tenant_template(template_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/servers/tenant-templates/{template_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_tenant_template(template_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/servers/tenant-templates/{template_id}", headers=_headers())
        resp.raise_for_status()


async def list_tenant_model_templates(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/provisioning/tenant-model-templates/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_tenant_model_template(**fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/provisioning/tenant-model-templates", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_tenant_model_template(template_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/provisioning/tenant-model-templates/{template_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_tenant_model_template(template_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/provisioning/tenant-model-templates/{template_id}", headers=_headers())
        resp.raise_for_status()


# ── E911 -- adresses (succursales) + assignation par poste (TASK-S010/S010.2) ──
async def list_e911_addresses(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/e911/addresses/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_e911_address(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/e911/addresses/tenant/{tenant_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_e911_address(addr_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/e911/addresses/{addr_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_e911_address(addr_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/e911/addresses/{addr_id}", headers=_headers())
        resp.raise_for_status()


async def get_extension_e911_assignment(extension_id: str) -> dict | None:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/e911/extension-assignments/by-extension/{extension_id}", headers=_headers())
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()


async def create_extension_e911_assignment(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/e911/extension-assignments/tenant/{tenant_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_extension_e911_assignment(assign_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/e911/extension-assignments/{assign_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_extension_e911_assignment(assign_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/e911/extension-assignments/{assign_id}", headers=_headers())
        resp.raise_for_status()


# ── Boite vocale (VoicemailBox) ─────────────────────────────────────────────────
async def list_voicemails(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/voicemail/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_voicemail(tenant_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/voicemail/tenant/{tenant_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_voicemail(vm_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/voicemail/{vm_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_voicemail(vm_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/voicemail/{vm_id}", headers=_headers())
        resp.raise_for_status()


async def upload_voicemail_greeting(vm_id: str, greeting_type: str, filename: str, content: bytes, content_type: str) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/voicemail/{vm_id}/greetings/{greeting_type}",
            files={"file": (filename, content, content_type or "application/octet-stream")},
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def download_voicemail_greeting(vm_id: str, greeting_type: str) -> tuple[bytes, str]:
    """Retourne (contenu, filename) -- laisse l'appelant decider du Content-Type."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/voicemail/{vm_id}/greetings/{greeting_type}", headers=_headers())
        resp.raise_for_status()
        filename = "greeting.wav"
        cd = resp.headers.get("content-disposition", "")
        if "filename=" in cd:
            filename = cd.split("filename=", 1)[1].strip('"; ')
        return resp.content, filename


async def delete_voicemail_greeting(vm_id: str, greeting_type: str) -> dict:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/voicemail/{vm_id}/greetings/{greeting_type}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_voicemail_global_settings() -> dict:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/voicemail/global-settings", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_voicemail_global_settings(**fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/voicemail/global-settings", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


# ── MOH (TASK-S033) ─────────────────────────────────────────────────────────

async def list_all_moh() -> list[dict]:
    """Toutes les MOH (globales + dediees), pour la page Serveur."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/moh", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def list_available_moh(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/moh/available/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def upload_moh(name: str, filename: str, content: bytes, content_type: str, tenant_id: str | None = None) -> dict:
    async with _client() as client:
        data = {"name": name}
        if tenant_id:
            data["tenant_id"] = tenant_id
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/moh",
            data=data,
            files={"file": (filename, content, content_type or "application/octet-stream")},
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def update_moh(moh_id: str, **fields) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/moh/{moh_id}", json=fields, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_moh(moh_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/moh/{moh_id}", headers=_headers())
        resp.raise_for_status()


async def download_moh(moh_id: str) -> tuple[bytes, str]:
    """Retourne (contenu, filename) -- laisse l'appelant decider du Content-Type."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/moh/{moh_id}/file", headers=_headers())
        resp.raise_for_status()
        filename = "moh.wav"
        cd = resp.headers.get("content-disposition", "")
        if "filename=" in cd:
            filename = cd.split("filename=", 1)[1].strip('"; ')
        return resp.content, filename


async def get_moh_selection(tenant_id: str) -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/moh/selection/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def set_moh_selection(tenant_id: str, items: list[dict]) -> list[dict]:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/moh/selection/tenant/{tenant_id}", json=items, headers=_headers())
        resp.raise_for_status()
        return resp.json()


# ── Backup cloud SIPV (TASK-S059, proxy depuis la page Serveur) ────────────

async def list_backup_connections() -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/backup/connections", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_backup_connection(provider: str, **kwargs) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/backup/connections/{provider}", json=kwargs, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_backup_credentials(provider: str, client_id: str, client_secret: str) -> dict:
    async with _client() as client:
        resp = await client.put(
            f"{settings.SIPV_API_URL}/api/v1/backup/connections/{provider}/credentials",
            json={"client_id": client_id, "client_secret": client_secret}, headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def get_backup_connect_url(provider: str) -> str:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/backup/connections/{provider}/connect-url", headers=_headers())
        resp.raise_for_status()
        return resp.json()["url"]


async def relay_backup_callback(provider: str, code: str, state: str) -> dict:
    async with _client() as client:
        resp = await client.post(
            f"{settings.SIPV_API_URL}/api/v1/backup/connections/{provider}/callback",
            json={"code": code, "state": state}, headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


async def disconnect_backup(provider: str) -> None:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/backup/connections/{provider}/disconnect", headers=_headers())
        resp.raise_for_status()


async def list_backup_cycles() -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/backup/cycles", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def create_backup_cycle(**kwargs) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/backup/cycles", json=kwargs, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def update_backup_cycle(cycle_id: str, **kwargs) -> dict:
    async with _client() as client:
        resp = await client.put(f"{settings.SIPV_API_URL}/api/v1/backup/cycles/{cycle_id}", json=kwargs, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def delete_backup_cycle(cycle_id: str) -> None:
    async with _client() as client:
        resp = await client.delete(f"{settings.SIPV_API_URL}/api/v1/backup/cycles/{cycle_id}", headers=_headers())
        resp.raise_for_status()


async def run_backup_now() -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/backup/run", headers=_headers(), timeout=120.0)
        resp.raise_for_status()
        return resp.json()


async def list_backup_logs() -> list[dict]:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/backup/logs", headers=_headers())
        resp.raise_for_status()
        return resp.json()


# ── Migration de tenant (TASK-051) ───────────────────────────────────────────
# L'execution copie la base SIPV puis deplace tout en une transaction : delai plus long que les 5 s habituelles.

async def migration_inventory(tenant_id: str) -> dict:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/migration/tenant/{tenant_id}/inventory", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def migration_preview(selection: dict) -> dict:
    async with httpx.AsyncClient(timeout=30.0, verify=_CA_PATH) as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/migration/preview", json=selection, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def migration_execute(selection: dict) -> tuple[int, dict]:
    """(statut HTTP, reponse) -- 409 = conflits restants (rien n'a ete fait)."""
    async with httpx.AsyncClient(timeout=180.0, verify=_CA_PATH) as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/migration/execute", json=selection, headers=_headers())
        if resp.status_code == 409:
            return 409, resp.json().get("detail", {})
        resp.raise_for_status()
        return resp.status_code, resp.json()


async def reboot_extension(extension_id: str) -> tuple[int, dict]:
    """Bouton « Redemarrer » (2026-10-10) : (statut, reponse) -- 409 = aucun telephone enregistre sous ce poste."""
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/extensions/{extension_id}/reboot", headers=_headers())
        if resp.status_code in (404, 409):
            return resp.status_code, resp.json()
        resp.raise_for_status()
        return resp.status_code, resp.json()


async def push_extension_config(extension_id: str) -> tuple[int, dict]:
    """Bouton « Pousser la config » (2026-10-14) : le telephone relit sa configuration sans redemarrer. (statut, reponse)
    -- 409 = aucun telephone enregistre, 502 = ordre refuse."""
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/extensions/{extension_id}/push-config", headers=_headers())
        if resp.status_code in (404, 409, 502):
            return resp.status_code, resp.json()
        resp.raise_for_status()
        return resp.status_code, resp.json()


async def factory_reset_extension(extension_id: str) -> tuple[int, dict]:
    """Bouton « Remise a zero » (2026-10-14) : reglages d'usine du telephone du poste. (statut, reponse) -- 409 = aucun
    telephone enregistre, 502 = ordre refuse."""
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/extensions/{extension_id}/factory-reset", headers=_headers())
        if resp.status_code in (404, 409, 502):
            return resp.status_code, resp.json()
        resp.raise_for_status()
        return resp.status_code, resp.json()


# ── Appareils internes (TASK-027.3, 2026-10-11) : Serveur -> onglet « Appareils internes » ─────────────────────────
async def internal_devices(method: str, path: str, json: dict | None = None) -> tuple[int, dict]:
    """(statut, reponse) -- les refus de SIPV (404, 422) remontent tels quels a l'ecran."""
    async with _client() as client:
        resp = await client.request(method, f"{settings.SIPV_API_URL}/api/v1/internal-devices{path}", json=json, headers=_headers())
        if resp.status_code in (404, 422):
            return resp.status_code, resp.json()
        resp.raise_for_status()
        return resp.status_code, resp.json()


# ── Moteur de configuration téléphonique (TASK-063 / TASK-S065) ───────────────
async def get_flow_roots(tenant_id: str) -> dict:
    """Numéros de la compagnie (points de départ de la carte) + vérification des règles."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/flows/tenant/{tenant_id}", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_did_flow(did_id: str, tenant_id: str) -> dict:
    """Carte calculée d'un numéro ; tenant_id = isolation (404 si le numéro est à une autre compagnie)."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/flows/did/{did_id}", params={"tenant_id": tenant_id}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_flow_catalog() -> list:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/flows/catalog", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_usages(kind: str, resource_id: str, tenant_id: str) -> dict:
    """Relations d'une ressource dans les deux sens (qui l'utilise / ce qu'elle utilise)."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/usages/{kind}/{resource_id}", params={"tenant_id": tenant_id}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def preview_did_flow(did_id: str, tenant_id: str, edits: list) -> dict:
    """Carte d'un numéro avec le brouillon par-dessus (TASK-063 étape 3)."""
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/flows/did/{did_id}/preview",
                                 json={"tenant_id": tenant_id, "edits": edits}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def check_flow_draft(tenant_id: str, edits: list) -> dict:
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/flows/tenant/{tenant_id}/check", json={"edits": edits}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def apply_flow_draft(tenant_id: str, edits: list, actor: str) -> dict:
    """Écrit tout le brouillon dans SIPV d'un coup (tout ou rien) ; actor = nom pour le journal de SIPV."""
    async with _client() as client:
        resp = await client.post(f"{settings.SIPV_API_URL}/api/v1/flows/tenant/{tenant_id}/apply",
                                 json={"edits": edits, "actor": actor}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_flow_library(tenant_id: str) -> list:
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/flows/tenant/{tenant_id}/library", headers=_headers())
        resp.raise_for_status()
        return resp.json()


async def get_extension_details(ext_id: str, tenant_id: str) -> dict:
    """« Inspecter le poste » (TASK-063) : boîte vocale, renvois, ne pas déranger, horaire."""
    async with _client() as client:
        resp = await client.get(f"{settings.SIPV_API_URL}/api/v1/flows/extension/{ext_id}", params={"tenant_id": tenant_id}, headers=_headers())
        resp.raise_for_status()
        return resp.json()


# ── Groupes de numéros (TASK-063, 2026-12-09) ─────────────────────────────────
async def number_groups_call(method: str, tenant_id: str, path: str = "", json: dict | None = None):
    async with _client() as client:
        resp = await client.request(method, f"{settings.SIPV_API_URL}/api/v1/flows/tenant/{tenant_id}/number-groups{path}", json=json, headers=_headers())
        resp.raise_for_status()
        return resp.json()
