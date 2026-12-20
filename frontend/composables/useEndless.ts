/**
 * Endless (PRD 26): a video that keeps going on its own. The server runs the
 * loop (look → dice → ideas → pick → write → frame → film → last frame) as
 * durable async jobs; this client starts runs, reads their trace, steers them
 * and keeps a page fresh while a run is working.
 */
import { computed, getCurrentScope, onScopeDispose, ref, watch, type Ref } from 'vue'
import type {
  EndlessCreate,
  EndlessDefaults,
  EndlessRun,
  EndlessRunDetail,
  EndlessSettings,
  EndlessSettingsInput,
  EndlessStatus,
} from '@/types/endless'
import type { Visibility } from '@/types'

/** The spec's defaults, used when GET /v1/endless/defaults is unreachable. */
export const ENDLESS_FALLBACK_SETTINGS: EndlessSettings = {
  models: { language: '', vision: '', image: '', video: 'ltx-2.5' },
  clip: {
    seconds: 5,
    width: 1024,
    height: 576,
    fps: 24,
    quality: 'fast',
    steps: null,
    guidance: null,
    image_strength: null,
    negative_prompt: '',
  },
  image: { steps: null, guidance: null },
  ideas: { count: 20, temperature: 1.15, top_p: 0.95 },
  writing: { temperature: 0.6 },
  dice: { continue: 55, camera: 22, cut: 13, callback: 10, subtle: 35, clear: 45, bold: 20, cards: 3 },
  refresh: { policy: 'auto', threshold: 70, every: 4, recut_below: 45 },
  style: '',
}

/** Runs that are, or may soon be, doing work. */
export const ENDLESS_ACTIVE: EndlessStatus[] = ['queued', 'running']

/** True while the server may still change the run without being asked. A
 * paused run finishes the step in flight, so it counts until that lands. */
export function endlessIsActive(run: Pick<EndlessRun, 'status' | 'current'> | null | undefined): boolean {
  if (!run) return false
  if (ENDLESS_ACTIVE.includes(run.status)) return true
  return run.status === 'paused' && !!run.current?.step
}

/** A plain deep copy (safe on reactive proxies, unlike structuredClone). */
export function cloneSettings(s: EndlessSettings): EndlessSettings {
  return JSON.parse(JSON.stringify(s)) as EndlessSettings
}

/** True while the page should keep asking: the run works, or a film is being cut. */
export function endlessNeedsPolling(run: Pick<EndlessRun, 'status' | 'current' | 'assembling'> | null | undefined): boolean {
  return endlessIsActive(run) || !!run?.assembling
}

/** Only the settings that differ from the defaults, so the server's own
 * defaults stay in charge of everything the member did not touch. */
export function endlessSettingsDiff(base: EndlessSettings, edited: EndlessSettings): EndlessSettingsInput {
  const out: Record<string, unknown> = {}
  for (const key of Object.keys(edited) as Array<keyof EndlessSettings>) {
    const a = base[key] as unknown
    const b = edited[key] as unknown
    if (a && b && typeof a === 'object' && typeof b === 'object') {
      const inner: Record<string, unknown> = {}
      for (const k of Object.keys(b as object)) {
        const va = (a as Record<string, unknown>)[k]
        const vb = (b as Record<string, unknown>)[k]
        if (vb !== va && !(vb === '' && va == null)) inner[k] = vb === '' && typeof va !== 'string' ? null : vb
      }
      if (Object.keys(inner).length) out[key] = inner
    } else if (b !== a) {
      out[key] = b
    }
  }
  return out as EndlessSettingsInput
}

function csrf(): string {
  if (!import.meta.client) return ''
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)
  return m ? decodeURIComponent(m[1]) : ''
}

/** The list endpoint is paginated; accept a bare array or a `results`/`data` envelope. */
function rows<T>(body: unknown): T[] {
  if (Array.isArray(body)) return body as T[]
  const b = body as { results?: T[]; data?: T[] } | null
  return b?.results ?? b?.data ?? []
}

export function useEndless() {
  const base = useRuntimeConfig().public.apiBase as string
  const path = (id?: string, action?: string) =>
    `/v1/endless${id ? `/${encodeURIComponent(id)}` : ''}${action ? `/${action}` : ''}`
  const get = <T>(p: string) =>
    $fetch<T>(`${base}${p}`, { credentials: 'include', headers: { Accept: 'application/json' } })
  const send = <T>(method: 'POST' | 'PATCH' | 'DELETE', p: string, body?: unknown) =>
    $fetch<T>(`${base}${p}`, {
      method,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(csrf() ? { 'X-CSRFToken': csrf() } : {}) },
      body: body ?? {},
    })

  return {
    list: async (limit = 60) => rows<EndlessRun>(await get<unknown>(`${path()}?limit=${limit}`)),
    get: (id: string) => get<EndlessRunDetail>(path(id)),
    defaults: () => get<EndlessDefaults>(path('defaults')),
    create: (body: EndlessCreate) => send<EndlessRunDetail>('POST', path(), body),
    patch: (id: string, body: { title?: string; visibility?: Visibility }) =>
      send<EndlessRunDetail>('PATCH', path(id), body),
    remove: (id: string) => send<unknown>('DELETE', path(id)),
    extend: (id: string, scenes: number) => send<EndlessRunDetail>('POST', path(id, 'extend'), { scenes }),
    steer: (id: string, text: string) => send<EndlessRunDetail>('POST', path(id, 'steer'), { text }),
    pause: (id: string) => send<EndlessRunDetail>('POST', path(id, 'pause')),
    resume: (id: string) => send<EndlessRunDetail>('POST', path(id, 'resume')),
    stop: (id: string) => send<EndlessRunDetail>('POST', path(id, 'stop')),
    assemble: (id: string, music?: string | null) =>
      send<unknown>('POST', path(id, 'assemble'), music ? { music } : {}),
  }
}

/** Default settings (cached for the tab), with the spec's values as a fallback. */
export function useEndlessDefaults() {
  const api = useEndless()
  const data = useState<EndlessDefaults | null>('endless-defaults', () => null)
  const loading = useState('endless-defaults-loading', () => false)
  const load = async () => {
    if (data.value || loading.value) return
    loading.value = true
    try {
      const d = await api.defaults()
      data.value = { ...d, settings: mergeSettings(ENDLESS_FALLBACK_SETTINGS, d?.settings) }
    } catch {
      data.value = { settings: cloneSettings(ENDLESS_FALLBACK_SETTINGS) }
    } finally {
      loading.value = false
    }
  }
  const settings = computed(() => data.value?.settings ?? ENDLESS_FALLBACK_SETTINGS)
  return { data, loading, load, settings }
}

/** Fill any group or key the server left out with the fallback. */
export function mergeSettings(fallback: EndlessSettings, given?: Partial<EndlessSettings> | null): EndlessSettings {
  const out = cloneSettings(fallback) as unknown as Record<string, unknown>
  for (const [k, v] of Object.entries(given ?? {})) {
    if (v && typeof v === 'object' && !Array.isArray(v) && out[k] && typeof out[k] === 'object') {
      out[k] = { ...(out[k] as object), ...(v as object) }
    } else if (v !== undefined) {
      out[k] = v
    }
  }
  return out as unknown as EndlessSettings
}

const POLL_MS = 3000

/** Poll `fn` every few seconds while `active()` says so; stops with the scope. */
function usePoll(fn: () => Promise<unknown>, active: () => boolean) {
  let timer: ReturnType<typeof setTimeout> | null = null
  let disposed = false
  const clear = () => {
    if (timer) clearTimeout(timer)
    timer = null
  }
  const schedule = () => {
    clear()
    if (disposed || !import.meta.client || !active()) return
    timer = setTimeout(async () => {
      timer = null
      if (disposed) return
      // A hidden tab waits; it catches up on the next tick once visible.
      if (document.visibilityState !== 'hidden') await fn().catch(() => {})
      schedule()
    }, POLL_MS)
  }
  if (getCurrentScope()) {
    onScopeDispose(() => {
      disposed = true
      clear()
    })
  }
  return { schedule, clear }
}

/** The member's runs, refreshed while any of them is working. */
export function useEndlessList() {
  const api = useEndless()
  const runs = ref<EndlessRun[]>([])
  const loading = ref(true)
  const error = ref('')
  const anyActive = computed(() => runs.value.some(endlessNeedsPolling))

  const load = async () => {
    try {
      runs.value = await api.list()
      error.value = ''
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
    } finally {
      loading.value = false
    }
  }
  const poll = usePoll(load, () => anyActive.value)
  watch(anyActive, () => poll.schedule())
  const refresh = async () => {
    await load()
    poll.schedule()
  }
  return { runs, loading, error, anyActive, load: refresh }
}

/** One run with its whole trace, refreshed while it works (or while a film is
 * being assembled). */
export function useEndlessRun(id: Ref<string>) {
  const api = useEndless()
  const run = ref<EndlessRunDetail | null>(null)
  const missing = ref(false)
  /** Set after asking for a film; cleared when a new film_url shows up. */
  const assembling = ref<{ since: number; previous: string | null } | null>(null)

  const active = computed(() => endlessIsActive(run.value))

  const load = async () => {
    try {
      const want = id.value
      const next = await api.get(want)
      if (want !== id.value) return // the page moved on to another run
      run.value = next
      missing.value = false
      const a = assembling.value
      // A new film is in, or ten minutes have passed: stop waiting for one.
      const finished = !next.assembling && (next.film_url !== a?.previous || !!next.assemble_error)
      if (a && (finished || Date.now() - a.since > 10 * 60_000)) {
        assembling.value = null
      }
    } catch (e) {
      const status = (e as { status?: number; statusCode?: number })?.status ?? (e as { statusCode?: number })?.statusCode
      if (!run.value || status === 404) missing.value = true
    }
  }

  const poll = usePoll(load, () => active.value || !!assembling.value || !!run.value?.assembling)
  watch([active, assembling, () => !!run.value?.assembling], () => poll.schedule())

  const refresh = async () => {
    await load()
    poll.schedule()
  }

  /** Apply a server response from an action, then keep following. */
  const apply = async (p: Promise<unknown>) => {
    const res = (await p) as Partial<EndlessRunDetail> | null | undefined
    if (res && typeof res === 'object' && 'scenes' in res && res.id) run.value = res as EndlessRunDetail
    await refresh()
  }

  const actions = {
    pause: () => apply(api.pause(id.value)),
    resume: () => apply(api.resume(id.value)),
    stop: () => apply(api.stop(id.value)),
    extend: (scenes: number) => apply(api.extend(id.value, scenes)),
    steer: (text: string) => apply(api.steer(id.value, text)),
    patch: (body: { title?: string; visibility?: Visibility }) => apply(api.patch(id.value, body)),
    assemble: async (music?: string | null) => {
      assembling.value = { since: Date.now(), previous: run.value?.film_url ?? null }
      try {
        await api.assemble(id.value, music)
      } catch (e) {
        assembling.value = null
        throw e
      }
      await refresh()
    },
    remove: () => api.remove(id.value),
  }

  watch(id, () => {
    run.value = null
    missing.value = false
    assembling.value = null
    void refresh()
  })

  return { run, missing, active, assembling, load: refresh, ...actions }
}

/** m:ss, or h:mm:ss past an hour. */
export function endlessClock(seconds?: number | null): string {
  const s = Math.max(0, Math.floor(seconds ?? 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`
}

/** Colours per scene kind, readable in both themes. */
export const ENDLESS_KIND_CLASS: Record<string, string> = {
  continue: 'bg-sky-500/15 text-sky-700 dark:text-sky-300 border-sky-500/30',
  camera: 'bg-violet-500/15 text-violet-700 dark:text-violet-300 border-violet-500/30',
  cut: 'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30',
  callback: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30',
}

/** Solid colour per scene kind, for bars and dots. */
export const ENDLESS_KIND_SOLID: Record<string, string> = {
  continue: 'bg-sky-500',
  camera: 'bg-violet-500',
  cut: 'bg-amber-500',
  callback: 'bg-emerald-500',
}

export const ENDLESS_STATUS_CLASS: Record<string, string> = {
  queued: 'bg-muted text-muted-foreground',
  running: 'bg-primary/15 text-primary',
  paused: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
  stopped: 'bg-muted text-muted-foreground',
  done: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  error: 'bg-destructive/15 text-destructive',
}

/** A card as text, whatever shape the deck uses. */
export function endlessCardText(card: unknown): string {
  if (typeof card === 'string') return card
  const c = card as { title?: string; text?: string } | null
  return c?.text || c?.title || ''
}
