import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => ({
  plugins: [react(), {
    name: 'operator-link',
    configureServer(server) {
      server.middlewares.use('/operator', (_request, response) => {
        response.writeHead(302, { Location: process.env.OPERATOR_UI_URL || 'https://localhost:5174/operator' })
        response.end()
      })
    },
  }],
  ...(command === 'serve' && {
    server: {
      port: 5173,
      strictPort: true,
      https: {
        cert: readFileSync(new URL('../.local-auth/tls/localhost.crt', import.meta.url)),
        key: readFileSync(new URL('../.local-auth/tls/localhost.key', import.meta.url)),
      },
      proxy: { '/v1': { target: process.env.DEMO_BACKEND_URL || 'http://127.0.0.1:8000', ws: true } },
    },
  }),
}))
