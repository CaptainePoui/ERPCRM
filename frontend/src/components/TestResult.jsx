// Résultat d'un bouton « Tester » (Philippe 2026-12-13 : « ce serait cool d'avoir un résultat d'échec ou de succès, on
// aime le rouge et le vert, visuellement ça nous avertit ») : bandeau vert, rouge, ou « Test en cours… ».
// res : { busy } | { ok, text }

// Raison d'un échec de connexion au courriel, en clair (le détail technique reste en infobulle)
export function mailFailText(raw) {
  const s = String(raw || '')
  if (/timed out|Errno 110|Connection timed out/i.test(s)) return 'Le serveur de courriel ne répond pas (adresse du bureau bloquée ?)'
  if (/AUTHENTICATIONFAILED|Authentication failed|authentication|535/i.test(s)) return 'Mot de passe refusé par le serveur'
  if (/name resolution|Name or service not known|getaddrinfo/i.test(s)) return 'Adresse du serveur introuvable (Internet ou nom du serveur)'
  if (/refused|Errno 111/i.test(s)) return 'Le serveur refuse la connexion (port fermé)'
  return s.replace(/^Connexion impossible : /, '') || 'Connexion impossible'
}

export default function TestResult({ res, style }) {
  if (!res || (!res.busy && !res.text)) return null
  const c = res.busy ? { bg: 'var(--c-surface-2)', bd: 'var(--c-border-strong)', fg: 'var(--c-text)' }
    : res.ok ? { bg: 'rgba(5,150,105,.12)', bd: '#059669', fg: '#059669' } : { bg: 'rgba(220,38,38,.12)', bd: '#DC2626', fg: '#DC2626' }
  return (
    <div title={res.raw || undefined} style={{ marginTop: 6, padding: '8px 12px', borderRadius: 8, border: `1px solid ${c.bd}`, background: c.bg,
      color: c.fg, fontSize: 14, fontWeight: 600, lineHeight: 1.35, ...style }}>
      {res.busy ? 'Test en cours… (jusqu\'à une minute)' : `${res.ok ? '✓' : '✗ Échec :'} ${res.text}`}
    </div>
  )
}
