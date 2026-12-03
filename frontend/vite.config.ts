import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// Версия сборки: вшивается в код и кладётся в dist/build.json. Бэкенд сообщает её открытым вкладкам —
// вкладка со старой версией (например, после обновления из интерфейса) перезагружается сама.
const BUILD_ID = Date.now().toString(36)
const buildInfo = (): Plugin => ({
  name: 'omnex-build-id',
  apply: 'build',
  generateBundle() {
    this.emitFile({ type: 'asset', fileName: 'build.json', source: JSON.stringify({ build: BUILD_ID }) })
  },
})

// Бэкенд пускает POST и WebSocket только с адресов из ALLOWED_ORIGINS.
// Для локального dev-сервера подменяем Origin на разрешённый — но только для запросов
// с самого dev-сервера, чужие сайты по-прежнему получают отказ.
const DEV_ORIGINS = new Set(['http://localhost:5173', 'http://127.0.0.1:5173'])
const BACKEND_ORIGIN = process.env.DEV_BACKEND_ORIGIN || 'http://127.0.0.1:8787'

const fixOrigin = (proxyReq: { getHeader(n: string): unknown; setHeader(n: string, v: string): void }) => {
  const origin = proxyReq.getHeader('origin')
  if (typeof origin === 'string' && DEV_ORIGINS.has(origin)) proxyReq.setHeader('origin', BACKEND_ORIGIN)
}

// В разработке фронт ходит к бэкенду на ПК через прокси, как в проде через nginx.
export default defineConfig({
  plugins: [react(), tailwindcss(), buildInfo()],
  define: { __BUILD_ID__: JSON.stringify(BUILD_ID) },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8787',
        ws: true,
        configure: (proxy) => {
          proxy.on('proxyReq', fixOrigin)
          proxy.on('proxyReqWs', fixOrigin)
        },
      },
    },
  },
})
