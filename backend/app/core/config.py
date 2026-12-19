from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str
    DATABASE_URL_SYNC: str
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    API_PORT: int = 8010
    ENVIRONMENT: str = "development"
    # Network — change these when migrating servers
    ERPCRM_HOST: str = "192.168.1.9"
    # IA locale (API compatible OpenAI, ex. Ollama) -- vide = desactivee. Sert a proposer le client
    # des depots bancaires non reconnus (services/bank_ai_poller.py), jamais a confirmer seule.
    LOCAL_AI_URL: str = ""
    LOCAL_AI_MODEL: str = "gpt-oss:20b"
    # URL publique HTTPS (Nginx + Let's Encrypt, TASK infrastructure de suivi) --
    # utilisee pour construire les URLs absolues du pixel de suivi d'ouverture,
    # doit etre joignable depuis Internet par le client courriel du destinataire.
    PUBLIC_BASE_URL: str = "https://portail.simpleip.tel"
    # TASK-060 : assistance a distance (MeshCentral pilote par ERPCRM) -- vides = fonction desactivee
    MESH_INTERNAL_URL: str = ""
    MESH_PUBLIC_URL: str = ""
    MESH_USER: str = ""
    MESH_PASSWORD: str = ""
    MESH_LOGIN_KEY: str = ""          # cle des jetons de connexion de la console (node meshcentral --loginTokenKey)
    MESH_CONSOLE_USER: str = ""       # compte de la console ouvert par « Prendre le controle »
    SIPV_API_URL: str = "https://192.168.1.55:8022"
    SIPV_API_KEY: str = ""  # cle que SIPV doit presenter en X-Api-Key pour appeler ERPCRM
    ERPCRM_API_KEY: str = ""  # cle que ERPCRM doit presenter en X-Api-Key pour appeler SIPV
    # Email SMTP (optional — if SMTP_HOST is empty, sending is silently skipped)
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_FROM_NAME: str = "Simple IP Support"
    SMTP_STARTTLS: bool = True
    # Email IMAP (optional — if IMAP_HOST is empty, poller is disabled)
    IMAP_HOST: str = ""
    IMAP_PORT: int = 993
    IMAP_USER: str = ""
    IMAP_PASSWORD: str = ""
    # Google Calendar (optional — si aucun refresh token n'est connecte (via le
    # bouton Admin > Google Calendar), la synchro est silencieusement ignoree :
    # lecture des plages occupees retourne vide, creation d'evenement retourne
    # None. Module RDV en ligne, TASK-026. Le refresh token lui-meme n'est PAS un
    # .env -- il est obtenu via le flux OAuth natif et stocke chiffre en base
    # (app_settings), voir app/core/google_calendar.py + endpoints/google_oauth.py.
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    ENCRYPTION_KEY: str = ""  # cle Fernet pour chiffrer le refresh token Google au repos
    # Backup cloud infra (TASK-035) -- Dropbox App Key/Secret (dropbox.com/developers/apps).
    # Google Drive reutilise GOOGLE_CLIENT_ID/SECRET ci-dessus (meme projet Google Cloud,
    # scope supplementaire drive.file) -- pas de credentials separes necessaires.
    DROPBOX_CLIENT_ID: str = ""
    DROPBOX_CLIENT_SECRET: str = ""
    # Voicebox (TTS local, TASK-029) -- conteneur Docker sur ce meme serveur,
    # port 17600 sur l'hote -> 17493 dans le conteneur, lie a 127.0.0.1 uniquement.
    VOICEBOX_API_URL: str = "http://127.0.0.1:17600"
    # Neo4j (base de Graphiti, TASK-039) -- conteneur Docker sur ce meme serveur,
    # port 7687 (Bolt) lie a 127.0.0.1 uniquement (voir tools/knowledge/graphiti/docker-compose.yml).
    # Depuis l'hote (pas depuis un autre conteneur Docker), donc 127.0.0.1 et pas le hostname "neo4j".
    NEO4J_URI: str = "bolt://127.0.0.1:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = ""
    NEO4J_DATABASE: str = "neo4j"
    # Deuxième cerveau (TASK-062) : carte SQLite publiée par /home/simpleip/cerveau, lue en lecture seule par la vue 3D (TASK-039.1)
    CERVEAU_DB: str = "/home/simpleip/cerveau/data/cerveau.sqlite"
    # App mobile (TASK-064) : itinéraires Valhalla et recherche d'adresses Photon, conteneurs Docker sur ce serveur,
    # liés à 127.0.0.1 seulement (tools/mobile_geo/). Style de carte MapLibre (tuiles OpenFreeMap par défaut).
    VALHALLA_URL: str = "http://127.0.0.1:8002"
    PHOTON_URL: str = "http://127.0.0.1:2322"
    MAP_STYLE_URL: str = "https://tiles.openfreemap.org/styles/liberty"
    # Carte de nuit (Philippe 2026-12-17 : « elle brille très fort dans mon auto le soir ») : une heure avant le coucher
    # du soleil jusqu'au lever.
    MAP_STYLE_DARK_URL: str = "https://tiles.openfreemap.org/styles/dark"
    # Poste SIP de l'app mobile (TASK-064 point 2) : serveurs STUN donnés au téléphone pour que la voix WebRTC trouve
    # son chemin hors du réseau (adresse publique). Remplaçable par un serveur STUN/TURN à nous.
    SIP_STUN_URLS: list[str] = ["stun:stun.l.google.com:19302"]
    # Page officielle de l'ARC lue chaque nuit pour le taux du kilométrage (core/mobile_cra_sync.py, D32)
    CRA_KM_RATES_URL: str = ("https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/payroll/"
                             "benefits-allowances/automobile/automobile-motor-vehicle-allowances.html")

    class Config:
        env_file = ".env"


settings = Settings()
