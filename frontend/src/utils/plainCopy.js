// TASK-047.33 (Philippe 2026-12-18/19 : le texte copié d'un ticket arrivait en gras dans ses logiciels) : une copie faite
// dans un élément marqué data-plain-copy (messages du ticket) part en texte simple -- ni gras, ni couleur du thème
// sombre, ni police -- et garde ses retours de ligne, quel que soit le logiciel où on colle.
const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

function onCopy(e) {
  const sel = window.getSelection()
  if (!sel || sel.isCollapsed || !e.clipboardData) return
  const inside = n => { const el = n?.nodeType === 1 ? n : n?.parentElement; return !!el?.closest('[data-plain-copy]') }
  if (!inside(sel.anchorNode) || !inside(sel.focusNode)) return
  const text = sel.toString().replace(/\r\n?/g, '\n')
  e.clipboardData.setData('text/plain', text)
  e.clipboardData.setData('text/html', `<div>${text.split('\n').map(l => esc(l) || '<br>').map(l => `<div>${l}</div>`).join('')}</div>`)
  e.preventDefault()
}

let on = false
export function installPlainCopy() {
  if (on) return
  on = true
  document.addEventListener('copy', onCopy)
}
