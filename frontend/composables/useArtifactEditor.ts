/**
 * The Artifacts editor's state and generation (docs/prd/24-artifacts.md).
 *
 * One instance per open artifact, created by the editor page and provided to
 * its blocks. Owns: the document, debounced autosave, the model choices, and
 * every generation (AI draft, HTML, image, video), each tracked per block so
 * several can run while the person keeps writing.
 */
import { computed, reactive, ref, watch, type InjectionKey } from 'vue'
import type { ModelInfo } from '@/composables/usePlayground'
import { errorText, useArtifacts, type Artifact, type MediaWarning } from '@/composables/useArtifacts'
import {
  draftMessages,
  extractHtml,
  htmlMessages,
  looksLikeHtml,
  newBlockId,
  parseDraft,
  preferredWriter,
  type ArtifactBlock,
  type BlockType,
} from '@/utils/artifactPrompts'

export type SaveState = 'idle' | 'saving' | 'saved' | 'error'

export interface BlockRun {
  kind: 'html' | 'image' | 'video'
  /** Streamed model output so far (HTML). */
  stream: string
  started: number
}

export const ARTIFACT_EDITOR: InjectionKey<ReturnType<typeof useArtifactEditor>> = Symbol('artifact-editor')

const VIDEO_POLL_MS = 5000

export function useArtifactEditor(id: string) {
  const api = useArtifacts()
  const { listModels, sendChat } = usePlayground()
  const images = useImageGeneration()

  const doc = ref<Artifact | null>(null)
  const loadError = ref('')
  const saveState = ref<SaveState>('idle')
  const saveError = ref('')
  const warnings = ref<MediaWarning[]>([])

  const models = ref<ModelInfo[]>([])
  const modelsLoading = ref(true)
  const llms = computed(() => models.value.filter((m) => m.service_type === 'llm'))
  const imageModels = computed(() => models.value.filter((m) => m.service_type === 'image'))
  const videoModels = computed(() => models.value.filter((m) => m.service_type === 'video'))
  const writer = ref('')
  const imageModel = ref('')
  const videoModel = ref('')

  /** In-flight generations, by block id. */
  const runs = reactive(new Map<string, BlockRun>())
  const errors = reactive(new Map<string, string>())
  const controllers = new Map<string, AbortController>()

  // --- load & save -------------------------------------------------------

  let loaded = false
  const load = async () => {
    try {
      doc.value = await api.get(id)
      warnings.value = doc.value.media_warnings || []
      loaded = true
      if (doc.value.model) writer.value = doc.value.model
      resumeVideos()
    } catch (e) {
      loadError.value = errorText(e, 'Could not open this artifact')
    }
  }

  const loadModels = async () => {
    try {
      models.value = await listModels()
    } catch {
      models.value = []
    } finally {
      modelsLoading.value = false
    }
    const llmIds = llms.value.map((m) => m.id)
    if (!writer.value || !llmIds.includes(writer.value)) writer.value = preferredWriter(llmIds)
    imageModel.value ||= imageModels.value[0]?.id || ''
    videoModel.value ||= videoModels.value[0]?.id || ''
  }

  let timer: ReturnType<typeof setTimeout> | null = null
  let dirtyWhileSaving = false
  let saving = false

  const save = async () => {
    if (!doc.value || !doc.value.can_edit) return
    if (saving) {
      dirtyWhileSaving = true
      return
    }
    saving = true
    saveState.value = 'saving'
    const d = doc.value
    try {
      const res = await api.update(id, {
        title: d.title,
        summary: d.summary,
        blocks: d.blocks,
        visibility: d.visibility,
        model: writer.value,
      })
      // Keep our own copy of the blocks (the server only normalises them), so
      // a block being generated is never swapped out from under its run.
      warnings.value = res.media_warnings || []
      saveState.value = 'saved'
      saveError.value = ''
    } catch (e) {
      saveState.value = 'error'
      saveError.value = errorText(e, 'Could not save')
    } finally {
      saving = false
      if (dirtyWhileSaving) {
        dirtyWhileSaving = false
        schedule()
      }
    }
  }

  const schedule = (ms = 1200) => {
    if (timer) clearTimeout(timer)
    timer = setTimeout(save, ms)
  }

  watch(
    () => doc.value && [doc.value.title, doc.value.summary, doc.value.visibility, JSON.stringify(doc.value.blocks)],
    (now, before) => {
      if (loaded && before) schedule()
    },
  )
  watch(writer, () => loaded && schedule())

  const flush = async () => {
    if (timer) {
      clearTimeout(timer)
      timer = null
      await save()
    }
  }

  // --- block editing -----------------------------------------------------

  const blocks = computed(() => doc.value?.blocks ?? [])
  const find = (bid: string) => doc.value?.blocks.find((b) => b.id === bid)

  const addBlock = (type: BlockType, after?: string, init: Partial<ArtifactBlock> = {}) => {
    if (!doc.value) return
    const b: ArtifactBlock = { id: newBlockId(), type, ...(type === 'html' ? { aspect: '16/9' } : {}), ...init }
    const list = doc.value.blocks
    const at = after ? list.findIndex((x) => x.id === after) + 1 : list.length
    list.splice(at < 0 ? list.length : at, 0, b)
    return b
  }

  const removeBlock = (bid: string) => {
    stop(bid)
    if (doc.value) doc.value.blocks = doc.value.blocks.filter((b) => b.id !== bid)
  }

  const moveBlock = (bid: string, delta: number) => {
    if (!doc.value) return
    const list = doc.value.blocks
    const i = list.findIndex((b) => b.id === bid)
    const j = i + delta
    if (i < 0 || j < 0 || j >= list.length) return
    const [b] = list.splice(i, 1)
    list.splice(j, 0, b)
  }

  // --- generation --------------------------------------------------------

  const begin = (bid: string, kind: BlockRun['kind']) => {
    errors.delete(bid)
    runs.set(bid, { kind, stream: '', started: Date.now() })
    const c = new AbortController()
    controllers.set(bid, c)
    return c
  }
  const end = (bid: string) => {
    runs.delete(bid)
    controllers.delete(bid)
  }
  const fail = (bid: string, e: unknown, fallback: string) => {
    const err = e as { name?: string }
    if (err?.name !== 'AbortError') errors.set(bid, errorText(e, fallback))
  }
  const stop = (bid: string) => controllers.get(bid)?.abort()

  /** Thinking off for local models (verified flag, see chat_threads.py):
   * a page of code doesn't need a long reasoning trace first. */
  const chatBody = (model: string, messages: { role: string; content: string }[], maxTokens: number) => ({
    model,
    messages,
    stream: true,
    max_tokens: maxTokens,
    temperature: 0.6,
    ...(model.includes(':') ? {} : { chat_template_kwargs: { enable_thinking: false } }),
  })

  /** Write (or, with `change`, rewrite) an HTML block's page. */
  const generateHtml = async (bid: string, change?: string) => {
    const b = find(bid)
    if (!b || runs.has(bid)) return
    const ask = (change ?? b.prompt ?? '').trim()
    if (!ask) return
    if (!writer.value) {
      errors.set(bid, 'noWriter')
      return
    }
    const c = begin(bid, 'html')
    let reply = ''
    try {
      await sendChat(chatBody(writer.value, htmlMessages(ask, change ? b.html : undefined), 16000), {
        signal: c.signal,
        onText: (chunk) => {
          reply += chunk
          const r = runs.get(bid)
          if (r) r.stream = extractHtml(reply)
        },
        onReasoning: () => {},
        onUsage: () => {},
      })
      const html = extractHtml(reply)
      if (!looksLikeHtml(html)) throw new Error('The model did not return a page. Try again or pick another model.')
      const live = find(bid)
      if (live) {
        live.html = html
        live.model = writer.value
      }
    } catch (e) {
      fail(bid, e, 'Could not write the page')
    } finally {
      end(bid)
    }
  }

  const generateImage = async (bid: string) => {
    const b = find(bid)
    if (!b || runs.has(bid) || !b.prompt?.trim()) return
    if (!imageModel.value) {
      errors.set(bid, 'noImageModel')
      return
    }
    const c = begin(bid, 'image')
    try {
      const out = await images.generate({ model: imageModel.value, prompt: b.prompt.trim() }, c.signal)
      const url = out[0]?.url
      if (!url) throw new Error('No image came back')
      const live = find(bid)
      if (live) {
        live.url = url
        live.model = imageModel.value
        live.asset_id = url.match(/\/assets\/([^/?#]+)/)?.[1] || undefined
        live.alt ||= b.prompt.trim().slice(0, 200)
      }
    } catch (e) {
      fail(bid, e, 'Could not make the image')
    } finally {
      end(bid)
    }
  }

  const pollVideo = async (bid: string) => {
    const b = find(bid)
    if (!b?.job_id) return
    if (!runs.has(bid)) runs.set(bid, { kind: 'video', stream: '', started: Date.now() })
    try {
      const job = await api.videoJob(b.job_id)
      if (job.status === 'PROCESSED' && job.video_url) {
        const live = find(bid)
        if (live) {
          live.url = job.video_url
          live.job_id = undefined
        }
        end(bid)
        return
      }
      if (job.status === 'FAILED' || job.status === 'CANCELED') {
        const live = find(bid)
        if (live) live.job_id = undefined
        errors.set(bid, job.error?.message || 'The video could not be made')
        end(bid)
        return
      }
    } catch {
      /* transient — keep polling */
    }
    setTimeout(() => pollVideo(bid), VIDEO_POLL_MS)
  }

  const generateVideo = async (bid: string) => {
    const b = find(bid)
    if (!b || runs.has(bid) || !b.prompt?.trim()) return
    if (!videoModel.value) {
      errors.set(bid, 'noVideoModel')
      return
    }
    begin(bid, 'video')
    try {
      const jobId = await api.queueVideo(videoModel.value, b.prompt.trim())
      const live = find(bid)
      if (!live) return end(bid)
      live.job_id = jobId
      live.model = videoModel.value
      live.url = undefined
      setTimeout(() => pollVideo(bid), VIDEO_POLL_MS)
    } catch (e) {
      fail(bid, e, 'Could not queue the video')
      end(bid)
    }
  }

  const resumeVideos = () => {
    for (const b of doc.value?.blocks ?? []) if (b.type === 'video' && b.job_id) pollVideo(b.id)
  }

  // --- AI draft ----------------------------------------------------------

  const draft = reactive({ running: false, text: '', error: '', filling: false })
  let draftController: AbortController | null = null

  /** Fill every empty media block, one at a time (images, then pages, then
   * video, so the article looks finished as early as possible). */
  const fillAll = async () => {
    if (!doc.value || draft.filling) return
    draft.filling = true
    try {
      const empty = (t: BlockType) =>
        doc.value!.blocks.filter((b) => b.type === t && b.prompt && !b.url && !b.html && !b.job_id && !runs.has(b.id))
      for (const b of empty('video')) await generateVideo(b.id) // queued: returns at once
      for (const b of empty('image')) await generateImage(b.id)
      for (const b of empty('html')) await generateHtml(b.id)
    } finally {
      draft.filling = false
    }
  }

  const runDraft = async (brief: string, opts: { images: number; html: number; video: number }) => {
    if (!doc.value || draft.running || !brief.trim()) return
    if (!writer.value) {
      draft.error = 'noWriter'
      return
    }
    draft.running = true
    draft.text = ''
    draft.error = ''
    draftController = new AbortController()
    try {
      await sendChat(chatBody(writer.value, draftMessages(brief, opts), 6000), {
        signal: draftController.signal,
        onText: (chunk) => (draft.text += chunk),
        onReasoning: () => {},
        onUsage: () => {},
      })
      const { title, blocks: drafted } = parseDraft(draft.text)
      if (!drafted.length) throw new Error('The model returned nothing to use. Try again.')
      if (title) doc.value.title = title
      const lead = drafted[0]
      if (lead?.type === 'text' && lead.markdown && /^[*_].+[*_]$/.test(lead.markdown.split('\n')[0].trim())) {
        // The italic one-liner under the title becomes the summary.
        const [first, ...rest] = lead.markdown.split('\n')
        doc.value.summary = first.trim().replace(/^[*_]+|[*_]+$/g, '').slice(0, 500)
        lead.markdown = rest.join('\n').trim()
        if (!lead.markdown) drafted.shift()
      }
      doc.value.blocks = drafted
      draft.text = ''
      await flush()
      fillAll()
    } catch (e) {
      const err = e as { name?: string }
      if (err?.name !== 'AbortError') draft.error = errorText(e, 'Could not draft the article')
    } finally {
      draft.running = false
      draftController = null
    }
  }
  const stopDraft = () => draftController?.abort()

  const busy = computed(() => runs.size > 0 || draft.running)

  return {
    id, doc, loadError, load, loadModels, save, flush, saveState, saveError, warnings,
    models, modelsLoading, llms, imageModels, videoModels, writer, imageModel, videoModel,
    blocks, addBlock, removeBlock, moveBlock,
    runs, errors, stop, generateHtml, generateImage, generateVideo,
    draft, runDraft, stopDraft, fillAll, busy,
  }
}
