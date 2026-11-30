<script setup lang="ts">
// Audio Effects: pick a voice (a sample, one of your clips, an upload or the
// mic), pick a preset, hear it against the original, turn the knobs, save.
// Every render is Spotify's pedalboard on the API (POST /v1/audio/effects).
// Previews are cached per (source, chain), so flicking between presets you
// already heard is instant.
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { toast } from 'vue-sonner'
import {
  AudioLines, Library, Loader2, Mic, Play, Plus, RotateCcw, Save, Search, SlidersHorizontal,
  Sparkles, Square, Upload, Wand2, X,
} from 'lucide-vue-next'
import type { EffectsCatalog, EffectType, Preset, SampleClip, Stage } from '@/utils/audioEffects'
import { cloneChain, defaultStage, groupStyle, peaksFromBlob } from '@/utils/audioEffects'
import { useAudioRecorder } from '@/composables/useAudioRecorder'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.audioEffects' })

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const config = useRuntimeConfig()
const { loadCatalog, preview, save } = useAudioEffects()
const { fxPresetName, fxPresetDescription, fxCategory, fxEffectLabel, fxEffectSummary, fxGroup } = useFxText()
const recorder = useAudioRecorder()

useHead({ title: () => t('audioFx.title') })

const catalog = shallowRef<EffectsCatalog | null>(null)
const loadError = ref('')
const effectsByType = computed(() => Object.fromEntries((catalog.value?.effects ?? []).map((e) => [e.type, e])) as Record<string, EffectType>)

// --- source ------------------------------------------------------------------
interface Source {
  key: string // cache key
  name: string
  text?: string
  requestId?: string
  blob: Blob
  url: string
  peaks: number[]
  seconds: number
  sampleId?: string
}
const source = shallowRef<Source | null>(null)
const loadingSource = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const pickerOpen = ref(false)

const setSource = async (blob: Blob, meta: Omit<Source, 'blob' | 'url' | 'peaks' | 'seconds'>) => {
  loadingSource.value = true
  try {
    const { peaks, seconds } = await peaksFromBlob(blob).catch(() => ({ peaks: [], seconds: 0 }))
    if (source.value) URL.revokeObjectURL(source.value.url)
    source.value = { ...meta, blob, url: URL.createObjectURL(blob), peaks, seconds }
  } finally {
    loadingSource.value = false
  }
}

const useSample = async (s: SampleClip) => {
  if (source.value?.sampleId === s.public_id) return
  loadingSource.value = true
  try {
    const res = await fetch(s.audio_url)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    await setSource(await res.blob(), { key: `req:${s.public_id}`, name: s.title, text: s.text, requestId: s.public_id, sampleId: s.public_id })
  } catch (e) {
    toast.error(t('audioFx.sourceFailed'))
    loadingSource.value = false
  }
}

const useRequest = async (ref_: string) => {
  // A generation of yours (or a public one) by id, e.g. from ?source=.
  try {
    const res = await fetch(`${config.public.apiBase}/api/inference/requests/${ref_}/`, { credentials: 'include' })
    if (!res.ok) throw new Error()
    const r = await res.json()
    const url = r.output_audio_url || r.audio_url
    if (!url) throw new Error()
    const blob = await (await fetch(url, { credentials: 'include' })).blob()
    await setSource(blob, { key: `req:${r.public_id}`, name: r.title || r.prompt_preview || r.model_name, text: r.prompt_preview, requestId: r.public_id })
    return r
  } catch {
    toast.error(t('audioFx.sourceFailed'))
    return null
  }
}

let uploadSeq = 0
const onFiles = async (e: Event) => {
  const f = (e.target as HTMLInputElement).files?.[0]
  if (fileInput.value) fileInput.value.value = ''
  if (!f) return
  if (f.size > 25 * 1024 * 1024) { toast.error(t('audioFx.tooLarge')); return }
  await setSource(f, { key: `up:${++uploadSeq}`, name: f.name })
}
const onDrop = async (e: DragEvent) => {
  const f = e.dataTransfer?.files?.[0]
  if (f && (f.type.startsWith('audio/') || f.type.startsWith('video/'))) await setSource(f, { key: `up:${++uploadSeq}`, name: f.name })
}
const onPickClip = ({ blob, name }: { blob: Blob; name: string }) => setSource(blob, { key: `up:${++uploadSeq}`, name })

const toggleMic = async () => {
  if (recorder.recording.value) { recorder.stop(); return }
  try {
    const rec = await recorder.start()
    await setSource(rec.blob, { key: `up:${++uploadSeq}`, name: t('audioFx.recording') })
  } catch {
    toast.error(t('audioFx.micDenied'))
  }
}

// --- chain ---------------------------------------------------------------------
const presetSlug = ref<string | null>(null)
const chain = ref<Stage[]>([])
const matchLoudness = ref(true)
const preset = computed(() => catalog.value?.presets.find((p) => p.slug === presetSlug.value) ?? null)
const edited = computed(() => !!preset.value && JSON.stringify(cloneChain(preset.value.chain)) !== JSON.stringify(cloneChain(chain.value)))

const choosePreset = (p: Preset, opts: { play?: boolean } = {}) => {
  presetSlug.value = p.slug
  chain.value = cloneChain(p.chain)
  matchLoudness.value = p.match_loudness
  title.value = ''
  router.replace({ query: { ...route.query, preset: p.slug, from: undefined } })
  if (opts.play) playAfterRender = true
}
const resetPreset = () => { if (preset.value) choosePreset(preset.value) }
const startBlank = () => {
  presetSlug.value = null
  chain.value = []
  router.replace({ query: { ...route.query, preset: undefined, from: undefined } })
}
const updateStage = (i: number, s: Stage) => { chain.value = chain.value.map((x, j) => (j === i ? s : x)) }
const removeStage = (i: number) => { chain.value = chain.value.filter((_, j) => j !== i) }
const moveStage = (i: number, d: -1 | 1) => {
  const c = chain.value.slice()
  const j = i + d
  if (j < 0 || j >= c.length) return
  ;[c[i], c[j]] = [c[j], c[i]]
  chain.value = c
}
const addOpen = ref(false)
const addStage = (fx: EffectType) => {
  chain.value = [...chain.value, defaultStage(fx)]
  addOpen.value = false
}
const effectsByGroup = computed(() =>
  (catalog.value?.groups ?? []).map((g) => ({ group: g, effects: (catalog.value?.effects ?? []).filter((e) => e.group === g) })),
)

// --- rendering -----------------------------------------------------------------
const cache = new Map<string, { url: string; peaks: number[]; ms: number }>()
const rendered = shallowRef<{ url: string; peaks: number[]; ms: number } | null>(null)
const rendering = ref(false)
const renderError = ref('')
let controller: AbortController | null = null
let debounce: ReturnType<typeof setTimeout> | null = null
let playAfterRender = false
const player = ref<{ play: () => void; choose: (s: 'A' | 'B') => void } | null>(null)

const activeChain = computed(() => chain.value.filter((s) => !s.bypass))
const cacheKey = () => `${source.value?.key}|${matchLoudness.value}|${JSON.stringify(chain.value)}`

const runPreview = async () => {
  const src = source.value
  if (!src || !activeChain.value.length) { rendered.value = null; renderError.value = ''; return }
  const key = cacheKey()
  const hit = cache.get(key)
  if (hit) { rendered.value = hit; afterRender(); return }
  controller?.abort()
  controller = new AbortController()
  rendering.value = true
  renderError.value = ''
  try {
    const out = await preview(
      src.requestId ? { requestId: src.requestId } : { blob: src.blob, name: src.name },
      { preset: presetSlug.value, chain: chain.value, matchLoudness: matchLoudness.value },
      controller.signal,
    )
    const { peaks } = await peaksFromBlob(out.blob).catch(() => ({ peaks: [] as number[] }))
    const entry = { url: URL.createObjectURL(out.blob), peaks, ms: out.renderMs }
    cache.set(key, entry)
    if (cache.size > 40) {
      const [k, v] = cache.entries().next().value as [string, { url: string }]
      if (v.url !== rendered.value?.url) URL.revokeObjectURL(v.url)
      cache.delete(k)
    }
    if (key === cacheKey()) { rendered.value = entry; afterRender() }
  } catch (e: unknown) {
    const err = e as { name?: string; message?: string }
    if (err?.name !== 'AbortError') renderError.value = err?.message || t('audioFx.renderFailed')
  } finally {
    rendering.value = false
  }
}
const afterRender = () => {
  if (playAfterRender) {
    playAfterRender = false
    requestAnimationFrame(() => { player.value?.choose('B'); player.value?.play() })
  }
}
watch([chain, source, matchLoudness], () => {
  if (debounce) clearTimeout(debounce)
  debounce = setTimeout(runPreview, 280)
}, { deep: true })

// --- save --------------------------------------------------------------------
const title = ref('')
const saving = ref(false)
const refreshKey = ref(0)
const defaultTitle = computed(() => {
  const name = preset.value ? fxPresetName(preset.value) : t('audioFx.custom')
  return source.value?.name ? `${name} · ${source.value.name}`.slice(0, 160) : name
})
const doSave = async () => {
  const src = source.value
  if (!src || !activeChain.value.length || saving.value) return
  saving.value = true
  try {
    const out = await save(
      src.requestId ? { requestId: src.requestId } : { blob: src.blob, name: src.name },
      { preset: presetSlug.value, chain: chain.value, matchLoudness: matchLoudness.value, title: title.value.trim() || defaultTitle.value },
    )
    refreshKey.value++
    toast.success(t('audioFx.saved'), {
      action: { label: t('audioFx.view'), onClick: () => navigateTo(`/dashboard/inference/requests/${out.public_id || out.id}`) },
    })
  } catch (e: unknown) {
    toast.error((e as Error)?.message || t('audioFx.saveFailed'))
  } finally {
    saving.value = false
  }
}
useSubmitHotkey(doSave)

// --- library -----------------------------------------------------------------
const query = ref('')
const category = ref<string>('all')
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  return (catalog.value?.presets ?? []).filter((p) => {
    if (category.value !== 'all' && p.category !== category.value) return false
    if (!q) return true
    return [fxPresetName(p), fxPresetDescription(p), p.name, ...p.tags].join(' ').toLowerCase().includes(q)
  })
})
const groupedPresets = computed(() => {
  const cats = catalog.value?.categories ?? []
  return cats.map((c) => ({ ...c, presets: filtered.value.filter((p) => p.category === c.key) })).filter((c) => c.presets.length)
})
const accentFor = (c: Stage[]) => {
  const order = ['pitch', 'modulation', 'space', 'drive', 'lofi', 'texture', 'filter', 'eq', 'dynamics', 'utility']
  const gs = c.filter((s) => !s.bypass).map((s) => effectsByType.value[s.type]?.group ?? 'utility')
  return groupStyle(order.find((o) => gs.includes(o)) ?? 'utility').hex
}

// Dia scripts carry [S1]/[S2] speaker tags; show only the words.
const spoken = (text: string) => text.replace(/\[S\d+\]\s*/g, '').trim()

const sampleLabel = (s: SampleClip) => {
  const lang = (s.language || '').split('-')[0]
  return [s.model?.replace(/-tts.*|-multilingual|-1\.6b/g, ''), lang].filter(Boolean).join(' · ')
}

// --- boot ----------------------------------------------------------------------
onMounted(async () => {
  try {
    catalog.value = await loadCatalog()
  } catch {
    loadError.value = t('audioFx.loadFailed')
    return
  }
  const c = catalog.value
  const from = String(route.query.from || '')
  if (from) {
    const r = await useRequest(from)
    const pl = (r?.payload ?? {}) as { chain?: Stage[]; preset?: string; source_request?: string; match_loudness?: boolean; original_asset?: string }
    if (r && r.inference_type === 'EFFECT') {
      // Reload the original that effect was made from, not the effected audio.
      if (pl.source_request) await useRequest(pl.source_request)
      else if (r.audio_url) {
        const blob = await (await fetch(r.audio_url, { credentials: 'include' })).blob()
        await setSource(blob, { key: `asset:${pl.original_asset || from}`, name: r.title || t('audioFx.original') })
      }
      presetSlug.value = pl.preset || null
      chain.value = cloneChain(pl.chain || [])
      matchLoudness.value = pl.match_loudness ?? true
      return
    }
  } else if (route.query.source) {
    await useRequest(String(route.query.source))
  }
  if (!source.value && c.samples.length) await useSample(c.samples[0])
  const wanted = c.presets.find((p) => p.slug === route.query.preset) ?? c.presets.find((p) => p.slug === 'old-time-radio') ?? c.presets[0]
  if (wanted && !chain.value.length) choosePreset(wanted)
})

onBeforeUnmount(() => {
  controller?.abort()
  if (source.value) URL.revokeObjectURL(source.value.url)
  for (const v of cache.values()) URL.revokeObjectURL(v.url)
})
</script>

<template>
  <div class="mx-auto w-full max-w-7xl px-3 py-6 sm:px-6">
    <DashboardPageHeader :title="t('audioFx.title')" :description="t('audioFx.subtitle')">
      <GenerationSharingPicker />
    </DashboardPageHeader>

    <p v-if="loadError" class="mt-6 rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">{{ loadError }}</p>

    <template v-else>
      <!-- 1 · Source -->
      <section class="mt-5 rounded-2xl border bg-card p-3 sm:p-4" @dragover.prevent @drop.prevent="onDrop">
        <div class="flex flex-wrap items-center gap-2">
          <h2 class="mr-1 flex items-center gap-1.5 text-sm font-semibold"><AudioLines class="size-4" /> {{ t('audioFx.source') }}</h2>
          <Button variant="outline" size="sm" class="gap-1.5" data-testid="fx-pick-clip" @click="pickerOpen = true">
            <Library class="size-4" /> {{ t('audioFx.yourClips') }}
          </Button>
          <Button variant="outline" size="sm" class="gap-1.5" @click="fileInput?.click()">
            <Upload class="size-4" /> {{ t('audioFx.upload') }}
          </Button>
          <Button
            v-if="recorder.supported.value"
            variant="outline"
            size="sm"
            class="gap-1.5"
            :class="recorder.recording.value ? 'border-red-400 text-red-500' : ''"
            @click="toggleMic"
          >
            <component :is="recorder.recording.value ? Square : Mic" class="size-4" />
            {{ recorder.recording.value ? t('audioFx.stop') : t('audioFx.record') }}
          </Button>
          <input ref="fileInput" type="file" accept="audio/*,video/mp4,video/webm" class="hidden" @change="onFiles">
          <Loader2 v-if="loadingSource" class="size-4 animate-spin text-muted-foreground" />
        </div>

        <div v-if="catalog?.samples.length" class="mt-3">
          <p class="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-muted-foreground">{{ t('audioFx.samples') }}</p>
          <div class="flex gap-2 overflow-x-auto pb-1 sm:flex-wrap sm:overflow-visible">
            <button
              v-for="s in catalog.samples"
              :key="s.public_id"
              type="button"
              class="min-w-0 max-w-[15rem] shrink-0 rounded-xl border px-3 py-2 text-left transition hover:bg-muted sm:shrink"
              :class="source?.sampleId === s.public_id ? 'border-primary bg-primary/5 ring-1 ring-primary/40' : ''"
              data-testid="fx-sample"
              @click="useSample(s)"
            >
              <p class="truncate text-xs font-semibold">{{ s.title }}</p>
              <p class="truncate text-[11px] text-muted-foreground">{{ sampleLabel(s) }}</p>
            </button>
          </div>
        </div>

        <p v-if="source" class="mt-3 min-w-0 text-xs text-muted-foreground">
          <span class="font-medium text-foreground">{{ source.name }}</span>
          <span v-if="source.text" class="line-clamp-2 break-words"> — “{{ spoken(source.text) }}”</span>
        </p>
        <p v-else-if="!loadingSource" class="mt-3 text-xs text-muted-foreground">{{ t('audioFx.noSource') }}</p>
      </section>

      <div class="mt-4 grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]">
        <!-- 2 · Board: what you hear, and the knobs -->
        <section class="min-w-0 space-y-3 xl:sticky xl:top-16">
          <div class="rounded-2xl border bg-card p-3 sm:p-4">
            <div class="flex min-w-0 flex-wrap items-start gap-3">
              <div class="min-w-0 flex-1">
                <p class="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                  {{ preset ? fxCategory(preset.category, catalog?.categories.find((c) => c.key === preset!.category)?.label || '') : t('audioFx.customChain') }}
                </p>
                <h2 class="flex min-w-0 items-center gap-2 text-lg font-semibold">
                  <span class="truncate">{{ preset ? fxPresetName(preset) : t('audioFx.custom') }}</span>
                  <span v-if="edited" class="shrink-0 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-400">{{ t('audioFx.edited') }}</span>
                </h2>
                <p v-if="preset" class="mt-0.5 text-sm text-muted-foreground">{{ fxPresetDescription(preset) }}</p>
              </div>
              <FxSignature v-if="catalog" :chain="chain" :effects="catalog.effects" :height="56" :dots="false" class="w-28 shrink-0 sm:w-40" />
            </div>

            <FxAbPlayer
              ref="player"
              class="mt-3"
              :original-src="source?.url || null"
              :effect-src="rendered?.url || (activeChain.length ? null : source?.url || null)"
              :original-peaks="source?.peaks"
              :effect-peaks="rendered?.peaks || (activeChain.length ? null : source?.peaks)"
              :effect-label="preset ? fxPresetName(preset) : t('audioFx.custom')"
              :color="accentFor(chain)"
              :rendering="rendering"
              :download-name="rendered ? `${presetSlug || 'effect'}.mp3` : undefined"
            />
            <p v-if="renderError" class="mt-2 text-xs text-destructive">{{ renderError }}</p>

            <div class="mt-3 flex flex-wrap items-center gap-2">
              <label class="flex items-center gap-2 text-xs">
                <Switch v-model="matchLoudness" />
                <span :title="t('audioFx.matchLoudnessHint')">{{ t('audioFx.matchLoudness') }}</span>
              </label>
              <span v-if="rendered" class="font-mono text-[11px] text-muted-foreground">{{ t('audioFx.renderedIn', { ms: rendered.ms }) }}</span>
              <div class="ml-auto flex w-full min-w-0 items-center gap-2 sm:w-auto">
                <Input v-model="title" :placeholder="defaultTitle" class="h-9 min-w-0 flex-1 text-xs sm:w-56" :aria-label="t('audioFx.titleLabel')" />
                <Button :disabled="!source || !activeChain.length || saving" class="shrink-0 gap-1.5" data-testid="fx-save" @click="doSave">
                  <component :is="saving ? Loader2 : Save" class="size-4" :class="saving ? 'animate-spin' : ''" />
                  {{ t('audioFx.save') }}
                </Button>
              </div>
            </div>
          </div>

          <!-- The pedalboard -->
          <div class="rounded-2xl border bg-muted/20 p-3 sm:p-4">
            <div class="mb-3 flex flex-wrap items-center gap-2">
              <h3 class="flex items-center gap-1.5 text-sm font-semibold"><SlidersHorizontal class="size-4" /> {{ t('audioFx.board') }}</h3>
              <span class="text-xs text-muted-foreground">{{ t('audioFx.boardHint') }}</span>
              <div class="ml-auto flex flex-wrap gap-1.5">
                <Button v-if="edited" variant="ghost" size="sm" class="gap-1.5" @click="resetPreset"><RotateCcw class="size-3.5" /> {{ t('audioFx.reset') }}</Button>
                <Button variant="ghost" size="sm" class="gap-1.5" @click="startBlank"><Wand2 class="size-3.5" /> {{ t('audioFx.blank') }}</Button>
                <Popover v-model:open="addOpen">
                  <PopoverTrigger as-child>
                    <Button variant="outline" size="sm" class="gap-1.5" :disabled="chain.length >= (catalog?.limits.max_stages ?? 24)" data-testid="fx-add-stage">
                      <Plus class="size-3.5" /> {{ t('audioFx.addEffect') }}
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent align="end" class="max-h-[70vh] w-[min(22rem,calc(100vw-2rem))] overflow-y-auto p-2">
                    <div v-for="g in effectsByGroup" :key="g.group" class="mb-2">
                      <p class="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider" :class="groupStyle(g.group).text">{{ fxGroup(g.group) }}</p>
                      <button
                        v-for="e in g.effects"
                        :key="e.type"
                        type="button"
                        class="flex w-full min-w-0 items-start gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-muted"
                        @click="addStage(e)"
                      >
                        <span class="mt-1.5 size-2 shrink-0 rounded-full" :class="groupStyle(e.group).dot" />
                        <span class="min-w-0">
                          <span class="block text-sm font-medium">{{ fxEffectLabel(e) }}</span>
                          <span class="block text-[11px] leading-snug text-muted-foreground">{{ fxEffectSummary(e) }}</span>
                        </span>
                      </button>
                    </div>
                  </PopoverContent>
                </Popover>
              </div>
            </div>

            <div v-if="chain.length" class="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              <FxPedal
                v-for="(s, i) in chain"
                :key="`${i}-${s.type}`"
                :stage="s"
                :effect="effectsByType[s.type]"
                :index="i"
                :count="chain.length"
                @change="(v: Stage) => updateStage(i, v)"
                @remove="removeStage(i)"
                @move="(d: -1 | 1) => moveStage(i, d)"
              />
            </div>
            <p v-else class="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">{{ t('audioFx.emptyChain') }}</p>
          </div>

          <RecentGenerations model="pedalboard" type="EFFECT" :refresh-key="refreshKey" :title="t('audioFx.recent')" :limit="4" />
        </section>

        <!-- 3 · Preset library -->
        <section class="min-w-0 rounded-2xl border bg-card p-3 sm:p-4">
          <div class="flex items-center gap-2">
            <h2 class="flex items-center gap-1.5 text-sm font-semibold"><Sparkles class="size-4" /> {{ t('audioFx.presetsTitle') }}</h2>
            <span class="text-xs text-muted-foreground">{{ catalog?.presets.length ?? 0 }}</span>
          </div>
          <div class="relative mt-2">
            <Search class="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input v-model="query" :placeholder="t('audioFx.search')" class="h-9 pl-8 pr-8" />
            <button v-if="query" type="button" class="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground" :aria-label="t('audioFx.clear')" @click="query = ''"><X class="size-4" /></button>
          </div>
          <div class="mt-2 flex flex-wrap gap-1">
            <button
              v-for="c in [{ key: 'all', label: t('audioFx.all') }, ...(catalog?.categories ?? []).map((x) => ({ key: x.key, label: fxCategory(x.key, x.label) }))]"
              :key="c.key"
              type="button"
              class="rounded-full border px-2.5 py-1 text-xs transition"
              :class="category === c.key ? 'border-primary bg-primary text-primary-foreground' : 'hover:bg-muted'"
              @click="category = c.key"
            >{{ c.label }}</button>
          </div>

          <div v-for="g in groupedPresets" :key="g.key" class="mt-4">
            <p class="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{{ fxCategory(g.key, g.label) }}</p>
            <div class="grid grid-cols-1 gap-2 min-[420px]:grid-cols-2">
              <div
                v-for="p in g.presets"
                :key="p.slug"
                role="button"
                tabindex="0"
                class="group relative min-w-0 cursor-pointer rounded-xl border p-2.5 text-left transition hover:border-foreground/30 hover:bg-muted/40"
                :class="presetSlug === p.slug ? 'border-primary ring-1 ring-primary/40' : ''"
                :data-testid="`fx-preset-${p.slug}`"
                @click="choosePreset(p, { play: true })"
                @keydown.enter.prevent="choosePreset(p, { play: true })"
              >
                <FxSignature v-if="catalog" :chain="p.chain" :effects="catalog.effects" :height="40" />
                <div class="mt-1.5 flex min-w-0 items-center gap-1">
                  <p class="min-w-0 flex-1 truncate text-sm font-semibold">{{ fxPresetName(p) }}</p>
                  <Play class="size-3.5 shrink-0 text-muted-foreground opacity-0 transition group-hover:opacity-100" />
                </div>
                <p class="line-clamp-2 text-[11px] leading-snug text-muted-foreground">{{ fxPresetDescription(p) }}</p>
              </div>
            </div>
          </div>
          <p v-if="!groupedPresets.length" class="mt-6 text-center text-sm text-muted-foreground">{{ t('audioFx.noMatch') }}</p>
        </section>
      </div>
    </template>

    <AudioSourcePicker v-model:open="pickerOpen" @select="onPickClip" />
  </div>
</template>
