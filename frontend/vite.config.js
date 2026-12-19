import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // TASK-064.4 : une mise en ligne n'efface plus les fichiers de la version d'avant (une copie de l'app gardée dans un
  // cellulaire les demande encore : écran blanc sinon) ; « npm run build » efface seulement ceux de plus de 30 jours (postbuild).
  build: { emptyOutDir: false },
  server: {
    port: 3010,
    allowedHosts: ['portail.simpleip.tel'],
    proxy: {
      '/api': 'http://localhost:8010',
    },
  },
})
