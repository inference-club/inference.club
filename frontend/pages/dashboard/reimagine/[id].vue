<script setup lang="ts">
// One round of Lost in Description: the original, the words a vision model
// found for it, and the picture an image model painted from those words alone,
// side by side (or wiped one over the other), with a likeness score. A round
// can be passed on: its painting becomes the next round's original.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import {
  ArrowLeft,
  Columns3,
  Loader2,
  Play,
  Repeat2,
  RotateCcw,
  ScanEye,
  SplitSquareHorizontal,
  Square,
  Trash2,
} from 'lucide-vue-next'
import { errorText } from '@/composables/useArtifacts'
import {
  useReimagineModels,
  useReimagineRunner,
  useReimaginings,
  type Reimagining,
} from '@/composables/useReimagine'
import { parseDescription } from '@/utils/reimagine'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.reimagine' })
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const api = useReimaginings()
const models = useReimagineModels()
const runner = useReimagineRunner()

const id = computed(() => String(route.params.id))
const loaded = ref<Reimagining | null>(null)
const missing = ref(false)
const all = ref<Reimagining[]>([])
const view = ref<'side' | 'wipe'>('side')
const acting = ref(false)

// While this round is being run, show the runner's live copy.
const round = computed<Reimagining | null>(() =>
  runner.state.round?.public_id === id.value ? runner.state.round : loaded.value,
)
const running = computed(() => runner.state.id === id.value && !!runner.state.stage)
const stage = computed(() => (running.value ? runner.state.stage : null))
const stalled = computed(
  () => !!round.value && !running.value && round.value.status !== 'done',
)
useHead({ title: () => `${round.value?.title || t('reimagine.title')} · inference.club` })

// Elapsed seconds for the running stage.
const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | undefined
onMounted(() => (tick = setInterval(() => (now.value = Date.now()), 1000)))
onBeforeUnmount(() => clearInterval(tick))
const elapsed = computed(() => (running.value ? Math.max(0, Math.round((now.value - runner.state.startedAt) / 1000)) : 0))

const liveTitle = computed(() =>
  stage.value === 'describing' ? parseDescription(runner.state.stream).title : '',
)
const describeText = computed(() => (stage.value === 'describing' ? runner.state.stream : round.value?.description || ''))
const ratio = computed(() => {
  const r = round.value
  const w = r?.width || r?.source_width
  const h = r?.height || r?.source_height
  return w && h ? `${w} / ${h}` : '4 / 3'
})

// The chain this round belongs to: every ancestor, then the line of rounds
// passed on from it.
const chain = computed(() => {
  const r = round.value
  if (!r || (!r.parent && !r.children)) return []
  const byId = new Map(all.value.map((x) => [x.public_id, x]))
  byId.set(r.public_id, r)
  const up: Reimagining[] = []
  let cur: Reimagining | undefined = r
  while (cur) {
    up.unshift(cur)
    cur = cur.parent ? byId.get(cur.parent) : undefined
  }
  let next = all.value.filter((x) => x.parent === r.public_id).at(-1)
  while (next) {
    up.push(next)
    const p: string = next.public_id
    next = all.value.filter((x) => x.parent === p).at(-1)
  }
  return up
})

const load = async () => {
  missing.value = false
  try {
    loaded.value = await api.get(id.value)
  } catch {
    loaded.value = null
    missing.value = true
    return
  }
  api.list(200).then((l) => (all.value = l)).catch(() => {})
}

const go = async (from?: 'describe' | 'paint' | 'judge') => {
  const r = round.value
  if (!r || runner.state.stage) return
  await models.load()
  if (!models.describer.value || !models.painter.value) {
    toast.error(t('reimagine.errors.noModels'))
    return
  }
  await runner.run(r, {
    describer: from === 'judge' ? r.describer || models.describer.value : models.describer.value,
    painter: models.painter.value,
    customSize: models.customSize.value,
    from,
  })
  if (runner.state.error) toast.error(runner.state.error)
  loaded.value = runner.state.round
  api.list(200).then((l) => (all.value = l)).catch(() => {})
}

const autoStart = async () => {
  if (route.query.go !== '1') return
  await router.replace({ query: {} })
  if (round.value && round.value.status !== 'done' && !running.value) await go()
}

onMounted(async () => {
  void models.load()
  await load()
  await autoStart()
})
watch(id, async () => {
  await load()
  await autoStart()
})

const child = async (fromOutput: boolean) => {
  const r = round.value
  if (!r || acting.value) return
  acting.value = true
  try {
    const next = await api.create(
      fromOutput
        ? {
            parent: r.public_id,
            source_url: r.output_url,
            source_asset_id: r.output_asset_id,
            source_width: r.width,
            source_height: r.height,
            describer: models.describer.value,
            painter: models.painter.value,
          }
        : {
            source_url: r.source_url,
            source_asset_id: r.source_asset_id,
            source_width: r.source_width,
            source_height: r.source_height,
            describer: models.describer.value,
            painter: models.painter.value,
          },
    )
    await router.push({ path: `/dashboard/reimagine/${next.public_id}`, query: { go: '1' } })
  } catch (e) {
    toast.error(errorText(e, t('reimagine.errors.start')))
  } finally {
    acting.value = false
  }
}

const remove = async () => {
  if (!round.value || !window.confirm(t('reimagine.actions.deleteConfirm'))) return
  try {
    await api.remove(round.value.public_id)
    await router.push('/dashboard/reimagine')
  } catch (e) {
    toast.error(errorText(e, t('reimagine.errors.delete')))
  }
}

const stageLabel = computed(() => (stage.value ? t(`reimagine.stage.${stage.value}`) : ''))
const promptWords = computed(() => round.value?.prompt.split(/\s+/).filter(Boolean).length ?? 0)
</script>

<template>
  <div class="mx-auto w-full max-w-7xl px-3 py-5 sm:px-6 sm:py-8">
    <NuxtLink to="/dashboard/reimagine" class="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft class="size-4" /> {{ t('reimagine.back') }}
    </NuxtLink>

    <p v-if="missing" class="rounded-2xl border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">
      {{ t('reimagine.notFound') }}
    </p>
    <div v-else-if="!round" class="h-96 animate-pulse rounded-2xl bg-muted" />

    <template v-else>
      <!-- Title and actions -->
      <header class="mb-5 flex flex-wrap items-start gap-3">
        <div class="min-w-0 basis-full sm:basis-0 sm:flex-1">
          <h1 class="flex min-w-0 items-center gap-2 text-2xl font-bold tracking-tight sm:text-3xl">
            <ScanEye class="size-7 shrink-0 text-primary" />
            <span class="min-w-0 truncate" data-testid="reimagine-title">{{ round.title || liveTitle || t('reimagine.untitled') }}</span>
          </h1>
          <p class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
            <span v-if="round.round > 1" class="rounded bg-muted px-1.5 py-0.5 text-xs">{{ t('reimagine.roundN', { n: round.round }) }}</span>
            <span v-if="running" class="inline-flex items-center gap-1.5 text-primary" data-testid="reimagine-stage">
              <Loader2 class="size-3.5 animate-spin" /> {{ stageLabel }} · {{ elapsed }}s
            </span>
            <span v-else-if="round.status === 'failed'" class="text-destructive">{{ round.error || t('reimagine.status.failed') }}</span>
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <Button v-if="running" variant="outline" class="gap-1.5" @click="runner.stop()">
            <Square class="size-4" /> {{ t('reimagine.actions.stop') }}
          </Button>
          <Button v-else-if="stalled" class="gap-1.5" data-testid="reimagine-resume" @click="go()">
            <Play class="size-4" /> {{ t('reimagine.actions.resume') }}
          </Button>
          <template v-if="!running && round.status === 'done'">
            <Button class="gap-1.5" :disabled="acting" data-testid="reimagine-pass" @click="child(true)">
              <Repeat2 class="size-4" /> {{ t('reimagine.actions.passOn') }}
            </Button>
            <Button variant="outline" class="gap-1.5" :disabled="acting" @click="child(false)">
              <RotateCcw class="size-4" /> {{ t('reimagine.actions.again') }}
            </Button>
          </template>
          <Button
            v-if="!running"
            variant="ghost"
            size="icon"
            :title="t('reimagine.actions.delete')"
            :aria-label="t('reimagine.actions.delete')"
            @click="remove"
          >
            <Trash2 class="size-4" />
          </Button>
        </div>
      </header>

      <!-- Telephone chain -->
      <nav v-if="chain.length > 1" class="mb-5 -mx-3 overflow-x-auto px-3 sm:mx-0 sm:px-0" :aria-label="t('reimagine.chain')">
        <ol class="flex w-max items-center gap-2">
          <li class="shrink-0">
            <span class="block w-20 text-center text-[11px] text-muted-foreground">
              <img :src="thumb(chain[0].source_url, 160)" alt="" class="mb-1 aspect-square w-20 rounded-lg border object-cover">
              {{ t('reimagine.original') }}
            </span>
          </li>
          <li v-for="c in chain" :key="c.public_id" class="flex shrink-0 items-center gap-2">
            <span class="text-muted-foreground">→</span>
            <NuxtLink
              :to="`/dashboard/reimagine/${c.public_id}`"
              class="block w-20 text-center text-[11px]"
              :class="c.public_id === round.public_id ? 'font-semibold text-foreground' : 'text-muted-foreground hover:text-foreground'"
            >
              <img
                v-if="c.output_url"
                :src="thumb(c.output_url, 160)"
                alt=""
                class="mb-1 aspect-square w-20 rounded-lg border object-cover"
                :class="c.public_id === round.public_id ? 'ring-2 ring-primary' : ''"
              >
              <span v-else class="mb-1 block aspect-square w-20 animate-pulse rounded-lg bg-muted" />
              {{ t('reimagine.roundN', { n: c.round }) }}<template v-if="c.score !== null"> · {{ c.score }}</template>
            </NuxtLink>
          </li>
        </ol>
      </nav>

      <!-- View switch -->
      <div v-if="round.output_url" class="mb-3 inline-flex rounded-lg border p-0.5 text-sm" role="tablist">
        <button
          type="button"
          role="tab"
          :aria-selected="view === 'side'"
          class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1"
          :class="view === 'side' ? 'bg-muted font-medium' : 'text-muted-foreground'"
          @click="view = 'side'"
        >
          <Columns3 class="size-4" /> {{ t('reimagine.compare.side') }}
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="view === 'wipe'"
          class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1"
          :class="view === 'wipe' ? 'bg-muted font-medium' : 'text-muted-foreground'"
          data-testid="reimagine-wipe-tab"
          @click="view = 'wipe'"
        >
          <SplitSquareHorizontal class="size-4" /> {{ t('reimagine.compare.wipe') }}
        </button>
      </div>

      <!-- Wipe -->
      <div v-if="view === 'wipe' && round.output_url" class="grid gap-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <ReimagineWipeCompare
          :before="round.source_url"
          :after="round.output_url"
          :width="round.source_width"
          :height="round.source_height"
          :before-label="t('reimagine.original')"
          :after-label="t('reimagine.imagined')"
        />
        <ReimagineWordsPanel :text="describeText" :prompt="round.prompt" />
      </div>

      <!-- Side by side: what it saw, what it said, what it imagined -->
      <div v-else class="grid gap-5 md:grid-cols-2 lg:grid-cols-3" data-testid="reimagine-side">
        <section class="order-1 min-w-0 lg:sticky lg:top-20 lg:self-start">
          <h2 class="mb-2 text-sm font-medium text-muted-foreground">{{ t('reimagine.panels.saw') }}</h2>
          <img
            :src="round.source_url"
            :alt="t('reimagine.original')"
            class="w-full rounded-xl border bg-muted object-contain"
            :style="{ aspectRatio: round.source_width && round.source_height ? `${round.source_width} / ${round.source_height}` : undefined }"
          >
          <p v-if="round.source_width" class="mt-1.5 text-xs text-muted-foreground">
            {{ round.source_width }} × {{ round.source_height }}
          </p>
        </section>

        <section class="order-2 min-w-0 md:order-3 md:col-span-2 lg:order-2 lg:col-span-1">
          <h2 class="mb-2 text-sm font-medium text-muted-foreground">{{ t('reimagine.panels.said') }}</h2>
          <ReimagineWordsPanel :text="describeText" :prompt="stage === 'describing' ? '' : round.prompt" :live="stage === 'describing'" />
        </section>

        <section class="order-3 min-w-0 md:order-2 lg:sticky lg:top-20 lg:order-3 lg:self-start">
          <h2 class="mb-2 text-sm font-medium text-muted-foreground">{{ t('reimagine.panels.imagined') }}</h2>
          <img
            v-if="round.output_url"
            :src="round.output_url"
            :alt="t('reimagine.imagined')"
            class="w-full rounded-xl border bg-muted object-contain"
            :style="{ aspectRatio: round.width && round.height ? `${round.width} / ${round.height}` : undefined }"
            data-testid="reimagine-output"
          >
          <div
            v-else
            class="relative flex w-full items-center justify-center overflow-hidden rounded-xl border bg-muted"
            :style="{ aspectRatio: ratio }"
          >
            <div v-if="stage === 'painting'" class="absolute inset-0 animate-pulse bg-gradient-to-br from-primary/20 via-muted to-primary/10" />
            <p class="relative px-4 text-center text-sm text-muted-foreground">
              <template v-if="stage === 'painting'">{{ t('reimagine.painting', { n: promptWords }) }}</template>
              <template v-else-if="stage === 'describing'">{{ t('reimagine.waitingWords') }}</template>
              <template v-else>{{ t('reimagine.notPainted') }}</template>
            </p>
          </div>
          <p v-if="round.width" class="mt-1.5 text-xs text-muted-foreground">
            {{ round.width }} × {{ round.height }}<template v-if="round.seed !== null"> · {{ t('reimagine.seed', { n: round.seed }) }}</template>
          </p>
        </section>
      </div>

      <!-- The verdict -->
      <section
        v-if="round.score !== null || stage === 'judging'"
        class="mt-6 flex flex-col gap-4 rounded-2xl border bg-card p-4 sm:flex-row sm:items-start sm:p-5"
        data-testid="reimagine-verdict"
      >
        <div class="flex items-center gap-4 sm:block">
          <ReimagineScoreRing :score="round.score" />
          <p class="text-xs text-muted-foreground sm:mt-1.5 sm:text-center">{{ t('reimagine.likeness') }}</p>
        </div>
        <div v-if="stage === 'judging'" class="flex flex-1 items-center gap-2 text-sm text-muted-foreground">
          <Loader2 class="size-4 animate-spin" /> {{ t('reimagine.stage.judging') }}
        </div>
        <div v-else class="min-w-0 flex-1 space-y-3">
          <p v-if="round.judge.verdict" class="break-words text-base font-medium sm:text-lg">{{ round.judge.verdict }}</p>
          <div class="grid gap-3 sm:grid-cols-2">
            <div class="min-w-0">
              <h3 class="mb-1 text-xs font-medium uppercase tracking-wide text-emerald-600 dark:text-emerald-400">{{ t('reimagine.kept') }}</h3>
              <ul class="space-y-1 text-sm">
                <li v-for="k in round.judge.kept" :key="k" class="break-words">✓ {{ k }}</li>
              </ul>
            </div>
            <div class="min-w-0">
              <h3 class="mb-1 text-xs font-medium uppercase tracking-wide text-rose-600 dark:text-rose-400">{{ t('reimagine.lost') }}</h3>
              <ul class="space-y-1 text-sm">
                <li v-for="k in round.judge.lost" :key="k" class="break-words">✗ {{ k }}</li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      <!-- How it was made -->
      <p v-if="round.describer || round.painter" class="mt-4 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span v-if="round.describer" class="min-w-0 break-all">{{ t('reimagine.made.describer', { m: round.describer }) }}<template v-if="round.timings.describe"> · {{ round.timings.describe }}s</template></span>
        <span v-if="round.painter" class="min-w-0 break-all">{{ t('reimagine.made.painter', { m: round.painter }) }}<template v-if="round.timings.paint"> · {{ round.timings.paint }}s</template></span>
        <span v-if="round.timings.judge">{{ t('reimagine.made.judge') }} · {{ round.timings.judge }}s</span>
      </p>
    </template>
  </div>
</template>
