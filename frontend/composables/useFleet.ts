// Client for /api/inference/fleet/ (backend apps/inference/fleet.py): every
// machine, its programs, their memory, and the last things they made.
import { brandFor, logoSrc } from '@/lib/fleet/brands'
import { guessLook, type Appearance } from '@/lib/fleet/hardware'

export type FleetState = 'running' | 'starting' | 'parked' | 'offline' | 'external'

export interface Creation {
  id: string
  request_id: number
  type: string
  title: string
  text: string
  visibility: string
  created_on: string
  image_url: string | null
  video_url: string | null
  audio_url: string | null
  model_url: string | null
  cover_url: string | null
}

export interface FleetService {
  id: number | null
  name: string
  deployment: string | null
  type: string
  engine: string
  logo_url: string | null
  state: FleetState
  memory_gb: number | null
  memory_source: 'live' | 'estimate' | null
  ram_gb: number | null
  models: Array<{ id: string; name: string }>
  latest: Creation[]
  fits: boolean | null
}

export interface FleetMachine {
  id: string
  provider_id: number
  online: boolean
  arch: string
  gpu: { model: string; unified: boolean; utilization_pct: number | null } | null
  memory: { kind: 'gpu' | 'ram'; total_gb: number | null; used_gb: number | null; free_gb: number | null; measured: boolean }
  appearance: Appearance
  services: FleetService[]
  other: Array<{ name: string; memory_gb: number }>
  can_control: boolean
}

export const TYPE_COLOR: Record<string, string> = {
  llm: '#3b9dff', image: '#f5a524', video: '#f4516c', music: '#d857e0', tts: '#8b6cff', stt: '#17b8a6',
  mesh: '#2fbf71', 'audio-enhance': '#1fb6d9', scrape: '#ff7a3d', render: '#f4516c',
}
export const OTHER_COLOR = '#8a93a6'

const PLAYGROUND: Record<string, string> = {
  llm: '/dashboard/playground', image: '/dashboard/playground/images', video: '/dashboard/playground/videos',
  music: '/dashboard/playground/music', tts: '/dashboard/playground/speech', stt: '/dashboard/playground/transcribe',
  mesh: '/dashboard/playground/model3d', 'audio-enhance': '/dashboard/playground/enhance', scrape: '/dashboard/playground/scrape',
}

export function describeService(s: FleetService) {
  const model = s.models[0]
  const brand = brandFor(model?.id, model?.name, s.name)
  const page = PLAYGROUND[s.type]
  return {
    title: brand?.title || model?.name || s.name,
    maker: brand?.maker ?? '',
    logo: s.logo_url || (brand ? logoSrc(brand.logo) : null),
    mono: !s.logo_url && !!brand?.mono,
    color: TYPE_COLOR[s.type] ?? OTHER_COLOR,
    // Dia speaks in cloned voices; its own page is where that works.
    to: /^dia/i.test(model?.id ?? '')
      ? '/dashboard/playground/voice-cloning'
      : page ? { path: page, query: model ? { model: model.id } : {} } : null,
  }
}

export const lookFor = (m: FleetMachine): Appearance => ({ ...guessLook(m), ...m.appearance })
export const machineName = (m: FleetMachine) => m.appearance.label || m.id
export const gb = (n: number | null | undefined) =>
  n == null ? '?' : n >= 10 ? String(Math.round(n)) : String(Math.round(n * 10) / 10)

/** Newest first, with things you can see or hear ahead of plain text. */
export function creationsOf(m: FleetMachine): Array<Creation & { service: FleetService }> {
  const rank = (c: Creation) => (c.image_url || c.video_url || c.audio_url || c.model_url ? 1 : 0)
  return m.services
    .flatMap(s => s.latest.map(c => ({ ...c, service: s })))
    .sort((a, b) => rank(b) - rank(a) || b.created_on.localeCompare(a.created_on))
    .slice(0, 10)
}

export function useFleet() {
  const base = `${useRuntimeConfig().public.apiBase}/api/inference/fleet`
  const machines = useState<FleetMachine[]>('fleet-machines', () => [])
  const live = useState<boolean>('fleet-live', () => false)
  const loaded = useState<boolean>('fleet-loaded', () => false)
  const error = ref(false)

  const csrf = () => document.cookie.split('; ').find(c => c.startsWith('csrftoken='))?.split('=')[1]
  const send = async (path: string, method: string, body?: unknown) => {
    const token = csrf()
    const form = body instanceof FormData
    const res = await fetch(`${base}/${path}`, {
      method,
      credentials: 'include',
      headers: { ...(form || body === undefined ? {} : { 'Content-Type': 'application/json' }), ...(token ? { 'X-CSRFToken': token } : {}) },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    })
    const data = res.status === 204 ? null : await res.json().catch(() => null)
    if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`)
    return data
  }

  const load = async () => {
    try {
      const data = await send('', 'GET')
      machines.value = data.machines
      live.value = data.live
      error.value = false
    } catch {
      error.value = true
    } finally {
      loaded.value = true
    }
  }

  // Poll only while someone is looking.
  let timer: ReturnType<typeof setInterval> | undefined
  const tick = () => { if (!document.hidden) void load() }
  const start = () => {
    void load()
    timer = setInterval(tick, 20_000)
    document.addEventListener('visibilitychange', tick)
  }
  onBeforeUnmount(() => {
    clearInterval(timer)
    document.removeEventListener('visibilitychange', tick)
  })

  const machinePath = (m: FleetMachine) => `machines/${m.provider_id}/${encodeURIComponent(m.id)}/`
  return {
    machines, live, loaded, error, load, start,
    saveLook: (m: FleetMachine, appearance: Appearance) => send(machinePath(m), 'PATCH', { appearance }),
    uploadPicture: (m: FleetMachine, file: File) => {
      const fd = new FormData()
      fd.append('picture', file)
      return send(machinePath(m), 'POST', fd)
    },
    exportSetup: () => send('setup/', 'GET'),
    importSetup: (setup: unknown): Promise<{ applied: string[]; skipped: string[] }> => send('setup/', 'PUT', setup),
  }
}
