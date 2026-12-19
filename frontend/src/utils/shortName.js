// Nom long coupé (Philippe 2026-12-18 : « maximum 50 caractères… mettre la souris dessus et le voir au complet ») :
// shortName(nom) -> texte affiché ; fullTitle(nom) -> le nom complet en infobulle, seulement s'il a été coupé.
export const NAME_MAX = 50
export function shortName(s, max = NAME_MAX) {
  const t = String(s || '')
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t
}
export function fullTitle(s, max = NAME_MAX) {
  const t = String(s || '')
  return t.length > max ? t : undefined
}
