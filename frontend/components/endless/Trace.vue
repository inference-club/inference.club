<script setup lang="ts">
// How one scene was made, start to finish: what the vision model saw in the
// frame before, what the dice drew, every idea that was on the table (with the
// one the dice picked marked), the prompts that were written, the frames, and
// each step with its model, time and request.
import { computed } from 'vue'
import { toast } from 'vue-sonner'
import { Check, ChevronRight, CircleAlert, Copy, Dices, Eye, Feather, Frame, Lightbulb, ListOrdered, Play } from 'lucide-vue-next'
import type { EndlessScene } from '@/types/endless'
import { endlessCardText } from '@/composables/useEndless'

const props = withDefaults(
  defineProps<{
    scene: EndlessScene
    /** The frame the look was taken of (the previous scene's last frame). */
    lookedAt?: string | null
    threshold?: number | null
    canPlay?: boolean
  }>(),
  { lookedAt: null, threshold: null, canPlay: false },
)
const emit = defineEmits<{ (e: 'play' | 'select', index: number): void }>()
const { t } = useI18n()
const lightbox = useImageLightbox()

const LOOK_FIELDS = ['subject', 'setting', 'camera', 'light', 'mood', 'motion_hint'] as const
const look = computed(() => props.scene.look ?? null)
const lookRows = computed(() => LOOK_FIELDS.filter((k) => look.value?.[k]).map((k) => ({ k, v: String(look.value![k]) })))
const quality = computed(() => (typeof look.value?.quality === 'number' ? look.value.quality : null))
const qualityTone = computed(() => {
  const q = quality.value
  if (q === null) return ''
  if (props.threshold != null && q < props.threshold) return 'bg-amber-500'
  return q >= 80 ? 'bg-emerald-500' : 'bg-primary'
})

const options = computed(() => props.scene.options ?? [])
const picked = computed(() => props.scene.picked)
const cards = computed(() => (props.scene.cards ?? []).map(endlessCardText).filter(Boolean))
const drawSeed = computed(() => {
  const d = props.scene.draw as Record<string, unknown> | null
  const s = d?.seed ?? d?.rng_seed
  return s != null ? String(s) : ''
})
const hasDraw = computed(() => !!props.scene.draw && Object.keys(props.scene.draw).length > 0)

const copy = async (text: string) => {
  try {
    await navigator.clipboard.writeText(text)
    toast.success(t('endless.trace.copied'))
  } catch {
    /* clipboard blocked */
  }
}
const pretty = (v: unknown) => JSON.stringify(v, null, 2)
</script>

<template>
  <section class="min-w-0 rounded-2xl border bg-card p-4 sm:p-5" data-testid="endless-trace" :aria-label="t('endless.trace.title')">
    <!-- Which scene, and the beat it played -->
    <header class="mb-5 flex min-w-0 flex-wrap items-start gap-x-3 gap-y-2">
      <div class="min-w-0 flex-1 basis-64">
        <p class="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          <span class="font-medium text-foreground">{{ t('endless.sceneN', { n: scene.index + 1 }) }}</span>
          <EndlessKindBadge :kind="scene.kind" />
          <span v-if="scene.boldness" class="rounded-full border px-2 py-0.5">{{ t(`endless.boldness.${scene.boldness}`) }}</span>
          <span v-if="scene.frame_source" class="rounded-full border px-2 py-0.5">{{ t(`endless.frameSource.${scene.frame_source}`) }}</span>
          <span v-if="scene.status !== 'done'" :class="scene.status === 'failed' ? 'text-destructive' : ''">{{ t(`endless.sceneStatus.${scene.status}`) }}</span>
          <span v-if="scene.seconds" class="tabular-nums">{{ t('endless.trace.seconds', { n: scene.seconds }) }}</span>
        </p>
        <p v-if="scene.beat" class="mt-2 break-words text-base font-medium leading-snug sm:text-lg" data-testid="endless-beat">{{ scene.beat }}</p>
        <p v-else class="mt-2 text-sm text-muted-foreground">{{ t('endless.trace.noBeat') }}</p>
        <p v-if="scene.error" class="mt-2 flex items-start gap-1.5 break-words text-sm text-destructive">
          <CircleAlert class="mt-0.5 size-4 shrink-0" /> <span class="min-w-0">{{ scene.error }}</span>
        </p>
      </div>
      <Button v-if="canPlay" size="sm" variant="outline" class="gap-1.5" @click="emit('play', scene.index)">
        <Play class="size-3.5" /> {{ t('endless.trace.playScene') }}
      </Button>
    </header>

    <div class="grid min-w-0 gap-6 lg:grid-cols-2">
      <!-- Column one: what it saw, what the dice drew, the ideas -->
      <div class="min-w-0 space-y-6">
        <!-- The look -->
        <div class="min-w-0">
          <h3 class="mb-2 flex items-center gap-1.5 text-sm font-semibold"><Eye class="size-4 text-muted-foreground" /> {{ t('endless.trace.look') }}</h3>
          <p v-if="!look" class="text-sm text-muted-foreground">{{ scene.index === 0 ? t('endless.trace.noLookFirst') : t('endless.trace.noLook') }}</p>
          <div v-else class="flex min-w-0 flex-col gap-3 sm:flex-row">
            <button
              v-if="lookedAt"
              type="button"
              class="w-full shrink-0 cursor-zoom-in sm:w-36"
              :aria-label="t('endless.trace.lookedAt')"
              @click="lightbox.open(lookedAt)"
            >
              <img :src="thumb(lookedAt, 640)" :alt="t('endless.trace.lookedAt')" class="aspect-video w-full rounded-lg border object-cover" loading="lazy">
            </button>
            <div class="min-w-0 flex-1 space-y-2">
              <div v-if="quality !== null" class="min-w-0">
                <div class="mb-1 flex items-baseline justify-between text-xs">
                  <span class="text-muted-foreground">{{ t('endless.trace.quality') }}</span>
                  <span class="font-mono tabular-nums">{{ quality }}<span class="text-muted-foreground">/100</span></span>
                </div>
                <div class="relative h-1.5 rounded-full bg-muted">
                  <div class="h-full rounded-full" :class="qualityTone" :style="{ width: `${Math.max(2, Math.min(100, quality))}%` }" />
                  <span
                    v-if="threshold != null"
                    class="absolute -top-1 h-3.5 w-px bg-foreground/60"
                    :style="{ left: `${threshold}%` }"
                    :title="t('endless.trace.threshold', { n: threshold })"
                  />
                </div>
              </div>
              <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
                <template v-for="r in lookRows" :key="r.k">
                  <dt class="text-muted-foreground">{{ t(`endless.look.${r.k}`) }}</dt>
                  <dd class="min-w-0 break-words">{{ r.v }}</dd>
                </template>
              </dl>
              <ul v-if="look.problems?.length" class="flex flex-wrap gap-1.5">
                <li
                  v-for="p in look.problems"
                  :key="p"
                  class="max-w-full break-words rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-700 dark:text-amber-300"
                >
                  {{ p }}
                </li>
              </ul>
            </div>
          </div>
        </div>

        <!-- The dice -->
        <div class="min-w-0">
          <h3 class="mb-2 flex items-center gap-1.5 text-sm font-semibold"><Dices class="size-4 text-muted-foreground" /> {{ t('endless.trace.dice') }}</h3>
          <p v-if="!scene.kind && !cards.length" class="text-sm text-muted-foreground">{{ t('endless.trace.noDice') }}</p>
          <template v-else>
            <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-sm">
              <dt class="text-muted-foreground">{{ t('endless.trace.kind') }}</dt>
              <dd class="min-w-0"><EndlessKindBadge :kind="scene.kind" /></dd>
              <template v-if="scene.boldness">
                <dt class="text-muted-foreground">{{ t('endless.trace.boldness') }}</dt>
                <dd class="min-w-0">{{ t(`endless.boldness.${scene.boldness}`) }}</dd>
              </template>
              <template v-if="picked != null && options.length">
                <dt class="text-muted-foreground">{{ t('endless.trace.draw') }}</dt>
                <dd class="min-w-0">{{ t('endless.trace.pickedOf', { n: picked + 1, total: options.length }) }}</dd>
              </template>
              <template v-if="drawSeed">
                <dt class="text-muted-foreground">{{ t('endless.trace.seed') }}</dt>
                <dd class="min-w-0 break-all font-mono text-xs leading-5">{{ drawSeed }}</dd>
              </template>
              <template v-if="scene.reference_scenes?.length">
                <dt class="text-muted-foreground">{{ t('endless.trace.references') }}</dt>
                <dd class="flex min-w-0 flex-wrap gap-1">
                  <button
                    v-for="r in scene.reference_scenes"
                    :key="r"
                    type="button"
                    class="rounded border px-1.5 text-xs tabular-nums hover:border-primary/50"
                    @click="emit('select', r)"
                  >
                    {{ t('endless.sceneN', { n: r + 1 }) }}
                  </button>
                </dd>
              </template>
            </dl>
            <ul v-if="cards.length" class="mt-3 grid gap-1.5 sm:grid-cols-2" :aria-label="t('endless.trace.cards')">
              <li v-for="(c, i) in cards" :key="i" class="min-w-0 break-words rounded-lg border border-dashed bg-muted/30 px-2.5 py-1.5 text-xs">
                {{ c }}
              </li>
            </ul>
            <details v-if="hasDraw" class="group mt-2 min-w-0 text-xs">
              <summary class="inline-flex cursor-pointer list-none items-center gap-1 text-muted-foreground hover:text-foreground">
                <ChevronRight class="size-3 transition-transform group-open:rotate-90" /> {{ t('endless.trace.rawDraw') }}
              </summary>
              <pre class="mt-1.5 max-h-60 overflow-auto rounded-lg border bg-muted/40 p-2.5 font-mono text-[11px] whitespace-pre-wrap break-words">{{ pretty(scene.draw) }}</pre>
            </details>
          </template>
        </div>

        <!-- Every idea, the picked one marked -->
        <div class="min-w-0">
          <h3 class="mb-2 flex items-center gap-1.5 text-sm font-semibold">
            <Lightbulb class="size-4 text-muted-foreground" /> {{ t('endless.trace.options', { n: options.length }) }}
          </h3>
          <p v-if="!options.length" class="text-sm text-muted-foreground">{{ t('endless.trace.noOptions') }}</p>
          <ol v-else class="space-y-1.5" data-testid="endless-options">
            <li
              v-for="(o, i) in options"
              :key="i"
              class="flex min-w-0 gap-2.5 rounded-lg border px-2.5 py-2 text-sm"
              :class="i === picked ? 'border-primary/60 bg-primary/5 ring-1 ring-primary/30' : 'border-border/70'"
              :data-picked="i === picked ? 'true' : undefined"
            >
              <span
                class="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full text-[10px] font-medium tabular-nums"
                :class="i === picked ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'"
              >
                <Check v-if="i === picked" class="size-3" />
                <template v-else>{{ i + 1 }}</template>
              </span>
              <div class="min-w-0 flex-1">
                <p class="flex min-w-0 flex-wrap items-baseline gap-x-2">
                  <span class="min-w-0 break-words font-medium">{{ o.title }}</span>
                  <span v-if="i === picked" class="inline-flex items-center gap-1 text-[11px] font-medium text-primary">
                    <Dices class="size-3" /> {{ t('endless.trace.picked') }}
                  </span>
                </p>
                <p class="mt-0.5 break-words" :class="i === picked ? '' : 'text-muted-foreground'">{{ o.beat }}</p>
                <p v-if="o.why" class="mt-0.5 break-words text-xs italic text-muted-foreground">{{ o.why }}</p>
              </div>
            </li>
          </ol>
        </div>
      </div>

      <!-- Column two: frames, prompts, steps -->
      <div class="min-w-0 space-y-6">
        <!-- Frames -->
        <div class="min-w-0">
          <h3 class="mb-2 flex items-center gap-1.5 text-sm font-semibold"><Frame class="size-4 text-muted-foreground" /> {{ t('endless.trace.frames') }}</h3>
          <div v-if="scene.refreshed_from?.url && scene.start_frame?.url" class="mb-3">
            <ReimagineWipeCompare
              :before="scene.refreshed_from.url"
              :after="scene.start_frame.url"
              :width="16"
              :height="9"
              :before-label="t('endless.trace.before')"
              :after-label="t('endless.trace.after')"
            />
            <p class="mt-1 text-xs text-muted-foreground">{{ t('endless.trace.refreshedNote') }}</p>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <figure v-for="f in (['start_frame', 'last_frame'] as const)" :key="f" class="min-w-0">
              <button
                v-if="scene[f]?.url"
                type="button"
                class="block w-full cursor-zoom-in"
                :aria-label="t(`endless.trace.${f === 'start_frame' ? 'start' : 'last'}`)"
                @click="lightbox.open(scene[f]?.url)"
              >
                <img :src="thumb(scene[f]!.url, 640)" alt="" class="aspect-video w-full rounded-lg border object-cover" loading="lazy">
              </button>
              <span v-else class="block aspect-video w-full rounded-lg border border-dashed bg-muted/40" />
              <figcaption class="mt-1 text-xs text-muted-foreground">{{ t(`endless.trace.${f === 'start_frame' ? 'start' : 'last'}`) }}</figcaption>
            </figure>
          </div>
        </div>

        <!-- Prompts -->
        <div class="min-w-0">
          <h3 class="mb-2 flex items-center gap-1.5 text-sm font-semibold"><Feather class="size-4 text-muted-foreground" /> {{ t('endless.trace.prompts') }}</h3>
          <p v-if="!scene.video_prompt && !scene.image_prompt" class="text-sm text-muted-foreground">{{ t('endless.trace.noPrompts') }}</p>
          <div v-for="p in (['video_prompt', 'image_prompt'] as const)" v-show="scene[p]" :key="p" class="mb-3 min-w-0">
            <div class="mb-1 flex items-center justify-between gap-2">
              <span class="text-xs font-medium text-muted-foreground">{{ t(`endless.trace.${p === 'video_prompt' ? 'videoPrompt' : 'imagePrompt'}`) }}</span>
              <Button variant="ghost" size="icon" class="size-7" :aria-label="t('endless.trace.copy')" :title="t('endless.trace.copy')" @click="copy(scene[p])">
                <Copy class="size-3.5" />
              </Button>
            </div>
            <p class="whitespace-pre-wrap break-words rounded-lg border bg-muted/30 p-3 text-sm leading-relaxed">{{ scene[p] }}</p>
          </div>
        </div>

        <!-- Steps -->
        <div class="min-w-0">
          <h3 class="mb-3 flex items-center gap-1.5 text-sm font-semibold"><ListOrdered class="size-4 text-muted-foreground" /> {{ t('endless.trace.steps') }}</h3>
          <EndlessStepTimeline :steps="scene.steps ?? []" />
        </div>
      </div>
    </div>
  </section>
</template>
