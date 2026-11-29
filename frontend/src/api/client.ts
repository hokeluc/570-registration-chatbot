import { FALLBACK_OPTIONS } from './fallbackOptions'
import { mockChat } from './mock'
import type { ChatRequest, ChatResponse, OptionsResponse } from './types'

// The real Flask backend is used by default. Set VITE_USE_MOCK=true in frontend/.env.local
// to use the fake answers in mock.ts instead (no Flask or API key needed).
export const USE_MOCK = import.meta.env.VITE_USE_MOCK === 'true'
const API_BASE = import.meta.env.VITE_API_BASE ?? '/api'

export async function sendChat(req: ChatRequest): Promise<ChatResponse> {
  if (USE_MOCK) return mockChat(req)
  const res = await fetch(`${API_BASE}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  })
  if (!res.ok) {
    // Flask sends {"error": "..."}; the Vite proxy sends an empty 500 when Flask isn't running.
    const body = (await res.json().catch(() => null)) as { error?: string } | null
    if (body?.error) throw new Error(body.error)
    throw new Error(
      res.status >= 500
        ? 'The backend isn’t responding. Check the terminal running npm run dev for errors, then restart it.'
        : `Server error ${res.status}`,
    )
  }
  // Tolerate a backend that omits optional arrays.
  const data = (await res.json()) as Partial<ChatResponse>
  return {
    reply: data.reply ?? '',
    citations: data.citations ?? [],
    profile_updates: data.profile_updates ?? [],
    warnings: data.warnings ?? [],
  }
}

export async function fetchOptions(): Promise<OptionsResponse> {
  if (USE_MOCK) return FALLBACK_OPTIONS
  try {
    const res = await fetch(`${API_BASE}/options`)
    if (!res.ok) throw new Error()
    return (await res.json()) as OptionsResponse
  } catch {
    return FALLBACK_OPTIONS
  }
}
