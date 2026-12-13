// Style de carte (MapLibre) : donné par le serveur (/me → map_style_url, tuiles OpenFreeMap par défaut, jamais
// tile.openstreetmap.org) ; gardé en mémoire locale pour le hors-ligne.
const FALLBACK = 'https://tiles.openfreemap.org/styles/liberty'
export function mapStyle() {
  try { return localStorage.getItem('m_map_style') || FALLBACK } catch { return FALLBACK }
}
export function setMapStyle(url) { try { if (url) localStorage.setItem('m_map_style', url) } catch { /* privé */ } }
