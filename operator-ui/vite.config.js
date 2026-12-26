import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => ({
  plugins: [react(), {
    name: 'demo-site-link',
    configureServer(server) {
      server.middlewares.use('/v1/tickets', (request, response, next) => {
        if (['cross-site', 'same-site'].includes(request.headers['sec-fetch-site'])) {
          response.writeHead(403)
          response.end()
          return
        }
        next()
      })
      server.middlewares.use('/demo', (_request, response) => {
        response.writeHead(302, { Location: process.env.DEMO_SITE_URL || 'https://localhost:5173/' })
        response.end()
      })
    },
  }],
  ...(command === 'serve' && {
    server: {
      port: 5174,
      strictPort: true,
      https: {
        cert: readFileSync(new URL('../.local-auth/tls/localhost.crt', import.meta.url)),
        key: readFileSync(new URL('../.local-auth/tls/localhost.key', import.meta.url)),
      },
      proxy: {
        '^/v1/tickets(?:/[^/?]+(?:/(?:reply|status))?)?(?:\\?|$)': {
          target: process.env.OPERATOR_BACKEND_URL || 'http://127.0.0.1:8000',
          headers: { Authorization: `Bearer ${process.env.OPERATOR_UI_TOKEN || 'dev-operator'}` },
        },
        '/v1': { target: process.env.OPERATOR_BACKEND_URL || 'http://127.0.0.1:8000', ws: true },
      },
    },
  }),
}))
