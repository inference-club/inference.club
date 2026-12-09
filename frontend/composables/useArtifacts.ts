/**
 * Artifacts (docs/prd/24-artifacts.md): articles mixing Markdown, generated
 * media and live HTML. CRUD against /api/inference/artifacts/, plus the
 * generation helpers the editor uses (all through the existing /v1 endpoints).
 */
import type { Visibility } from '@/types'
import type { ArtifactBlock } from '@/utils/artifactPrompts'

export interface ArtifactCard {
  public_id: string
  title: string
  summary: string
  visibility: Visibility
  model: string
  block_count: number
  cover_url: string | null
  kinds: string[]
  created_on: string
  modified_on: string
}

export interface MediaWarning {
  asset_id: string
  visibility: Visibility
  request_id: string | null
}

export interface Artifact {
  public_id: string
  title: string
  summary: string
  blocks: ArtifactBlock[]
  visibility: Visibility
  model: string
  owner: string
  can_edit: boolean
  media_warnings: MediaWarning[]
  created_on: string
  modified_on: string
}

export type ArtifactInput = Partial<Pick<Artifact, 'title' | 'summary' | 'blocks' | 'visibility' | 'model'>>

function csrf(): string {
  if (!import.meta.client) return ''
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)
  return m ? decodeURIComponent(m[1]) : ''
}

/** A readable message from a $fetch / fetch failure. */
export const errorText = (e: unknown, fallback: string): string => {
  const err = e as { data?: Record<string, unknown>; message?: string }
  const d = err?.data
  if (d && typeof d === 'object') {
    const inner = (d.error as { message?: string } | undefined)?.message || (d.detail as string | undefined)
    if (inner) return String(inner)
    const first = Object.values(d)[0]
    if (Array.isArray(first) && first.length) return String(first[0])
  }
  return err?.message || fallback
}

export function useArtifacts() {
  const base = useRuntimeConfig().public.apiBase as string
  const headers = () => ({
    'Content-Type': 'application/json',
    ...(csrf() ? { 'X-CSRFToken': csrf() } : {}),
  })

  const list = () =>
    $fetch<{ results: ArtifactCard[] }>(`${base}/api/inference/artifacts/?limit=100`, {
      credentials: 'include',
    }).then((r) => r.results)

  const get = (id: string, opts: { headers?: Record<string, string> } = {}) =>
    $fetch<Artifact>(`${base}/api/inference/artifacts/${encodeURIComponent(id)}/`, {
      credentials: 'include',
      headers: opts.headers,
    })

  const create = (body: ArtifactInput) =>
    $fetch<Artifact>(`${base}/api/inference/artifacts/`, {
      method: 'POST', credentials: 'include', headers: headers(), body,
    })

  const update = (id: string, body: ArtifactInput) =>
    $fetch<Artifact>(`${base}/api/inference/artifacts/${encodeURIComponent(id)}/`, {
      method: 'PATCH', credentials: 'include', headers: headers(), body,
    })

  const remove = (id: string) =>
    $fetch(`${base}/api/inference/artifacts/${encodeURIComponent(id)}/`, {
      method: 'DELETE', credentials: 'include', headers: headers(),
    })

  /** Queue a video job (async) and return its id. */
  const queueVideo = async (model: string, prompt: string): Promise<string> => {
    const res = await $fetch<{ id: string }>(`${base}/v1/videos/generations`, {
      method: 'POST',
      credentials: 'include',
      headers: headers(),
      body: { model, prompt, async: true, width: 1280, height: 704, duration: 5 },
    })
    return String(res.id)
  }

  /** Poll a job once: its status and, when done, the video URL. */
  const videoJob = async (id: string) => {
    const job = await $fetch<{ status: string; video_url?: string | null; error?: { message?: string } | null }>(
      `${base}/v1/jobs/${encodeURIComponent(id)}`,
      { credentials: 'include' },
    )
    return job
  }

  return { list, get, create, update, remove, queueVideo, videoJob }
}
