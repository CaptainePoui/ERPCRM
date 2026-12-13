// Aide à l'installation (iPhone/Safari et Android/Chrome). Pas d'App Store ni de Play Store.
export default function Help() {
  const url = `${location.origin}/m/`
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent)
  return (
    <div>
      <div className="m-card">
        <h2>Installer l'app Simple IP</h2>
        <p>L'app s'installe directement à partir du navigateur, sans App Store ni Play Store. Adresse : <b>{url}</b></p>
        <p className="m-muted">Une fois installée, elle s'ouvre comme une vraie app (icône Simple IP) et se met à jour toute seule.</p>
      </div>
      <div className="m-card" style={ios ? { border: '2px solid var(--m-blue)' } : {}}>
        <h2>📱 iPhone (Safari)</h2>
        <ol className="m-steps">
          <li>Ouvre <b>Safari</b> (pas Chrome) et va à <b>{url}</b>.</li>
          <li>Touche le bouton <b>Partager</b> (le carré avec une flèche vers le haut, en bas de l'écran).</li>
          <li>Fais défiler et touche <b>« Sur l'écran d'accueil »</b>.</li>
          <li>Touche <b>Ajouter</b>. L'icône Simple IP apparaît sur l'écran d'accueil.</li>
          <li>Ouvre l'app depuis cette icône, connecte-toi, puis autorise la <b>position</b> et l'<b>appareil photo</b> quand c'est demandé.</li>
        </ol>
        <div className="m-warn">Sur iPhone, une app web ne suit pas le GPS en arrière-plan : pendant un déplacement, garde l'app ouverte
          à l'écran (l'écran reste allumé tout seul). Si tu changes d'app, le trajet manquant sera estimé.</div>
      </div>
      <div className="m-card" style={!ios ? { border: '2px solid var(--m-blue)' } : {}}>
        <h2>🤖 Android (Chrome)</h2>
        <ol className="m-steps">
          <li>Ouvre <b>Chrome</b> et va à <b>{url}</b>.</li>
          <li>Touche le menu <b>⋮</b> (en haut à droite).</li>
          <li>Touche <b>« Installer l'application »</b> (ou « Ajouter à l'écran d'accueil »).</li>
          <li>Confirme avec <b>Installer</b>.</li>
          <li>Ouvre l'app depuis l'icône Simple IP, connecte-toi, puis autorise la <b>position</b> et l'<b>appareil photo</b>.</li>
        </ol>
      </div>
      <div className="m-card">
        <h2>Bon à savoir</h2>
        <ul>
          <li><b>Hors ligne</b> : les déplacements et les reçus pris sans réseau restent sur le téléphone et partent tout seuls au retour du réseau (« en attente de synchronisation » en haut).</li>
          <li><b>Mise à jour</b> : rien à faire, la nouvelle version arrive à la prochaine ouverture.</li>
          <li><b>Position refusée par erreur</b> : iPhone → Réglages › Safari › Position ; Android → appui long sur l'icône › Infos sur l'application › Autorisations.</li>
        </ul>
      </div>
    </div>
  )
}
