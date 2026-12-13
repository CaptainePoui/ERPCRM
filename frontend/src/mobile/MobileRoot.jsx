// Point d'entrée de l'app mobile seule (2026-12-11, Philippe sur LTE faible : « c'est super long, la page a même pas fini
// de loader ») : /m ne télécharge plus le code de l'ERP (4 Mo, 1,1 Mo compressé), seulement celui de l'app. main.jsx choisit
// ce point d'entrée ou l'ERP selon l'adresse ; la route /m/* de l'ERP reste pour une navigation depuis l'ERP.
import { createBrowserRouter, createRoutesFromElements, RouterProvider, Route } from 'react-router-dom'
import RouteError from '../RouteError'
import MobileApp from './MobileApp'

const router = createBrowserRouter(createRoutesFromElements(
  <Route errorElement={<RouteError />}>
    <Route path="/m/*" element={<MobileApp />} />
  </Route>
))

export default function MobileRoot() {
  return <RouterProvider router={router} />
}
