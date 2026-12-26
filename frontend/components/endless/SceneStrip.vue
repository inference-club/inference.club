<script setup lang="ts">
// The run as a film strip: one frame per scene (its first frame), what kind of
// scene the dice made it, which one is playing, and for a scene still being
// made, which step it is on.
import { computed, nextTick, ref, watch } from 'vue'
import { CircleAlert, Hourglass, Loader2, Play } from 'lucide-vue-next'
import type { EndlessScene, EndlessStepKind } from '@/types/endless'

const props = withDefaults(
  defineProps<{
    scenes: EndlessScene[]
    target: number
    playing?: number | null
    selected?: number | null
    current?: { scene: number | null; step: EndlessStepKind | null } | null
    live?: boolean
  }>(),
  { playing: null, selected: null, current: null, live: false },
)
const emit = defineEmits<{ (e: 'select', index: number): void }>()
const { t } = useI18n()

const sorted = computed(() => [...props.scenes].sort((a, b) => a.index - b.index))
const remaining = computed(() => Math.max(0, props.target - props.scenes.length))
const ghosts = computed(() => Math.min(remaining.value, 3))

const stepOf = (s: EndlessScene): EndlessStepKind | null => {
  const open = [...(s.steps ?? [])].reverse().find((x) => x.status !== 'done' && x.status !== 'failed')
  if (open) return open.kind
  if (props.current?.scene === s.index && props.current.step) return props.current.step
  return null
}
const still = (s: EndlessScene) => s.start_frame?.url || s.last_frame?.url || ''

const scroller = ref<HTMLElement | null>(null)
watch(
  () => props.playing,
  async (i) => {
    if (i === null) return
    await nextTick()
    const box = scroller.value
    const item = box?.querySelector<HTMLElement>(`[data-scene="${i}"]`)
    if (!box || !item) return
    const left = item.offsetLeft - box.clientWidth / 2 + item.clientWidth / 2
    box.scrollTo({ left: Math.max(0, left), behavior: 'smooth' })
  },
)
</script>

<template>
  <nav ref="scroller" class="-mx-3 overflow-x-auto px-3 pb-2 sm:mx-0 sm:px-0" :aria-label="t('endless.strip.label')" data-testid="endless-strip">
    <ol class="flex w-max gap-2">
      <li v-for="s in sorted" :key="s.index" :data-scene="s.index" class="w-28 shrink-0 sm:w-32">
        <button
          type="button"
          class="group block w-full rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"
          :aria-current="selected === s.index ? 'true' : undefined"
          :aria-label="t('endless.sceneN', { n: s.index + 1 })"
          @click="emit('select', s.index)"
        >
          <span
            class="relative block aspect-video overflow-hidden rounded-lg border bg-muted transition"
            :class="[
              selected === s.index ? 'ring-2 ring-primary ring-offset-1 ring-offset-background' : 'group-hover:border-primary/40',
              s.status === 'failed' ? 'border-destructive/50' : '',
            ]"
          >
            <img v-if="still(s)" :src="thumb(still(s), 320)" alt="" class="h-full w-full object-cover" loading="lazy">
            <span v-else class="absolute inset-0 bg-gradient-to-br from-muted to-muted-foreground/10" />
            <span class="absolute left-1 top-1 rounded bg-black/60 px-1 text-[10px] font-medium tabular-nums text-white">{{ s.index + 1 }}</span>
            <span v-if="playing === s.index" class="absolute right-1 top-1 flex size-4 items-center justify-center rounded-full bg-primary text-primary-foreground">
              <Play class="size-2.5" />
            </span>
            <!-- Still being made -->
            <span
              v-if="s.status === 'running' || s.status === 'pending'"
              class="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-background/70 px-1 text-center text-[10px] text-muted-foreground backdrop-blur-[1px]"
            >
              <Loader2 v-if="s.status === 'running'" class="size-3.5 animate-spin" />
              <Hourglass v-else class="size-3.5" />
              <span class="line-clamp-1">{{ stepOf(s) ? t(`endless.step.${stepOf(s)}`) : t(`endless.sceneStatus.${s.status}`) }}</span>
            </span>
            <span v-else-if="s.status === 'failed'" class="absolute inset-0 flex items-center justify-center bg-destructive/15 text-destructive">
              <CircleAlert class="size-4" />
            </span>
            <span v-if="playing === s.index" class="absolute inset-x-0 bottom-0 h-0.5 bg-primary" />
          </span>
          <span class="mt-1 flex min-w-0 items-center gap-1">
            <EndlessKindBadge :kind="s.kind" compact />
            <span class="min-w-0 truncate text-[11px] text-muted-foreground" :class="selected === s.index ? 'text-foreground' : ''">
              {{ s.options?.[s.picked ?? -1]?.title || s.beat || t(`endless.sceneStatus.${s.status}`) }}
            </span>
          </span>
        </button>
      </li>
      <li v-for="n in ghosts" :key="`ghost-${n}`" class="w-28 shrink-0 sm:w-32" aria-hidden="true">
        <span
          class="block aspect-video rounded-lg border border-dashed border-muted-foreground/25"
          :class="live && n === 1 ? 'animate-pulse bg-muted/40' : ''"
        />
        <span class="mt-1 block text-[11px] tabular-nums text-muted-foreground/70">{{ scenes.length + n }}</span>
      </li>
      <li v-if="remaining > ghosts" class="flex shrink-0 items-start">
        <span class="flex aspect-video w-16 items-center justify-center rounded-lg border border-dashed border-muted-foreground/25 px-2 text-xs tabular-nums text-muted-foreground">
          +{{ remaining - ghosts }}
        </span>
      </li>
    </ol>
  </nav>
</template>
