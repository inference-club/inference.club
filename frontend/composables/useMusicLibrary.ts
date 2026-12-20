// Data access for the music library (/dashboard/music/*): finished songs with
// tag filters, per-facet tag counts, tag edits, and albums / playlists (typed
// collections). All client-side fetches with the session cookie.

import type { Collection, CollectionKind, InferenceRequest } from '@/types'
import type { FacetCounts } from '@/utils/musicTags'

export type TrackSort = 'newest' | 'oldest' | 'title' | 'popular'
/** `mine` = the caller's songs, `all` = every song the caller may list. */
export type MusicScope = 'mine' | 'all'

export interface TrackQuery {
  tags?: string[]
  search?: string
  sort?: TrackSort
  scope?: MusicScope
}

interface Page<T> {
  count: number
  results: T[]
}

/** The most tracks one "play all" queues (10 pages of 100). */
export const PLAY_ALL_LIMIT = 1000

export function useMusicLibrary() {
  const config = useRuntimeConfig()
  const base = `${config.public.apiBase}/api/inference`

  const csrf = (): string | null => {
    if (typeof document === 'undefined') return null
    const m = document.cookie.split('; ').find((c) => c.startsWith('csrftoken='))
    return m ? decodeURIComponent(m.split('=')[1]) : null
  }

  const api = async <T>(path: string, init: RequestInit = {}): Promise<T> => {
    const method = (init.method || 'GET').toUpperCase()
    const headers: Record<string, string> = { Accept: 'application/json' }
    if (init.body) headers['Content-Type'] = 'application/json'
    if (method !== 'GET') {
      const token = csrf()
      if (token) headers['X-CSRFToken'] = token
    }
    const res = await fetch(`${base}${path}`, { credentials: 'include', ...init, method, headers })
    if (!res.ok) {
      let detail = ''
      try {
        const body = await res.json()
        detail = typeof body?.detail === 'string'
          ? body.detail
          : Array.isArray(body?.tags) ? body.tags.join(' ') : ''
      } catch {
        /* not JSON */
      }
      throw new Error(detail || `Request failed (${res.status})`)
    }
    return (res.status === 204 ? undefined : await res.json()) as T
  }

  const trackParams = (q: TrackQuery) => {
    const qs = new URLSearchParams({ type: 'MUSIC', status: 'PROCESSED' })
    for (const t of q.tags ?? []) qs.append('tag', t)
    if (q.search?.trim()) qs.set('search', q.search.trim())
    if (q.sort && q.sort !== 'newest') qs.set('sort', q.sort)
    return qs
  }

  /** One page of finished songs. */
  const listTracks = (q: TrackQuery = {}, limit = 50, offset = 0) => {
    const qs = trackParams(q)
    qs.set('limit', String(limit))
    qs.set('offset', String(offset))
    const path = q.scope === 'all' ? '/requests/all/' : '/requests/'
    return api<Page<InferenceRequest>>(`${path}?${qs}`)
  }

  /** Every matching song (up to `max`), for play-all over a whole tag or
   * filter rather than the page on screen. */
  const listAllTracks = async (q: TrackQuery = {}, max = PLAY_ALL_LIMIT) => {
    const out: InferenceRequest[] = []
    let offset = 0
    while (out.length < max) {
      const page = await listTracks(q, 100, offset)
      out.push(...page.results)
      offset += page.results.length
      if (!page.results.length || offset >= page.count) break
    }
    return out.slice(0, max)
  }

  /** Tag counts per facet over the (optionally filtered) set. */
  const facets = (q: Pick<TrackQuery, 'tags' | 'search' | 'scope'> = {}) => {
    const qs = new URLSearchParams()
    if (q.scope) qs.set('scope', q.scope)
    for (const t of q.tags ?? []) qs.append('tag', t)
    if (q.search?.trim()) qs.set('search', q.search.trim())
    return api<FacetCounts>(`/music/tags/?${qs}`)
  }

  const getTrack = (id: string | number) => api<InferenceRequest>(`/requests/${id}/`)

  /** Replace a song's tags (owner only). Returns the stored, normalized list. */
  const setTags = (id: string | number, tags: string[]) =>
    api<{ tags: string[] }>(`/requests/${id}/`, {
      method: 'PATCH',
      body: JSON.stringify({ tags }),
    }).then((r) => r.tags)

  const listAlbums = (kind?: CollectionKind | CollectionKind[]) => {
    const k = Array.isArray(kind) ? kind.join(',') : kind
    return api<Collection[]>(`/collections/${k ? `?kind=${k}` : ''}`)
  }

  const getAlbum = (slug: string) => api<Collection>(`/collections/${slug}/`)

  const updateAlbum = (
    slug: string,
    patch: Partial<{ name: string; description: string; kind: CollectionKind }>,
  ) => api<Collection>(`/collections/${slug}/`, { method: 'PATCH', body: JSON.stringify(patch) })

  const createPlaylist = (name: string, kind: CollectionKind = 'playlist') =>
    api<Collection>('/collections/', { method: 'POST', body: JSON.stringify({ name, kind }) })

  return {
    listTracks, listAllTracks, facets, getTrack, setTags,
    listAlbums, getAlbum, updateAlbum, createPlaylist,
  }
}
