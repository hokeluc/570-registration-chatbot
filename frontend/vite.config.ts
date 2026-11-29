import { defineConfig, loadEnv, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'

// Flask runs on 5001 because macOS AirPlay Receiver holds 5000.
const FLASK_PORT = process.env.FLASK_PORT ?? '5001'
// Python used to run Flask: FLASK_PYTHON if set, else the repo's venv/ (see README), else python3.
const VENV_PYTHON = [
  resolve(__dirname, '../venv/bin/python'),
  resolve(__dirname, '../venv/Scripts/python.exe'), // Windows
].find((p) => existsSync(p))
const PYTHON = process.env.FLASK_PYTHON ?? VENV_PYTHON ?? 'python3'
const BACKEND_ENV = resolve(__dirname, '../backend/.env')

// Starts the Flask backend with `npm run dev` (skipped in mock mode) and stops it when Vite exits.
function flaskBackend(useMock: boolean): Plugin {
  return {
    name: 'flask-backend',
    apply: 'serve',
    configureServer(server) {
      if (useMock) return
      if (!existsSync(BACKEND_ENV))
        console.warn('[flask] backend/.env not found. Copy backend/.env.example to backend/.env and add the OpenAI key, or chat replies will fail.')
      const backendDir = resolve(__dirname, '../backend')
      const flask = spawn(PYTHON, ['app.py'], {
        cwd: backendDir,
        env: { ...process.env, PORT: FLASK_PORT },
        stdio: 'inherit',
      })
      flask.on('error', (err) => console.error(`[flask] failed to start with "${PYTHON}":`, err.message))

      const stop = () => {
        if (!flask.killed) flask.kill()
      }
      server.httpServer?.on('close', stop)
      process.on('exit', stop)
      process.on('SIGINT', () => {
        stop()
        process.exit()
      })
      process.on('SIGTERM', () => {
        stop()
        process.exit()
      })
    },
  }
}

// In dev, /api/* is forwarded to the Flask backend so we avoid CORS.
export default defineConfig(({ mode }) => {
  // Same rule as src/api/client.ts: the real backend is used unless VITE_USE_MOCK=true.
  const useMock = loadEnv(mode, __dirname, '').VITE_USE_MOCK === 'true'
  return {
  plugins: [react(), flaskBackend(useMock)],
  server: {
    proxy: {
      '/api': `http://localhost:${FLASK_PORT}`,
    },
  },
}
})
