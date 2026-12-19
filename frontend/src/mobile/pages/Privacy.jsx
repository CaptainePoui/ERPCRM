// Avis Loi 25 (Québec) à accepter au premier usage.
import { useState } from 'react'
import mapi, { errMsg } from '../mapi'

export default function Privacy({ onAccepted }) {
  const [err, setErr] = useState(null)
  async function accept() {
    try { await mapi.post('/consent'); onAccepted() } catch (e) { setErr(errMsg(e)) }
  }
  return (
    <div className="m-app"><main className="m-main">
      <div className="m-card">
        <h2>Ta vie privée et le GPS</h2>
        <p>L'app Simple IP utilise la position GPS de ton téléphone <b>seulement pendant un déplacement que tu démarres
          toi-même</b> (bouton « Déplacement rapide », « Y aller » ou « Aller chez le client »), pour calculer tes kilomètres
          et te guider. Elle s'arrête quand tu appuies sur « Arrêter ».</p>
        <ul>
          <li>Aucun suivi en dehors d'un déplacement démarré par toi. Avant un déplacement, la carte lit ta position une seule fois pour se centrer sur toi et classer les adresses que tu cherches ; cette position n'est pas gardée.</li>
          <li>Le tracé détaillé de tes déplacements est visible par toi et par l'administrateur de Simple IP seulement.</li>
          <li>Il sert à calculer le remboursement de ton kilométrage et à tenir le registre exigé par l'ARC et Revenu Québec.</li>
          <li>Si un véhicule de compagnie t'est confié : tes déplacements forment le registre du véhicule (km d'affaires) et
            tu entres l'odomètre au début de chaque mois ; l'administrateur compare les deux (usage personnel, avantage
            imposable) et peut voir le tracé d'un déplacement en cours.</li>
          <li>Les photos de tes reçus sont gardées sur le serveur de Simple IP (pièces justificatives, 6 ans).</li>
          <li>Tu peux demander à consulter ou faire corriger tes renseignements auprès de l'administrateur.</li>
        </ul>
        {err && <div className="m-err">{err}</div>}
        <button className="m-btn" onClick={accept}>J'ai lu et j'accepte</button>
      </div>
    </main></div>
  )
}
