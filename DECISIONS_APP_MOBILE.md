# App mobile ERPCRM (Simple IP) — décisions et suivi

Demandé : 2026-12-09 (prompt complet de Philippe, « je ne veux pas avoir à répondre à des questions pendant le
développement »). Suivi : TASK-064 (App mobile des employés) dans `docs/platform/PLATFORM_TASKS.md`.

---

## Phase 1 — Analyse du code existant (2026-12-09)

### Structure
- Backend FastAPI async + SQLAlchemy + PostgreSQL (`backend/app`), 2 processus : `erpcrm-backend` (8010) et
  `erpcrm-backend-tls` (8011). Migrations Alembic (`backend/alembic`, une seule tête `0f481ecd9162` au départ).
- Frontend React + Vite (`frontend/`), servi par `vite preview` sur 3010 (service `erpcrm-frontend`, utilisateur),
  qui relaie `/api` vers le backend.
- HTTPS public déjà en place : Nginx + Let's Encrypt sur **portail.simpleip.tel** → 3010 (`/etc/nginx/sites-enabled/portail.simpleip.tel`).
  C'est l'adresse de l'app mobile (le GPS et la caméra exigent HTTPS).
- Serveur : 12 cœurs, 45 Go de RAM, 75 Go libres sur `/`, Docker présent (MeshCentral, Graphiti, Voicebox y tournent déjà).
- Aucun test automatisé existant (`backend/tests/` vide, pytest absent du venv).

### Authentification et comptes
- `users` (`models/user.py`) : courriel, mot de passe bcrypt, `role` = admin / manager / tech / billing / readonly,
  blocage après de mauvais essais (`core/login_guard.py`), privilèges par section (`privilege_profile_id`, `privilege_overrides`).
- `POST /api/v1/auth/login` : JWT HS256 (`sub` = id, `role`), 8 h ou 30 jours (« se souvenir de moi »). **Pas de jeton
  de renouvellement**, pas de révocation.
- `get_current_user` (Bearer) dans chaque endpoint.
- `employees` (`models/employee.py`) : fiche employé reliée à un contact et à un compte (`user_id`).
- État réel (2026-12-09) : 1 seul compte actif, Philippe, rôle admin.

### Clients et contacts
- `companies` / `contacts` héritent de `entities` ; adresses dans `addresses` (par entité) et `company_sites`
  (sites d'une compagnie, adresse civique détaillée) ; téléphones/courriels dans `communication_channels` (par entité)
  plus `companies.office_phone`, `contacts.phone/mobile/phone_other/email` ; lien contact↔compagnie `contact_companies`.
- Pas de champ « titre » sur le contact : la fonction vient de `contact_company_functions` (affichée si présente).
- Recherche globale existante : `GET /api/v1/search`.

### Tickets
- `tickets` (`models/ticket.py`) : compagnie (obligatoire), contact, **`assigned_to_id` (un seul utilisateur)**, statut
  (ouvert, en_cours, en_attente, en_attente_client, facture, ferme), priorité (faible, normal, urgent, critique),
  description ; notes = `ticket_messages` (réécrites pour le client par Zéko en tâche de fond).
- `PUT /tickets/{id}` : passer à « ferme » arrête les chronos et **facture automatiquement** un ticket facturable.
- 797 tickets, 789 avec un assigné. Aucune adresse d'intervention propre au ticket.

### Dépenses (module Achats, comptabilité de Simple IP)
- `expenses` / `expense_lines` / `expense_categories` / `vendors` / `receipt_documents` (`models/purchases.py`),
  écrans `pages/Purchases.jsx` + `pages/purchases/`. Ce sont les **livres** de Simple IP (taxes, liens bancaires).
- Remboursement d'employé déjà connu : dépenses avec `paid_through = "Remboursement d'employé"` reliées au compte
  « Remboursements à Philippe » (type `reimbursement`, mécanique de la carte, TASK-044.10) ; 165 dépenses de
  kilométrage importées de Zoho y sont.
- **Aucun module de dépenses par employé** (kilométrage, reçus d'un employé, statut retiré/remboursé) ni de taux ARC.

### Zéko et la lecture des reçus
- `core/receipt_reader.py` : texte (pdftotext / Tesseract fra+eng avec redressement EXIF) → `ai_extract` (IA locale
  configurée dans Zéko, `core/zeko.py`) → `normalize` → `settle` → `check` (le programme contrôle sous-total + TPS 5 %
  + TVQ 9,975 % = total). Lecture par l'image (`page_images`, modèle de vision de Zéko) si l'OCR ne balance pas.
- `services/receipt_poller.py` : file de fond sur `receipt_documents` ; **crée seul une dépense dans les livres** si tout
  est vert. Dépôt : `POST /api/v1/purchases/receipts`. Fichiers dans `backend/storage/receipts` (hors dossier public).

### Paramètres
- `app_settings` (clé/valeur) pour les réglages simples.

---

## Plan technique et décisions (phase 1)

**D1. Une PWA dans le frontend existant, sous `/m`.** Routes `/m/*` avec leur propre mise en page (pas la barre latérale
du web), `manifest` et service worker **limités à `/m/`** : l'ERP web n'est pas touché par le cache. Servie par
portail.simpleip.tel (HTTPS existant). Installation : page `/m/aide`.

**D2. Connexion = comptes existants.** Nouveau `POST /api/v1/mobile/auth/login` qui appelle la même vérification
(bcrypt, blocage `login_guard`) puis donne un jeton d'accès court (60 min) + un **jeton de renouvellement** (90 jours,
renouvelé à chaque usage, gardé haché dans une nouvelle table `mobile_sessions`, révoqué à la déconnexion).
`auth.py` n'est pas modifié.

**D3. Rôles.** Administrateur = `role == admin` (existant). Tous les autres rôles = employé.

**D4. Plusieurs employés par ticket : table `ticket_assignees`** (ticket ↔ utilisateur). La migration y copie les 789
assignés actuels. `tickets.assigned_to_id` est gardé tel quel (le web le lit et l'écrit). Assignés réels d'un ticket =
`ticket_assignees` ∪ `assigned_to_id` : aucune synchronisation nécessaire, le web reste intact. « M'assigner » ajoute
une ligne et, si le ticket n'avait personne, remplit aussi `assigned_to_id` pour que le web le voie.
« Non assigné » = aucun des deux.

**D5. Statut et notes de ticket : mêmes fonctions que le web.** L'API mobile vérifie la permission (employé : ticket
non assigné ou à lui) puis appelle `update_ticket` / `add_message` existants — mêmes effets (Zéko, facturation à la
fermeture).

**D6. Nouveau module « Dépenses des employés »** (aucun n'existe) : tables `mobile_trips`, `mobile_trip_points`,
`employee_expenses` (type `km` ou `recu`), `employee_expense_categories`, `employee_expense_log`, `km_rates_cra`
(taux_km_arc), `km_bonus` (bonus_km_simple_ip). Statuts : active / retiree / remboursee.

**D7. Lien avec les livres (module Achats) : au remboursement, pas avant.** Une dépense d'employé peut être retirée,
et son taux recalculé en janvier ; les livres ne doivent pas bouger pour ça. Quand l'administrateur marque un lot
« remboursé », chaque dépense payée par l'employé crée une dépense dans `expenses` (même mécanique que les 165
existantes : `paid_through = "Remboursement d'employé"`, catégorie comptable de la catégorie mobile, source `mobile`),
figée ensuite. Les reçus payés avec la carte de l'entreprise ne créent rien dans les livres (le relevé de carte les
apporte déjà par la Banque : sinon double dépense) ; leur photo reste liée à la dépense d'employé.

**D8. Reçus : briques de lecture existantes, sans la file des Achats.** Les photos mobiles vont dans une table à part
(`employee_expenses` + fichier dans `backend/storage/mobile_receipts`) et sont lues par une tâche de fond qui appelle
les mêmes fonctions (`extract_text`, `ai_extract`, `normalize`, `settle`, `check`, vision si besoin). Elles ne passent
pas par `receipt_documents`, sinon la file des Achats créerait seule une dépense dans les livres et l'écran Achats
afficherait les reçus des employés.

**D9. Catégories mobiles** : Repas / représentation client, Matériel / quincaillerie, Outils, Essence, Stationnement,
Autre (modifiables par l'administrateur), chacune reliée à une catégorie comptable existante (Repas et divertissements,
Coût des marchandises vendues, Mobilier et équipement, Dépenses de carburant/kilométrage, Frais de déplacement,
Autres frais). Le kilométrage va dans « Dépenses de carburant/kilométrage ».

**D10. Calculs côté serveur, code pur testé** : `core/mobile_km.py` (filtrage des points, Haversine, trous estimés) et
`core/mobile_rates.py` (taux ARC 2 paliers + bonus, cumul par employé et année civile). Tests pytest sur ces fonctions
et sur les permissions.

**D11. Carte et itinéraires.**
- Carte : MapLibre GL JS, tuiles vectorielles **OpenFreeMap** (gratuites, sans clé, usage en production permis) ;
  l'adresse du style est un paramètre, pour passer plus tard à des tuiles auto-hébergées.
- Itinéraires : **Valhalla** auto-hébergé (Docker), données Geofabrik Québec + Ontario, instructions en français.
- Adresses : **Photon** auto-hébergé (Docker), limité au Québec et à l'Ontario ; les adresses des clients ERPCRM passent
  en premier.
- Le calcul d'itinéraire passe par une interface (`core/routing.py`, classe `Valhalla`) : Google ou TomTom se brancheront à côté.

**D12. Vie privée (Loi 25).** GPS seulement pendant un déplacement démarré par l'employé ; avis à accepter au premier
usage (date d'acceptation gardée) ; tracé visible par l'employé lui-même et l'administrateur seulement.

---

## Phase 2 — Backend (2026-12-09)

### Fait
- **Migration** `fbd9215c739e` (additive, réversible, essayée up → down → up) : `mobile_sessions`, `mobile_privacy_consents`,
  `ticket_assignees` (789 assignés actuels copiés), `km_rates_cra` (2025 : 0,72 $ / 0,66 $, 5 000 km), `km_bonus`,
  `employee_expense_categories` (6 catégories, reliées aux catégories comptables), `mobile_trips`, `mobile_trip_points`,
  `employee_expenses`, `employee_expense_log`. Aucune table existante modifiée.
- **Modèles** `app/models/mobile.py`. **Logique pure testée** : `core/mobile_km.py`, `core/mobile_rates.py`, `core/mobile_perms.py`.
- **Services** : `core/mobile_expenses.py` (dépense km, recalcul de l'année, remboursement → livres), `core/mobile_receipts.py`
  (lecture Zéko + tâche de fond `run_mobile_receipt_poller`), `core/routing.py` (interface `RouteProvider`, `Valhalla`, Photon).
- **API** `/api/v1/mobile/…` : `endpoints/mobile.py` (connexion, me, avis, recherche, fiches, tickets, adresses, itinéraire) et
  `endpoints/mobile_expenses.py` (déplacements, points, reçus, dépenses, retrait, remboursement, exports CSV/PDF, paramètres).

### Petites modifications de fichiers existants (notées, comme demandé)
- `app/main.py` : 2 `include_router` + la tâche de fond `run_mobile_receipt_poller` dans la liste du leader.
- `app/models/__init__.py` : import des nouveaux modèles (Alembic).
- `app/core/config.py` : `VALHALLA_URL`, `PHOTON_URL`, `MAP_STYLE_URL` (localhost / OpenFreeMap par défaut, pas d'IP).
- `pytest` ajouté au venv du backend (aucun test n'existait).

### Décisions prises en route
- **D13. Fermer un ticket depuis le téléphone le facture comme au bureau** (même fonction `update_ticket`). Le statut
  « Facturé » n'est pas proposé dans l'app (il est mis par la facturation).
- **D14. Taux 2026 non inscrit** : je ne l'ai pas inventé. Seul 2025 est entré (0,72 / 0,66). Tant que 2026 manque,
  l'app utilise 2025, marque « taux à confirmer » et l'administrateur voit « Entrez le taux ARC de 2026 ».
  **Aucun bonus n'est entré** (bonus = 0 tant que tu n'en mets pas un dans Paramètres).
- **D15. Un lot ne se rembourse pas tant qu'il contient un déplacement au « taux à confirmer »** (refus avec message) :
  le montant figé au remboursement doit être le bon. Les reçus pas encore vérifiés par l'employé sont laissés de côté.
- **D16. Écriture comptable au remboursement** : `expenses` avec `paid_through = "Remboursement d'employé"`, `source = "mobile"`,
  une ligne (km : service non taxable ; reçu : matériel taxable/non taxable, ou repas et représentation pour la catégorie
  Repas — CTI/RTI à 50 %). Le compte bancaire de remboursement n'est pas rempli (seul « Remboursements à Philippe »
  existe) : le virement se relie ensuite par la Banque, comme aujourd'hui. Fournisseur relié seulement s'il existe déjà
  (aucune compagnie créée par l'app).
- **D17. Jeton du téléphone** : accès 60 min, renouvellement 90 jours, changé à chaque usage (l'ancien ne sert plus),
  révoqué à la déconnexion. Un compte désactivé ou banni ne peut plus renouveler.
- **D18. Trou de suivi** : 90 s sans point ET au moins 300 m parcourus → segment estimé par Valhalla (vol d'oiseau × 1,3
  si Valhalla ne répond pas). Seuil de bruit à l'arrêt : 10 m ou la précision du point.

### À tester et comment
- `cd backend && venv/bin/python -m pytest -q tests` → 22 tests (km, taux, permissions, et un parcours complet de l'API
  sur la vraie base dans une transaction annulée : connexion/renouvellement/déconnexion, avis, recherche, fiche,
  ticket d'un autre refusé, M'assigner, note, déplacement aller-retour 2,2 km avec points rejetés et renvoi sans doublon,
  correction des km visible au journal, reçu vérifié, retrait/annulation, remboursement → livres, taux changé sans
  toucher la dépense remboursée, exports CSV et PDF, paramètres refusés à l'employé). Résultat le 2026-12-09 : 22 réussis,
  aucune donnée restée dans la base.

---

## Phase 3 — PWA de base (2026-12-09)

### Fait
- `frontend/src/mobile/` : app à part chargée seulement sous `/m` (`App.jsx` : **une route ajoutée**, chargée à la demande —
  l'ERP web ne charge rien de plus). Mise en page propre : en-tête, menu, bandeau de déplacement, indicateur de synchronisation.
- `public/m/manifest.webmanifest`, `public/m/sw.js` (service worker limité à `/m/`), icônes Simple IP (192, 512, maskable, Apple).
- Écrans : connexion (comptes ERPCRM), avis Loi 25, accueil (recherche, 3 gros boutons, mes tickets ouverts, alerte de
  janvier pour l'administrateur, déplacement oublié > 12 h), recherche clients pendant la frappe, fiche entreprise, fiche
  contact, Appeler / Texto / Courriel / Y aller, tickets (Mes tickets / Non assignés / Tous pour l'admin, statut, tri),
  détail du ticket (statut, notes, M'assigner, Aller chez le client, déplacements et dépenses liés), aide à l'installation.

### Décisions
- **D19. Fichier CSS à part** (`mobile.css`, tout préfixé `.m-`) : exception à la convention des styles en ligne, parce que
  le mode nuit, les encoches (safe-area) et les animations ne se font pas en style en ligne.
- **D20. Jetons séparés de l'ERP web** (`m_access`, `m_refresh`) : se déconnecter de l'un ne déconnecte pas l'autre.
- **D21. Mises à jour** : la page vient toujours du réseau (le cache ne sert qu'hors ligne) ; une app restée ouverte en
  mémoire se recharge au retour après 30 min — jamais pendant un déplacement.
- **D22. Premier chargement** : l'app partage le fichier principal du frontend (~1 Mo compressé) ; il est ensuite gardé
  par le service worker. Séparer complètement l'entrée mobile pourra se faire plus tard si le premier chargement gêne.

### À tester (sur ton téléphone)
1. iPhone : Safari → `https://portail.simpleip.tel/m/` → Partager → Sur l'écran d'accueil. Android : Chrome → ⋮ → Installer l'application.
2. Se connecter, accepter l'avis, chercher un client par nom / téléphone / adresse, toucher Appeler et Texto.
3. Ouvrir un ticket non assigné → M'assigner ; changer le statut ; ajouter une note (elle apparaît aussi dans l'ERP web).

Vérifié ici (navigateur sans écran, taille iPhone 390 × 844, lecture seule, écritures bloquées) : accueil, tickets,
fiche entreprise, ticket, aide, paramètres, dépenses — aucun débordement horizontal, aucune erreur. Deux erreurs trouvées
et corrigées : fonction du contact pas chargée (500 sur la fiche entreprise), numéro en double (« '+1-450… » et « 450… »).
L'ERP web vérifié après coup : il s'ouvre normalement et n'a aucun service worker.

---

## Phase 4 — Reçus (2026-12-09)

### Fait
- Gros bouton « Prendre une photo du reçu » (`<input capture="environment">`) et « Choisir une image ou un PDF ».
- Sur le téléphone : orientation corrigée (EXIF), réduite à 2 000 px, JPEG 82 % (lisible, ~300-700 Ko).
- Envoi → la photo est gardée dans `backend/storage/mobile_receipts/<employé>/<année>/` (jamais public, servie seulement
  à l'employé et à l'administrateur) → lue par Zéko en tâche de fond → l'écran se remplit tout seul ; les champs que
  Zéko n'a pas lus sont en orange ; les vérifications qui échouent sont listées. Catégorie, payé par l'employé / carte de
  l'entreprise, client et ticket liés, note. « Relancer la lecture par Zéko ». Saisie à la main si Zéko est indisponible.
- Hors ligne : la photo reste dans le téléphone (IndexedDB) et part au retour du réseau ; elle n'est jamais jetée, même
  si le serveur la refuse (elle reste dans la file, marquée en erreur).

### Décisions
- **D23. « Redresser » = corriger l'orientation** (photo couchée). Le recadrage automatique des bords du papier
  (perspective) n'est pas fait : Zéko lit déjà les photos prises à main levée (OCR avec redressement + modèle des images).
- **D24. TPS/TVQ à 0 qui ne balancent pas** (sous-total + taxes ≠ total) : marquées « non lues » pour que l'employé vérifie.

### Essai réel de Zéko (2026-12-09)
Un vrai reçu déjà dans les Achats (photo) relu par la lecture mobile : fournisseur, date, sous-total 30,18 $ et total
34,71 $ lus ; taxes non lues (d'où D24). **Durée : 16 min** (987 s) — l'IA locale était lente à ce moment-là ; l'employé
peut remplir à la main sans attendre.

---

## Phase 5 — Déplacements (2026-12-09)

### Fait (`frontend/src/mobile/tracker.js`, `km.js`)
- Démarrer depuis un ticket (« Aller chez le client »), une fiche (« Y aller ») ou l'accueil (« Déplacement rapide »).
- GPS seulement pendant le déplacement : un point environ toutes les 5 s ou 15 m (précision, vitesse, heure), gardé
  dans IndexedDB, envoyé par lots de 500 ; renvoi sans doublon (le serveur ignore un point déjà reçu).
- Bandeau partout : km (même filtrage que le serveur), temps, Arrêter. Écran gardé allumé (Wake Lock).
- iPhone en arrière-plan : au retour, « Le suivi a été interrompu de HH:MM à HH:MM » ; le serveur complète le trou
  par Valhalla (segment estimé, en pointillé orange sur le tracé).
- Arrêter : motif (pré-rempli si démarré depuis un ticket/client), lien client/ticket après coup, note, correction des
  km, km et montant affichés avant de confirmer ; la dépense de km est créée par le serveur.
- Déplacement oublié ouvert > 12 h : signalé à l'accueil.

### Vérifié
Parcours complet dans le navigateur avec des positions simulées (API du déplacement simulée, rien d'écrit) : 10 positions
→ bandeau « 1,1 km », 11 points envoyés, arrêt avec motif « Achat / ramassage de matériel », ouverture de la dépense.

### Décision
- **D25. Arrêt hors ligne** : accepté ; le montant est calculé par le serveur à la synchronisation (l'écran le dit).

---

## Phase 6 — Navigation (2026-12-09)

### Fait
- `tools/mobile_geo/install_or_update.sh` (installation ET mise à jour mensuelle, `crontab.example`) : Valhalla
  (`ghcr.io/valhalla/valhalla-scripted:3.9.2`, Geofabrik Québec + Ontario) sur 127.0.0.1:8002 ; Photon 1.0.1
  (base du Canada de graphhopper, mise à jour chaque semaine chez eux) sur 127.0.0.1:2322, limité au Québec et à
  l'Ontario par la requête. Données dans `/home/simpleip/geo-data` (hors du dépôt).
- `pages/Navigation.jsx` + `navmath.js` : carte plein écran MapLibre qui suit la position, mode sens de la route / nord en
  haut, itinéraire, prochaine manœuvre en gros (flèche + distance) et la suivante en petit, voix française (Web Speech,
  bouton muet), recalcul après 3 positions à plus de 50 m du trajet, heure d'arrivée + temps et distance restants,
  « Arrivé chez … » (le déplacement reste ouvert), « Retour » (point de départ ou bureau), recherche de n'importe quelle
  adresse ou commerce (clients ERPCRM en premier).
- Sans déplacement en cours, la navigation demande d'en démarrer un (jamais de GPS hors déplacement).

### Décision
- **D26. Tuiles OpenFreeMap** (gratuites, sans clé, usage en production permis, pas tile.openstreetmap.org) ;
  `MAP_STYLE_URL` dans `config.py` pour passer à des tuiles auto-hébergées plus tard.
- **D27. Écran allumé sur la page Navigation, même sans déplacement** (demande de Philippe, 2026-12-09) : `holdScreen()`
  dans `tracker.js`. L'écran reste allumé tant que la page est ouverte et se libère quand on change de page, sauf pendant
  un déplacement : là, il reste allumé sur toutes les pages, comme avant. Le Wake Lock est redemandé au retour dans l'app.
  Ajout 2026-12-11 (Philippe : « l'écran s'est fermé ») : aussi sur la page Téléphone et pendant tout appel, sinon
  l'iPhone met la page en pause et le poste se déconnecte.
  Vérifié dans un navigateur : demandé sur /m/nav, relâché au retour à l'accueil.
- **D28. Cartes : Québec + Ontario gardés** même si Philippe ne sort pas du Québec : Montréal → Gatineau passe souvent
  par la 417 en Ontario. Sans l'Ontario, l'itinéraire ferait un détour et les km seraient faussés. Accepté par Philippe.
- **D29. Pas de navigation en arrière-plan** : une app web est mise en pause dès qu'elle est cachée (iPhone comme Android)
  et ne peut pas revenir seule à l'écran ; il faudrait une app des magasins, exclue. Philippe laisse l'app ouverte
  pendant le déplacement : la carte de l'app reste la principale.
- **D30. Bouton « Autre app ↗ » en secours** (demande de Philippe, 2026-12-10, pour les détours) : sur la carte, avec une
  destination, il propose Google Maps, Plans (Apple) ou Waze par leurs liens universels (ouvrent l'app installée).
  Le déplacement reste ouvert. Au retour dans l'app, le trou est bouché par l'itinéraire de Valhalla et marqué « estimé » :
  c'est la route la plus courte, donc un détour n'est pas compté au-delà. Vérifié dans un navigateur (liens avec la
  vraie destination, pas de défilement horizontal).
- **D31. « Aller chez le client » toujours affiché dans un ticket** (demande de Philippe, 2026-12-10) : avant, le
  bouton était caché quand le client n'avait pas d'adresse (7 de ses 39 tickets : Groupe Lion force, Nanotech
  Informatique). Maintenant, sans adresse, la carte s'ouvre sur la recherche pré-remplie par le nom du client, avec
  « Aucune adresse pour ce client dans l'ERP : cherche-la ou tape-la. ». Le déplacement n'est démarré (GPS) qu'au choix
  de la destination et reste lié au ticket. Vérifié dans un navigateur sur un vrai ticket de Groupe Lion force
  (déplacement envoyé avec le ticket et la compagnie) et sur un ticket avec adresse (inchangé).
- **D32. Taux ARC lu automatiquement chaque nuit** (demande de Philippe, 2026-12-10, « chaque jour ») :
  `core/mobile_cra_sync.py` (tâche de fond du leader `run_cra_rate_poller`, une fois par jour après 1 h, heure de
  l'entreprise, rattrapée le jour même si le serveur était arrêté). Elle lit le tableau « Prescribed per-kilometre rates » de la
  page de l'ARC (`CRA_KM_RATES_URL` dans `config.py`) avec la bibliothèque standard. Elle ne garde que l'année précédente,
  l'année en cours et la suivante. Les taux identiques ne sont pas réécrits. Une année nouvelle ou un taux différent est
  écrit, journalisé (`taux_arc_auto`, avec l'ancien taux) et recalcule les dépenses non remboursées (jamais les
  remboursées). Garde-fous : taux entre 0,30 $ et 2 $, 2ᵉ palier ≤ 1ᵉʳ, limite lue dans l'en-tête. Une page illisible
  ou injoignable n'écrit rien, affiche une alerte à l'administrateur et fait réapparaître le formulaire manuel dans
  Paramètres. Sinon, les taux s'affichent seulement. État dans `app_settings.mobile_cra_sync`. Première lecture,
  2026-12-10 : 2026 = 0,73 / 0,67 / 5 000 km ajouté (chiffres de Philippe confirmés par l'ARC et Finances Canada).
  Tests : `tests/test_mobile_cra_sync.py` sur la vraie page sauvegardée.
- **D33. Bonus Simple IP retiré des Paramètres** (Philippe, 2026-12-10) : au-delà du taux ARC, l'allocation devient
  imposable pour l'employé, ce qui compliquerait tout. Aucun bonus n'était entré. La table `km_bonus` et le calcul restent
  (bonus = 0, rien d'effacé) ; la fiche d'une dépense n'affiche plus « + bonus 0,00 $ ».
- **D34. Véhicule de compagnie** (Philippe, 2026-12-10 : « mettre à l'employé s'il a un véhicule de compagnie… voir s'il
  l'utilise de façon abusée… un portail un peu différent… avec essence comme dépenses » ; GO « oui… je ne l'utiliserai
  pas de suite »). Tables `company_vehicles` (un employé = un véhicule) et `vehicle_odometer` ; `mobile_trips.vehicle_id`
  et `km_corrected` ; `employee_expenses.vehicle_id` ; `employee_expense_categories.company_vehicle_only`. Migration
  `15a7f5537e08`, additive ; elle marque « Essence » comme réservée.
  - Les déplacements de l'employé deviennent le **registre du véhicule** : aucune dépense de km, aucun remboursement. À
    l'arrêt, il peut cocher « J'ai pris mon auto personnelle », et c'est alors remboursé au km.
  - **Odomètre** au début de chaque mois, avec un rappel dans l'app. Un relevé n'est jamais plus bas qu'un plus ancien.
    Km du mois = relevé suivant − relevé du mois ; **km personnels = km du mois − registre** (signal d'abus et donnée de
    l'avantage imposable).
  - **Essence** : seulement pour l'employé qui a un véhicule (serveur et écran), reliée au véhicule. L'essence de l'auto
    personnelle est déjà couverte par le taux ARC au km.
  - Administrateur : section « Véhicule de compagnie » dans la fiche de l'employé, dans ERPCRM (confier, ce mois-ci,
    mois passé, rapport de l'année, tracé du déplacement en cours mis à jour toutes les 20 s). Déplacée de l'app le
    2026-12-11 (Philippe : « c'était pour le configurer dans mon employé et non pas dans l'application »).
  - **Avis Loi 25, version 2** (registre, odomètre, tracé en cours visible par l'administrateur) : chacun l'accepte de
    nouveau une fois.
  - Limite dite à Philippe : l'app ne voit que les déplacements démarrés ; un usage sans l'app ne paraît qu'à
    l'odomètre (sinon, une boîte GPS dans le véhicule).
  - Vérifié : `tests/test_mobile_vehicles.py` (registre sans dépense, auto personnelle, odomètre plus bas refusé, km
    personnels 1 500, essence refusée sans véhicule et reliée sinon) ; écrans à 390 px.
- **D35. Poste SIP dans l'app (point 2)** (Philippe, 2026-12-10 : « on commence le point 2 avec ton idée »).
  - **Signalisation** : le téléphone (JsSIP 3.10.1 + WebRTC) se connecte à `wss://portail.simpleip.tel/api/v1/mobile/sip-ws?token=…`
    (`endpoints/mobile_sip.py`, route nginx dédiée), qu'ERPCRM relaie vers `wss://{serveur VoIP d'Admin › Intégrations}/ws`
    sur le réseau interne. Raison : un navigateur refuse sans recours le certificat auto-signé du UCM, et un réglage IP
    par IP n'est pas nécessaire. Le relais vérifie le jeton de l'employé et son poste.
  - **Voix** : directe entre le téléphone et le UCM. WebRTC essaie l'adresse privée et l'adresse publique, avec STUN
    `SIP_STUN_URLS` dans `config.py`. C'est l'idée de Philippe (privée à la maison, publique en LTE), faite automatiquement.
    Ports de Philippe : UDP 10000 à 20000 vers 192.168.1.5. L'interface d'administration du UCM (22009) n'a pas besoin
    d'être ouverte sur Internet pour l'app.
  - **Compte** : `mobile_sip_accounts` (mot de passe chiffré, migration `1b95b7c0d539`). Philippe, 2026-12-10 : « ça dans
    employé de l'application web ordinateur ». Il est réglé par l'administrateur dans ERPCRM, **Admin › Utilisateurs ›
    Modifier**, champ « Mot de passe SIP du poste (app cellulaire) » sous « Poste téléphonique ». Routes
    `/v1/admin/users/{id}/sip-password` ; le mot de passe n'est jamais réaffiché. Le poste vient de la fiche
    (`users.voip_extension`, une seule source). L'app se connecte toute seule ; sa page Téléphone ne montre que l'état
    et le clavier.
  - **Écrans** :
    - appel entrant : contact, compagnie, ticket en cours, factures en souffrance ; Répondre / Refuser ; « Ticket-… —
      répondre et ouvrir le ticket » ouvre le ticket avec le chrono et la note en haut ;
    - barre d'appel en bas, sur toutes les pages : **Muet**, avec un bandeau « le client ne t'entend pas (tu peux
      dicter ta note) » (la piste du micro est coupée), **Attente**, **Raccrocher** ;
    - tous les « Appeler » de l'app passent par le poste quand il est connecté, sinon par le composeur du téléphone.
  - **Chrono du ticket dans l'app** : `/mobile/tickets/{id}/timer` (mêmes règles que l'ERP, jamais de pause des autres
    chronos d'office) et `/mobile/presence` chaque minute. Sans ce signal, l'ERP arrête les chronos après 5 min.
  - **Fait en passant** : `privileges.guard` reçoit maintenant `HTTPConnection` au lieu de `Request`. Sans ce
    changement, aucune route WebSocket ne pouvait exister (TypeError). Le comportement HTTP est identique ; une
    WebSocket compte comme une lecture.
  - **Limites dites à Philippe** :
    - il ne sonne que l'app ouverte à l'écran ;
    - le haut-parleur ou l'écouteur est choisi par le téléphone, pas par une page web ;
    - la dictée au clavier pendant un appel (micro déjà pris) est à essayer sur son iPhone.
  - **Vérifié** :
    - `tests/test_mobile_sip.py` (mot de passe chiffré en base, rendu à son propriétaire, changement de poste sans le
      retaper, qui appelle, chrono démarré et en pause, présence) ;
    - relais : refus sans jeton et sans poste, en local et par Internet ; `/ws` du UCM ouvert avec le sous-protocole sip ;
    - écrans simulés à 390 px.
  - **Pas encore fait** : le premier vrai enregistrement et le premier vrai appel (il manque WebRTC sur le 221 et le
    mot de passe SIP).


---

## Phase 7 — Suivi et administration (2026-12-09)

### Fait
- « Mes dépenses » : semaine / mois / année, totaux (km, kilométrage, reçus, à rembourser), statut de chaque dépense
  (Active, À vérifier, Retirée + raison, Remboursée), détail avec tracé (km) ou photo (reçu), correction des km.
- « Dépenses des employés » (admin) : par employé et par période, tracé et photo, retrait avec raison obligatoire,
  annulation du retrait, journal (qui, quand, quoi), « Marquer remboursé » (lot), exports CSV et PDF : registre de
  kilométrage (date, départ, destination, motif, client/ticket, km, taux, montant) et liste des reçus (TPS et TVQ
  séparées, lien vers chaque photo).
- « Paramètres » (admin) : adresse du bureau, taux ARC par année (2 paliers + limite), bonus Simple IP par date d'entrée
  en vigueur, catégories (renommer, relier à une catégorie comptable, désactiver, ajouter), ligne « le bonus pourrait être
  imposable — à valider avec votre comptable ». Alerte « Entrez le taux ARC de [année] » tant qu'il manque.
- Un nouveau taux ou bonus recalcule les dépenses non remboursées (jamais une remboursée).

---

## Phase 8 — Vérification finale, point par point (2026-12-09)

Légende : ✅ fait et vérifié ici · 🟡 fait, à essayer sur un vrai téléphone · ⏳ en cours

| Section du prompt | État | Où / comment c'est vérifié |
|---|---|---|
| 0. Analyse, réutilisation, rien de cassé, migrations additives réversibles, phases notées, tests | ✅ | Phase 1-2 ; migration up/down/up ; 25 tests ; ERP web ouvert sans erreur ; diff des fichiers existants relu (5 fichiers, ajouts seulement) |
| 1. PWA installable iPhone/Android, aide, gros boutons, français, HTTPS | ✅ 🟡 | `/m` sur portail.simpleip.tel (Let's Encrypt) ; manifest + service worker servis ; page `/m/aide` |
| 1. Mises à jour automatiques, cache maîtrisé | ✅ | Service worker « réseau d'abord » limité à `/m/` (D21) |
| 1. Hors ligne (points, déplacements, reçus) + « en attente de synchronisation » | ✅ 🟡 | IndexedDB + file rejouée ; renvoi sans doublon testé côté serveur |
| 1. iPhone en arrière-plan : Wake Lock, alerte HH:MM, trou estimé par l'itinéraire, marqué « estimé » | ✅ 🟡 | `tracker.js`, `mobile_km.py` (test du trou), pointillé orange sur le tracé |
| 2. Comptes employés existants, session persistante avec renouvellement, déconnexion, 2 rôles | ✅ | Test API : connexion, renouvellement (l'ancien jeton refusé), déconnexion (révoqué), mauvais mot de passe |
| 3. Recherche (nom, contact, téléphone, adresse) pendant la frappe, fiches, Appeler/Texto/Courriel/Y aller | ✅ 🟡 | Écrans vérifiés à 390 px ; recherche testée par l'API |
| 4. Tickets : visibilité, plusieurs employés (table de liaison, ancien champ gardé), onglets, filtres, tri, détail, statut, note, M'assigner, Aller chez le client, déplacements/dépenses liés | ✅ | Test API : ticket d'un autre refusé (403), admin le voit, M'assigner, note ; écrans vérifiés |
| 5. Navigation intégrée (carte, sens de la route/nord, virage par virage, voix, recalcul, arrivée, Retour, Wake Lock) | ✅ 🟡 | `Navigation.jsx` ; décodage Valhalla testé (pytest) |
| 5. Valhalla et Photon auto-hébergés Québec + Ontario, script d'installation et de mise à jour mensuelle, interface de calcul d'itinéraire | ✅ | Installés le 2026-12-09 ; vrais itinéraires par l'API mobile en français (voir « Installation des cartes » ci-dessous) |
| 6. Déplacements : démarrage (ticket, client, rapide), bandeau, points 5 s/15 m, filtrage, Haversine, aller-retour, lots | ✅ | Tests km (précision, saut, arrêt, mouvement lent, aller-retour) ; parcours navigateur simulé |
| 6. Arrêt : motif, lien après coup, note, km et montant avant confirmation ; correction (GPS gardé, visible par l'admin) ; oublié > 12 h ; dépense créée | ✅ | Test API (correction → journal « correction_km ») ; écran d'arrêt vérifié |
| 6. Loi 25 : GPS seulement pendant un déplacement, avis à accepter, tracé employé + admin seulement | ✅ | Test API : tracé d'un autre employé = 404 ; avis obligatoire avant l'app |
| 7. Taux = ARC 2 paliers + bonus qui suit l'ARC, cumul par employé/année, tables, adresse du bureau, alerte de janvier, taux de l'année précédente « à confirmer », recalcul des non remboursées, taux enregistrés sur chaque dépense, remboursées intouchables, ligne sur l'impôt | ✅ | Tests taux (exemple 0,45 + 0,10 → 0,55 puis 0,47 → 0,57 ; paliers ; année manquante) ; test API (remboursée inchangée après un nouveau taux) |
| 8. Reçus : caméra, image/PDF, redressement + compression, Zéko, vérification, champs non lus visibles, catégories modifiables, client/ticket, note, mode de paiement, saisie manuelle, relecture, photo gardée (non publique), hors ligne | ✅ 🟡 | Test API (reçu déposé, vérifié) ; lecture Zéko réelle d'un reçu |
| 9. Mes dépenses (semaine/mois/année, totaux, statuts) ; admin : par employé et période, tracé et photo, retrait avec raison (statut), annulation, journal, remboursement par lot, exports CSV/PDF (kilométrage, reçus TPS/TVQ + liens photos) | ✅ | Test API (retrait, annulation, remboursement, CSV, PDF) |
| 10. Accueil : recherche, 3 gros boutons, bandeau, mes tickets, synchronisation, menu (admin : Dépenses des employés, Paramètres) | ✅ | Capture d'écran de l'accueil |

### Installation des cartes (2026-12-09)
- `tools/mobile_geo/install_or_update.sh all` : 20 h 24 → 21 h 36 (Photon prêt à 20 h 42 ; données OSM du Québec et de
  l'Ontario 38 min ; construction des tuiles Valhalla 16 min).
- Espace : Photon 7,6 Go, Valhalla 4,2 Go (`/home/simpleip/geo-data`) ; mémoire au repos : Valhalla ~260 Mo, Photon ~470 Mo.
  Les deux conteneurs redémarrent seuls (`unless-stopped`), sur 127.0.0.1 seulement.
- Vérifié par `/api/v1/mobile/geo/route` : Joliette → Montréal 82,1 km, 1 h 03 ; Montréal → Ottawa 203 km ; Montréal →
  Toronto 544 km ; réponse en moins de 0,8 s, consignes en français (« Conduisez vers le sud-ouest sur Boulevard
  Manseau. »). `/geo/search` « rue Notre-Dame Joliette » : adresses de Joliette par Photon.
- Mise à jour mensuelle ajoutée à la crontab (1er du mois, 3 h). Photon garde l'ancienne base jusqu'à ce que la nouvelle
  réponde. Valhalla est reconstruit sur place : environ 15 min sans itinéraire. Pendant ce temps, les km d'un trou GPS
  prennent la ligne droite × 1,3 et la navigation affiche « Service d'itinéraire injoignable ».

### Écarts assumés (notés plutôt que cachés)
- **D36. Poste SIP : places du poste et voix hors du bureau** (2026-12-11, premier vrai essai de Philippe : « ça ne marche pas »).
  - Le UCM limite le nombre d'enregistrements du poste (« Concurrent Registrations » : 2 pour le 221). L'app s'enregistre
    pour 90 s (minimum du UCM), et le relais retire son enregistrement dès que le cellulaire se déconnecte (même
    connexion au UCM, sinon il ne le reconnaît pas). Poste plein : l'app réessaie toute seule toutes les 20 s.
  - Le UCM n'annonce que son adresse privée pour la voix ; le relais ajoute le même port sur l'**Adresse publique** du
    serveur VoIP (Admin › Intégrations › Serveur VoIP › Modifier, réglable par client, aucune IP dans le code). Le
    cellulaire garde la première qui répond.
  - Le relais note chaque échange SIP dans le journal d'ERPCRM (1re ligne et quelques en-têtes, jamais l'authentification
    ni la voix) : c'est ce qui a permis de trouver la cause.
- **Dépense dans les livres au remboursement, pas à l'arrêt** (D7/D16) : la dépense de l'employé existe dès l'arrêt
  (comptée tout de suite, visible partout) ; seule l'écriture dans `expenses` (Achats) attend le remboursement, pour que
  les livres ne bougent pas quand une dépense est retirée ou recalculée en janvier.
- **Noms des tables en anglais** (`km_rates_cra`, `km_bonus`) comme toutes les tables d'ERPCRM ; ce sont les tables
  « taux_km_arc » et « bonus_km_simple_ip » du prompt.
- **Adresse d'intervention du ticket** : ce champ n'existe pas dans les tickets ; « Aller chez le client » prend l'adresse
  de service (site principal) de la compagnie, puis les autres, puis la recherche par le nom du client (D31). À ajouter si tu veux une adresse par ticket.
- **Alerte du taux ARC** : affichée dès que le taux de l'année en cours manque (pas seulement en janvier).

### Reste à faire / à essayer
1. **Toi, dans Paramètres de l'app** : entrer le taux ARC 2026 (seul 2025 est entré : 0,72 / 0,66), le bonus si tu en veux
   un, l'adresse du bureau.
2. **Comptes des employés** : seul ton compte est actif dans ERPCRM ; chaque employé a besoin d'un compte (Admin →
   Utilisateurs) avec un rôle autre qu'administrateur.
3. **Premier vrai essai sur téléphone** (je n'ai pas de téléphone ici) : installation, GPS, caméra, voix, écran allumé,
   passage en arrière-plan sur iPhone.
4. **Lenteur de Zéko** : 16 min pour lire un reçu le 2026-12-09 ; l'employé peut tout entrer à la main sans attendre.
5. **Photos HEIC choisies dans les fichiers d'un Android** : le navigateur ne sait pas toujours les convertir ; Zéko ne
   les lit pas → saisie à la main (la photo est gardée quand même). La caméra de l'app donne du JPEG.
6. **Plusieurs assignés dans l'ERP web** : tu as dit que tu l'ajouterais ; la table `ticket_assignees` est prête, le web
   continue d'utiliser `assigned_to_id` sans rien casser.
