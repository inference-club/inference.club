// Client for /v1/audio/effects (pedalboard on the API's CPU).
// GET → the effect catalog, presets and sample clips (cached for the session).
// POST preview → rendered audio bytes, nothing stored.
// POST save → an EFFECT request in the library (original + result).

import type { EffectsCatalog, Stage } from '@/utils/audioEffects'

export interface EffectSource {
  /** A request's public id (its output audio) — sent instead of bytes. */
  requestId?: string
  /** Or the bytes themselves (an upload, a recording, a picked clip). */
  blob?: Blob
  name?: string
}

export interface RenderOptions {
  preset?: string | null
  chain: Stage[]
  matchLoudness: boolean
  title?: string
}

export interface SavedEffect {
  id: string
  public_id: string | null
  data: { url: string; kind: string; duration_seconds: number | null }[]
}

let catalogPromise: Promise<EffectsCatalog> | null = null

export function useAudioEffects() {
  const config = useRuntimeConfig()
  const base = `${config.public.apiBase}/v1/audio/effects`

  const csrf = () =>
    document.cookie.split('; ').find((c) => c.startsWith('csrftoken='))?.split('=')[1]

  const loadCatalog = (fresh = false): Promise<EffectsCatalog> => {
    if (!catalogPromise || fresh) {
      catalogPromise = fetch(base, { credentials: 'include' }).then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`)
        return r.json()
      })
      catalogPromise.catch(() => { catalogPromise = null })
    }
    return catalogPromise
  }

  const form = (src: EffectSource, opts: RenderOptions, extra: Record<string, string>) => {
    const f = new FormData()
    if (src.requestId) f.append('source', src.requestId)
    else if (src.blob) f.append('file', src.blob, src.name || 'audio')
    if (opts.preset) f.append('preset', opts.preset)
    f.append('chain', JSON.stringify(opts.chain))
    f.append('match_loudness', opts.matchLoudness ? 'true' : 'false')
    if (opts.title) f.append('title', opts.title)
    for (const [k, v] of Object.entries(extra)) f.append(k, v)
    return f
  }

  const post = async (body: FormData, signal?: AbortSignal) => {
    const token = csrf()
    const res = await fetch(base, {
      method: 'POST',
      credentials: 'include',
      headers: token ? { 'X-CSRFToken': token } : {},
      body,
      signal,
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try { msg = (await res.json())?.error?.message || msg } catch { /* not json */ }
      throw new Error(msg)
    }
    return res
  }

  const preview = async (src: EffectSource, opts: RenderOptions, signal?: AbortSignal) => {
    const res = await post(form(src, opts, { preview: 'true' }), signal)
    return {
      blob: await res.blob(),
      renderMs: Number(res.headers.get('X-Render-Ms') || 0),
    }
  }

  const save = async (src: EffectSource, opts: RenderOptions): Promise<SavedEffect> => {
    const res = await post(form(src, opts, { delivery: 'url' }))
    return res.json()
  }

  return { loadCatalog, preview, save }
}
