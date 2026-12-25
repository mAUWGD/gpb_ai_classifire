import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command }) => ({
  plugins: [react()],
  ...(command === 'serve' && {
    server: {
      https: {
        cert: readFileSync(new URL('../.local-auth/tls/localhost.crt', import.meta.url)),
        key: readFileSync(new URL('../.local-auth/tls/localhost.key', import.meta.url)),
      },
      proxy: { '/v1': { target: 'http://127.0.0.1:8000', ws: true } },
    },
  }),
}))
