/**
 * "Narrate this": a link or text in, a finished narration out.
 *
 * A narration is a Studio episode with extra fields the server fills in as it
 * works (`narration`, `source`, `audio_url`, `cover_image_url`). This client
 * starts one, follows it, and offers the handful of fixes a listener needs:
 * re-voice a piece, reword it, leave a note about it, pick another take,
 * rebuild the joined file. The Studio remains the place for fine control.
 */
import type { Episode, Segment } from '@/composables/useStudio'

export type NarrationStage = '' | 'reading' | 'planning' | 'voicing' | 'mixing' | 'done' | 'error' | 'stopped'

export interface NarrationState {
  stage: NarrationStage
  active: boolean
  error: string
  /** 0–1 across the whole run. */
  fraction: number
  counts: { total: number; ready: number; flagged: number; error: number; working: number; waiting: number }
  /** Which model does each job: voice, clean, check, judge, cover, read. */
  models: Record<string, string>
  voice: { sample?: string | null }
  events: Array<{ at: string; message: string }>
  started?: string
  finished?: string
  mix: { seconds?: number; at?: string; offsets?: Array<{ segment_id: number; start: number; end: number }> }
  /** False when takes changed since the joined file was built. */
  mix_current: boolean
  /** segment id → "intro" | "heading" | "body". */
  kinds: Record<string, string>
}

export interface NarrationSource {
  url?: string
  source_url?: string
  title?: string
  author?: string
  published?: string
  site?: string
  via?: string
  words?: number
}

export interface Narration extends Episode {
  source: NarrationSource
  narration: NarrationState
  audio_url: string | null
  audio_seconds: number | null
  cover_image_url: string | null
  segment_count?: number
}

function csrf(): string {
  if (!import.meta.client) return ''
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)
  return m ? decodeURIComponent(m[1]) : ''
}

export function useNarration() {
  const base = useRuntimeConfig().public.apiBase as string
  const get = <T>(path: string) =>
    $fetch<T>(`${base}${path}`, { credentials: 'include', headers: { Accept: 'application/json' } })
  const send = <T>(method: 'POST' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
    $fetch<T>(`${base}${path}`, {
      method,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(csrf() ? { 'X-CSRFToken': csrf() } : {}) },
      body: body ?? {},
    })

  /** Start narrating. `input` is a link or the text itself; the server tells them apart. */
  const start = (input: string, opts: { title?: string; voiceSampleId?: number | null } = {}) => {
    const value = input.trim()
    const isLink = /^(https?:\/\/)?[\w.-]+\.[a-z]{2,}(\/\S*)?$/i.test(value)
    return send<Narration>('POST', '/v1/narrations', {
      ...(isLink ? { url: value } : { text: value }),
      ...(opts.title ? { title: opts.title } : {}),
      ...(opts.voiceSampleId ? { voice_sample_id: opts.voiceSampleId } : {}),
    })
  }

  const list = async () =>
    ((await get<{ data: Narration[] }>('/v1/episodes')).data ?? []).filter((e) => e.narration?.stage)
  const fetchOne = (id: number | string) => get<Narration>(`/v1/episodes/${id}`)
  const remove = (id: number) => send<void>('DELETE', `/v1/episodes/${id}`)
  const cancel = (id: number) => send<Narration>('POST', `/v1/episodes/${id}/cancel`)
  /** Rebuild the single joined file from the takes currently chosen. */
  const mix = (id: number) => send<Narration>('POST', `/v1/episodes/${id}/mix`)
  /** Voice every piece that is not good yet. */
  const resume = (id: number) => send<Narration>('POST', `/v1/episodes/${id}/produce`)

  /** Voice one piece again (take, clean, trim, check, retake if poor). */
  const revoice = (segmentId: number) => send<Segment>('POST', `/v1/segments/${segmentId}/produce`)
  const reword = (segmentId: number, text: string) => send<Segment>('PATCH', `/v1/segments/${segmentId}`, { text })
  const chooseTake = (segmentId: number, variantId: number) =>
    send<Segment>('POST', `/v1/segments/${segmentId}/variants/${variantId}/select`)
  /** Say what is wrong in plain words; the piece is fixed and voiced again. */
  const feedback = (segmentId: number, note: string) =>
    send<{ understood: { summary: string; text_changed: boolean; lexicon: Record<string, string> }; segment: Segment }>(
      'POST', `/v1/segments/${segmentId}/feedback`, { note })

  // Voice notes: record, transcribe with the club's speech-to-text, send as a note.
  let sttModel: string | null | undefined
  const transcribe = async (blob: Blob, ext: string): Promise<string> => {
    if (sttModel === undefined) {
      const models = await get<{ data: Array<{ id: string; service_type?: string; provider?: string }> }>('/v1/models')
      sttModel = models.data.find((m) => m.service_type === 'stt' && !m.provider)?.id ?? null
    }
    if (!sttModel) return ''
    const form = new FormData()
    form.append('file', blob, `note.${ext}`)
    form.append('model', sttModel)
    const res = await fetch(`${base}/v1/audio/transcriptions`, {
      method: 'POST',
      credentials: 'include',
      headers: csrf() ? { 'X-CSRFToken': csrf() } : {},
      body: form,
    })
    return res.ok ? String((await res.json()).text ?? '').trim() : ''
  }

  return { start, list, fetchOne, remove, cancel, mix, resume, revoice, reword, chooseTake, feedback, transcribe }
}

/** m:ss, or h:mm:ss past an hour. */
export function clock(seconds?: number | null): string {
  const s = Math.max(0, Math.round(seconds ?? 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`
}

export type CutKind = 'lead' | 'pause' | 'tail' | 'stray'
export interface Cut { start: number; end: number; kind: CutKind }

/** What a take's trim removed, from its keep-ranges on the untrimmed
 * timeline: the lead-in, pauses between keep-ranges, and the tail. When the
 * pipeline also cut stray sound after the last word (`strayCut` seconds), the
 * last that many seconds of the tail are labelled as such. */
export function cutsOf(keep: [number, number][] | null | undefined, duration: number, strayCut = 0): Cut[] {
  const ranges = (keep ?? []).filter((r) => r[1] > r[0]).sort((a, b) => a[0] - b[0])
  if (!ranges.length || duration <= 0) return []
  const out: Cut[] = []
  if (ranges[0][0] > 0.01) out.push({ start: 0, end: ranges[0][0], kind: 'lead' })
  for (let i = 1; i < ranges.length; i++) {
    const a = ranges[i - 1][1]
    const b = ranges[i][0]
    if (b - a > 0.01) out.push({ start: a, end: b, kind: i === ranges.length - 1 && strayCut > 0 && b - a >= strayCut - 0.05 ? 'stray' : 'pause' })
  }
  const last = ranges[ranges.length - 1][1]
  if (duration - last > 0.01) {
    if (strayCut > 0.01 && !out.some((c) => c.kind === 'stray')) {
      const split = Math.max(last, duration - strayCut)
      if (split - last > 0.01) out.push({ start: last, end: split, kind: 'tail' })
      out.push({ start: split, end: duration, kind: 'stray' })
    } else {
      out.push({ start: last, end: duration, kind: 'tail' })
    }
  }
  return out
}

const _norm = (w: string) => w.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')
const ONES = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(' ')
const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety']
/** 0-9999 as spoken words, the way recognition writes numbers out. */
function numberWords(n: number): string[] {
  if (n < 20) return [ONES[n]]
  if (n < 100) return [TENS[Math.floor(n / 10)], ...(n % 10 ? [ONES[n % 10]] : [])]
  if (n < 1000) return [ONES[Math.floor(n / 100)], 'hundred', ...(n % 100 ? numberWords(n % 100) : [])]
  if (n >= 1100 && n < 10000 && n % 100 !== 0 && Math.floor(n / 100) % 10 !== 0)
    return [...numberWords(Math.floor(n / 100)), ...numberWords(n % 100)] // 2027 -> twenty twenty seven
  return [...numberWords(Math.floor(n / 1000)), 'thousand', ...(n % 1000 ? numberWords(n % 1000) : [])]
}
/** Script words as the ear would write them: digits spelled out, a hyphen
 * splitting two words. Each spoken token keeps the written word for display. */
function spokenTokens(word: string): Array<{ show: string; norm: string }> {
  const bare = word.replace(/[^\p{L}\p{N}-]+/gu, '')
  if (/^\d{1,4}$/.test(bare)) return numberWords(Number(bare)).map((w, i) => ({ show: i ? '' : word, norm: w }))
  if (bare.includes('-')) return bare.split('-').filter(Boolean).map((w, i) => ({ show: i ? '' : word, norm: _norm(w) }))
  return [{ show: word, norm: _norm(word) }]
}

/** Word-by-word comparison of what was meant with what was heard (longest
 * common subsequence over normalised words). Heard words are returned in
 * order; words the script had but the ear missed are slotted in as 'missed'. */
export function wordDiff(script: string, heard: string): Array<{ word: string; kind: 'same' | 'extra' | 'missed' }> {
  const toks = script.replace(/\[S\d\]/g, ' ').split(/\s+/).filter(Boolean).flatMap(spokenTokens)
  const a = toks.map((x) => x.show)
  const b = heard.split(/\s+/).filter(Boolean).flatMap((w) => w.split('-').filter(Boolean))
  const na = toks.map((x) => x.norm)
  const nb = b.map(_norm)
  const m = a.length
  const n = b.length
  if (!n) return []
  const L: number[][] = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0))
  for (let i = m - 1; i >= 0; i--)
    for (let j = n - 1; j >= 0; j--)
      L[i][j] = na[i] && na[i] === nb[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1])
  const out: Array<{ word: string; kind: 'same' | 'extra' | 'missed' }> = []
  let i = 0
  let j = 0
  while (i < m || j < n) {
    if (i < m && j < n && na[i] && na[i] === nb[j]) { out.push({ word: b[j], kind: 'same' }); i++; j++ }
    else if (j < n && (i >= m || L[i][j + 1] >= L[i + 1][j])) { out.push({ word: b[j], kind: _norm(b[j]) ? 'extra' : 'same' }); j++ }
    else { if (na[i] && a[i]) out.push({ word: a[i], kind: 'missed' }); i++ }
  }
  return out
}
