#!/usr/bin/env bash
# App mobile ERPCRM (TASK-064) : itinéraires (Valhalla) et recherche d'adresses (Photon) auto-hébergés.
# Données OpenStreetMap du Québec et de l'Ontario. Les deux services écoutent sur 127.0.0.1 seulement
# (le backend ERPCRM les appelle ; rien n'est ouvert sur Internet).
#
# Installation et mise à jour mensuelle : même script (idempotent).
#   ./install_or_update.sh            -> télécharge les données récentes, reconstruit, redémarre sans coupure longue
#   ./install_or_update.sh valhalla   -> seulement les itinéraires
#   ./install_or_update.sh photon     -> seulement les adresses
# Mise à jour mensuelle : voir crontab.example (1er du mois, 3 h du matin).
set -euo pipefail

DATA="${GEO_DATA:-/home/simpleip/geo-data}"
VALHALLA_IMAGE="ghcr.io/valhalla/valhalla-scripted:3.9.2"
JAVA_IMAGE="eclipse-temurin:21-jre"
PHOTON_VERSION="1.0.1"                                   # format de base « 1.0 » des extraits Photon
PHOTON_DB="https://download1.graphhopper.com/public/north-america/canada/photon-db-canada-1.0-latest.tar.bz2"
PBFS=("https://download.geofabrik.de/north-america/canada/quebec-latest.osm.pbf"
      "https://download.geofabrik.de/north-america/canada/ontario-latest.osm.pbf")
UA="erpcrm-geo-setup/1.0"
WHAT="${1:-all}"
log() { echo "[$(date '+%F %T')] $*"; }

mkdir -p "$DATA/valhalla" "$DATA/photon" "$DATA/logs"
FREE_GB=$(df -BG --output=avail "$DATA" | tail -1 | tr -dc 0-9)
if [ "$FREE_GB" -lt 30 ]; then log "Moins de 30 Go libres ($FREE_GB Go) : arrêt"; exit 1; fi

valhalla() {
  log "Valhalla : téléchargement des données OSM (Québec, Ontario)"
  for u in "${PBFS[@]}"; do
    f="$DATA/valhalla/$(basename "$u")"
    curl -fsSL -A "$UA" -z "$f" -o "$f.part" "$u" && { [ -s "$f.part" ] && mv "$f.part" "$f" || rm -f "$f.part"; }
  done
  log "Valhalla : construction des tuiles (30 à 90 min)"
  docker rm -f erpcrm-valhalla >/dev/null 2>&1 || true
  # Le conteneur scripté construit les tuiles à partir des .pbf présents dans /custom_files, puis sert sur 8002.
  docker run -d --name erpcrm-valhalla --restart unless-stopped \
    -p 127.0.0.1:8002:8002 \
    -v "$DATA/valhalla:/custom_files" \
    -e use_tiles_ignore_pbf=False -e force_rebuild=True -e build_elevation=False \
    -e build_admins=True -e build_time_zones=True -e serve_tiles=True -e server_threads=4 \
    "$VALHALLA_IMAGE" >/dev/null
  for i in $(seq 1 720); do
    if curl -fs "http://127.0.0.1:8002/status" >/dev/null 2>&1; then log "Valhalla prêt"; return 0; fi
    sleep 10
  done
  log "Valhalla : pas prêt après 2 h (docker logs erpcrm-valhalla)"; return 1
}

photon() {
  local jar="$DATA/photon/photon-$PHOTON_VERSION.jar"
  [ -s "$jar" ] || curl -fsSL -A "$UA" -o "$jar" "https://github.com/komoot/photon/releases/download/$PHOTON_VERSION/photon-$PHOTON_VERSION.jar"
  log "Photon : téléchargement de la base du Canada (~4,6 Go) et décompression"
  rm -rf "$DATA/photon/new" && mkdir -p "$DATA/photon/new"
  curl -fsSL -A "$UA" "$PHOTON_DB" | bzip2 -cd | tar x -C "$DATA/photon/new"
  [ -d "$DATA/photon/new/photon_data" ] || { log "Photon : archive inattendue"; return 1; }
  # Remplacement : l'ancienne base reste jusqu'à ce que la nouvelle soit en place (coupure de quelques secondes)
  docker rm -f erpcrm-photon >/dev/null 2>&1 || true
  rm -rf "$DATA/photon/old"; [ -d "$DATA/photon/photon_data" ] && mv "$DATA/photon/photon_data" "$DATA/photon/old"
  mv "$DATA/photon/new/photon_data" "$DATA/photon/photon_data" && rm -rf "$DATA/photon/new"
  docker run -d --name erpcrm-photon --restart unless-stopped \
    -p 127.0.0.1:2322:2322 -e JAVA_TOOL_OPTIONS="-Xmx3g" \
    -v "$DATA/photon:/photon" -w /photon \
    "$JAVA_IMAGE" java -jar "/photon/photon-$PHOTON_VERSION.jar" serve -data-dir /photon -listen-ip 0.0.0.0 -listen-port 2322 \
    -default-language fr >/dev/null
  for i in $(seq 1 60); do
    if curl -fs "http://127.0.0.1:2322/api?q=Joliette&limit=1" >/dev/null 2>&1; then log "Photon prêt"; rm -rf "$DATA/photon/old"; return 0; fi
    sleep 5
  done
  log "Photon : pas prêt après 5 min (docker logs erpcrm-photon)"; return 1
}

case "$WHAT" in
  valhalla) valhalla ;;
  photon) photon ;;
  all) photon; valhalla ;;
  *) echo "usage : $0 [all|valhalla|photon]"; exit 2 ;;
esac
log "Terminé"
