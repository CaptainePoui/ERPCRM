// TASK-042.25 : suivi des transactions a l'import d'un releve (Philippe, 2026-11-27). Petit carre (crochet vert ou
// triangle jaune) A L'EXTERIEUR de la boite, en haut a gauche, dont le coin chevauche celui de la boite sur 1/4 de son
// arete. Taille = hauteur d'une carte de Zeko (environ 2 cm a son ecran 1920) : ni enorme (« programme d'enfant »),
// ni minuscule (lisible). Crochet vert = le fichier se raccroche a ce qui est deja dans le compte (suivi confirme,
// trou comble, rien de nouveau, fichier deja envoye) ; triangle jaune = un cote ne se raccroche pas.
const S = 72                       // arete du carre (px)
const OUT = S * 3 / 4              // 3/4 dehors, 1/4 chevauche le coin de la boite

const fmtD = d => d ? new Date(d + 'T00:00:00').toLocaleDateString('fr-CA', { day: 'numeric', month: 'short', year: 'numeric' }) : ''

function label(r) {
  if (r.continuity === 'confirmed') return 'Suivi de transactions confirmé'
  if (r.continuity === 'filled') return 'Trou comblé'
  if (r.continuity === 'nothing_new') return 'Rien de nouveau : toutes ces transactions sont déjà là'
  if (r.continuity === 'already_sent') return 'Fichier déjà envoyé'
  if (r.continuity === 'gap') {
    const parts = [r.gap_before && `avant le ${fmtD(r.gap_before)}`, r.gap_after && `après le ${fmtD(r.gap_after)}`].filter(Boolean)
    return `Aucun suivi de transaction : trou possible ${parts.join(' et ')}`
  }
  return null
}

function Badge({ ok }) {
  return (
    <div aria-hidden="true" style={{ position: 'absolute', top: -OUT, left: -OUT, width: S, height: S, borderRadius: 10, boxSizing: 'border-box',
      background: ok ? '#16A34A' : '#EAB308', border: '2px solid var(--c-surface)', boxShadow: '0 1px 4px rgba(0,0,0,.18)',
      display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      {ok ? (
        <svg viewBox="0 0 24 24" width={S * 0.62} height={S * 0.62}>
          <path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="#fff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" width={S * 0.62} height={S * 0.62}>
          <path d="M12 3L22 20.5H2z" fill="none" stroke="#422006" strokeWidth="2.2" strokeLinejoin="round" />
          <path d="M12 9.5v5" stroke="#422006" strokeWidth="2.4" strokeLinecap="round" />
          <circle cx="12" cy="17.6" r="1.3" fill="#422006" />
        </svg>
      )}
    </div>
  )
}

// r = reponse du serveur a l'import (ou a l'apercu quand rien n'est nouveau) ; children = le detail habituel
export default function ImportResultBox({ r, children, style }) {
  const gap = r.continuity === 'gap'
  const text = label(r)
  return (
    <div style={{ position: 'relative', borderRadius: 8, fontSize: 13,
      padding: text ? `${S / 4 + 6}px 12px 8px ${S / 4 + 10}px` : '8px 12px',
      ...(text ? { marginTop: OUT, marginLeft: OUT } : {}),
      ...(gap ? { background: 'var(--c-tint-amber)', border: '1px solid #FDE68A', color: 'var(--c-on-amber)' }
              : { background: 'var(--c-tint-green)', border: '1px solid #A7F3D0', color: 'var(--c-on-green)' }), ...style,
      ...(text && style?.marginTop != null ? { marginTop: Math.max(style.marginTop, OUT) } : {}) }}>
      {text && <Badge ok={!gap} />}
      {text && <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 2 }}>{text}</div>}
      {children}
    </div>
  )
}
