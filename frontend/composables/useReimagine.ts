/**
 * Lost in Description: the saved rounds (/api/inference/reimaginings/) and the
 * runner that takes a round through its three stages with the club's models:
 *
 *   describe  — a vision LLM looks at the image and writes it up from several
 *               angles, ending in one dense prompt (streamed, so you watch it look)
 *   paint     — an image model gets only that prompt, at the source's shape
 *   judge     — the vision LLM sees both and scores the likeness
 *
 * Each stage is saved as soon as it lands, so a reload picks up where it left off.
 */
import { computed, reactive, watch } from 'vue'
import type { ModelInfo } from '@/composables/usePlayground'
import { errorText } from '@/composables/useArtifacts'
import {
  DESCRIBE_SYSTEM,
  JUDGE_SYSTEM,
  assetIdFromUrl,
  fitSize,
  parseDescription,
  parseJudge,
  preferredDescriber,
  preferredPainter,
  toVisionDataUri,
} from '@/utils/reimagine'

export type RoundStatus = 'describing' | 'painting' | 'judging' | 'done' | 'failed'

export interface Reimagining {
  public_id: string
  parent: string | null
  round: number
  children: number
  status: RoundStatus
  error: string
  source_url: string
  source_asset_id: string
  source_width: number | null
  source_height: number | null
  describer: string
  title: string
  description: string
  prompt: string
  painter: string
  width: number | null
  height: number | null
  seed: number | null
  output_url: string
  output_asset_id: string
  score: number | null
  judge: { kept?: string[]; lost?: string[]; verdict?: string }
  timings: { describe?: number; paint?: number; judge?: number }
  created_on: string
  modified_on: string
}

export type ReimaginingInput = Partial<Omit<Reimagining, 'public_id' | 'round' | 'children' | 'created_on' | 'modified_on'>>

function csrf(): string {
  if (!import.meta.client) return ''
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)
  return m ? decodeURIComponent(m[1]) : ''
}

export function useReimaginings() {
  const base = useRuntimeConfig().public.apiBase as string
  const url = (id?: string) => `${base}/api/inference/reimaginings/${id ? `${encodeURIComponent(id)}/` : ''}`
  const headers = () => ({ 'Content-Type': 'application/json', ...(csrf() ? { 'X-CSRFToken': csrf() } : {}) })

  return {
    list: (limit = 120) => $fetch<Reimagining[]>(`${url()}?limit=${limit}`, { credentials: 'include' }),
    get: (id: string) => $fetch<Reimagining>(url(id), { credentials: 'include' }),
    create: (body: ReimaginingInput) =>
      $fetch<Reimagining>(url(), { method: 'POST', credentials: 'include', headers: headers(), body }),
    update: (id: string, body: ReimaginingInput) =>
      $fetch<Reimagining>(url(id), { method: 'PATCH', credentials: 'include', headers: headers(), body }),
    remove: (id: string) => $fetch(url(id), { method: 'DELETE', credentials: 'include', headers: headers() }),
  }
}

/** Live state of the round being run on this page. */
export interface RunState {
  id: string
  stage: 'describing' | 'painting' | 'judging' | null
  /** The description as it streams in. */
  stream: string
  startedAt: number
  error: string
  /** The round being run; pages show this object so they see every update. */
  round: Reimagining | null
}

const sec = (t0: number) => Math.round((performance.now() - t0) / 100) / 10

// One run at a time per tab, kept outside the page so a round keeps going (and
// can be watched again) after you navigate away and come back.
const state = reactive<RunState>({ id: '', stage: null, stream: '', startedAt: 0, error: '', round: null })
let controller: AbortController | null = null

export function useReimagineRunner() {
  const api = useReimaginings()
  const { sendChat } = usePlayground()
  const images = useImageGeneration()

  const imageBytes = async (src: string) => {
    const res = await fetch(src, { credentials: 'include' })
    if (!res.ok) throw new Error(`Could not load the image (HTTP ${res.status})`)
    return toVisionDataUri(await res.blob())
  }

  const thinkingOff = (model: string) => (model.includes(':') ? {} : { chat_template_kwargs: { enable_thinking: false } })

  /** Take a round from wherever it stopped to done. `round` is updated in place. */
  const run = async (
    round: Reimagining,
    opts: { describer: string; painter: string; customSize: boolean; from?: 'describe' | 'paint' | 'judge' },
  ) => {
    if (state.stage) return
    controller = new AbortController()
    const signal = controller.signal
    Object.assign(state, { id: round.public_id, stream: '', error: '', startedAt: Date.now(), round })
    // Work on the reactive copy so every saved stage shows up on the page.
    round = state.round as Reimagining
    const save = async (patch: ReimaginingInput) => Object.assign(round, await api.update(round.public_id, patch))
    const from = opts.from ?? (!round.prompt ? 'describe' : !round.output_url ? 'paint' : 'judge')
    const timings = { ...round.timings }
    try {
      const source = await imageBytes(round.source_url)

      if (from === 'describe') {
        state.stage = 'describing'
        await save({ status: 'describing', error: '', describer: opts.describer })
        const t0 = performance.now()
        const imagePart: Record<string, unknown> = { type: 'image_url', image_url: { url: source.uri } }
        if (round.source_asset_id) imagePart.asset_id = round.source_asset_id
        await sendChat(
          {
            model: opts.describer,
            stream: true,
            max_tokens: 2500,
            temperature: 0.4,
            ...thinkingOff(opts.describer),
            messages: [
              { role: 'system', content: DESCRIBE_SYSTEM },
              {
                role: 'user',
                content: [{ type: 'text', text: `Describe this image (${source.width}x${source.height}).` }, imagePart],
              },
            ],
          },
          { signal, onText: (c) => (state.stream += c), onReasoning: () => {}, onUsage: () => {} },
        )
        const parsed = parseDescription(state.stream)
        if (!parsed.prompt.trim()) throw new Error('The describer returned no words to paint from.')
        timings.describe = sec(t0)
        await save({
          title: parsed.title,
          description: state.stream,
          prompt: parsed.prompt,
          timings,
          ...(round.source_width ? {} : { source_width: source.width, source_height: source.height }),
        })
      }

      if (from !== 'judge') {
        state.stage = 'painting'
        await save({ status: 'painting', painter: opts.painter, output_url: '', output_asset_id: '', score: null, judge: {} })
        const t0 = performance.now()
        const size = fitSize(round.source_width || source.width, round.source_height || source.height)
        const seed = Math.floor(Math.random() * 2 ** 31)
        const out = await images.generate(
          { model: opts.painter, prompt: round.prompt, seed, ...(opts.customSize ? { size: `${size.width}x${size.height}` } : {}) },
          signal,
        )
        const url = out[0]?.url
        if (!url) throw new Error('No image came back from the painter.')
        timings.paint = sec(t0)
        await save({
          output_url: url,
          output_asset_id: assetIdFromUrl(url),
          seed,
          width: opts.customSize ? size.width : null,
          height: opts.customSize ? size.height : null,
          timings,
        })
      }

      state.stage = 'judging'
      await save({ status: 'judging' })
      const t0 = performance.now()
      const painted = await imageBytes(round.output_url)
      let verdictText = ''
      await sendChat(
        {
          model: round.describer || opts.describer,
          max_tokens: 800,
          temperature: 0.2,
          ...thinkingOff(round.describer || opts.describer),
          messages: [
            { role: 'system', content: JUDGE_SYSTEM },
            {
              role: 'user',
              content: [
                { type: 'text', text: 'Image A (the original):' },
                { type: 'image_url', image_url: { url: source.uri } },
                { type: 'text', text: 'Image B (painted from a description of A):' },
                { type: 'image_url', image_url: { url: painted.uri } },
              ],
            },
          ],
        },
        { signal, onText: (c) => (verdictText += c), onReasoning: () => {}, onUsage: () => {} },
      )
      const j = parseJudge(verdictText)
      timings.judge = sec(t0)
      await save({ status: 'done', score: j.score, judge: { kept: j.kept, lost: j.lost, verdict: j.verdict }, timings })
    } catch (e) {
      const aborted = signal.aborted
      state.error = aborted ? '' : errorText(e, 'Something went wrong')
      await api
        .update(round.public_id, { status: 'failed', error: aborted ? 'Stopped' : state.error })
        .then((r) => Object.assign(round, r))
        .catch(() => {})
    } finally {
      state.stage = null
      controller = null
    }
  }

  const stop = () => controller?.abort()

  return { state, run, stop }
}

/** Which models describe and paint. Vision-capable LLMs only for describing;
 * the choice is remembered in this browser. Shared across the two pages. */
export function useReimagineModels() {
  const { listModels } = usePlayground()
  const all = useState<ModelInfo[]>('reimagine-models', () => [])
  const loading = useState('reimagine-models-loading', () => false)
  const describer = useState('reimagine-describer', () => '')
  const painter = useState('reimagine-painter', () => '')
  const describers = computed(() =>
    all.value.filter((m) => m.service_type === 'llm' && m.input_modalities.includes('image')),
  )
  const painters = computed(() => all.value.filter((m) => m.service_type === 'image'))
  const customSize = computed(
    () => painters.value.find((m) => m.id === painter.value)?.supported_features.includes('custom-size') ?? false,
  )

  const KEY = 'reimagine:models'
  const load = async () => {
    if (all.value.length || loading.value) return
    loading.value = true
    try {
      all.value = await listModels()
      let saved: { describer?: string; painter?: string } = {}
      try {
        saved = JSON.parse(localStorage.getItem(KEY) || '{}')
      } catch {
        /* ignore */
      }
      const dIds = describers.value.map((m) => m.id)
      const pIds = painters.value.map((m) => m.id)
      describer.value = saved.describer && dIds.includes(saved.describer) ? saved.describer : preferredDescriber(dIds)
      painter.value = saved.painter && pIds.includes(saved.painter) ? saved.painter : preferredPainter(pIds)
    } catch {
      /* no models: the page says so */
    } finally {
      loading.value = false
    }
  }
  watch([describer, painter], ([d, p]) => {
    if (import.meta.client && (d || p)) localStorage.setItem(KEY, JSON.stringify({ describer: d, painter: p }))
  })

  return { load, loading, describer, painter, describers, painters, customSize }
}
