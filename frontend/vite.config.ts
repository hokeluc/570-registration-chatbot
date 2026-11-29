import { defineConfig, loadEnv, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import { spawn, type ChildProcess } from 'node:child_process'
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
const BACKEND_DIR = resolve(__dirname, '../backend')
const BACKEND_ENV = resolve(BACKEND_DIR, '.env')

// Vite re-loads this file (and restarts its server) whenever the config changes, for example
// after a `git pull`. Flask is kept on globalThis so it survives those restarts instead of
// being stopped and never started again.
const shared = globalThis as typeof globalThis & {
  __minesFlask?: ChildProcess
  __minesFlaskHooks?: boolean
  __minesFlaskStopping?: boolean
}

function isRunning(p?: ChildProcess): p is ChildProcess {
  return !!p && p.exitCode === null && p.signalCode === null
}

function stopFlask() {
  const flask = shared.__minesFlask
  if (!isRunning(flask)) return
  shared.__minesFlaskStopping = true
  try {
    // Flask's debug reloader runs a child process; stop the whole group so nothing keeps port 5001.
    if (process.platform !== 'win32' && flask.pid) process.kill(-flask.pid, 'SIGTERM')
    else flask.kill()
  } catch {
    flask.kill()
  }
}

function startFlask() {
  if (!existsSync(BACKEND_ENV))
    console.warn('[flask] backend/.env not found. Copy backend/.env.example to backend/.env and add the OpenAI key, or chat replies will fail.')

  const flask = spawn(PYTHON, ['app.py'], {
    cwd: BACKEND_DIR,
    env: { ...process.env, PORT: FLASK_PORT },
    stdio: 'inherit',
    detached: process.platform !== 'win32', // own process group, so stopFlask() reaches the reloader child
  })
  shared.__minesFlask = flask
  shared.__minesFlaskStopping = false

  flask.on('error', (err) => console.error(`[flask] failed to start with "${PYTHON}":`, err.message))
  flask.on('exit', (code, signal) => {
    if (shared.__minesFlask === flask) shared.__minesFlask = undefined
    if (!shared.__minesFlaskStopping)
      console.error(
        `[flask] backend stopped (${signal ?? `exit code ${code}`}). Chat replies will fail until you restart npm run dev. Check the errors above.`,
      )
  })

  if (!shared.__minesFlaskHooks) {
    shared.__minesFlaskHooks = true
    process.on('exit', stopFlask)
    for (const sig of ['SIGINT', 'SIGTERM'] as const)
      process.on(sig, () => {
        stopFlask()
        process.exit()
      })
  }
}

// Starts the Flask backend with `npm run dev` (skipped in demo mode) and stops it when Vite exits.
function flaskBackend(useMock: boolean): Plugin {
  return {
    name: 'flask-backend',
    apply: 'serve',
    configureServer() {
      if (useMock || isRunning(shared.__minesFlask)) return
      startFlask()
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
