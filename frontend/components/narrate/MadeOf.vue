<script setup lang="ts">
// How a finished narration was made, in numbers taken from its own pieces:
// which model did each job, how many takes were voiced and how many were
// retakes, how much silence and stray sound was cut, the average check score,
// and the pronunciations the planner wrote down.
import { computed } from 'vue'
import type { Narration } from '@/composables/useNarration'
import { cutsOf } from '@/composables/useNarration'

const props = defineProps<{ item: Narration }>()
const { t } = useI18n()

const MODEL_ORDER = ['voice', 'clean', 'check', 'judge'] as const
const models = computed(() => MODEL_ORDER.filter((k) => props.item.narration?.models[k]).map((k) => ({ job: k, model: props.item.narration!.models[k] })))

const stats = computed(() => {
  let takes = 0
  let pieces = 0
  let raw = 0
  let kept = 0
  let silence = 0
  let stray = 0
  let scoreSum = 0
  let scored = 0
  for (const s of props.item.segments ?? []) {
    takes += s.variants.length
    const v = s.variants.find((x) => x.id === s.selected_variant_id)
    if (!v) continue
    pieces++
    const dur = v.enhanced_duration || v.duration_seconds || 0
    raw += dur
    kept += v.duration_seconds || 0
    for (const c of cutsOf(v.trim_intervals, dur, v.grade?.tail_cut ?? 0)) {
      if (c.kind === 'stray') stray += c.end - c.start
      else silence += c.end - c.start
    }
    const sc = v.grade?.take_score ?? v.grade?.score
    if (sc != null) { scoreSum += sc; scored++ }
  }
  return { takes, pieces, retakes: Math.max(0, takes - pieces), raw, kept, silence, stray, score: scored ? scoreSum / scored : null }
})
const lexicon = computed(() => Object.entries(props.item.settings?.lexicon ?? {}))
</script>

<template>
  <section v-if="stats.pieces" class="mb-5 rounded-2xl border bg-card p-4" data-testid="narration-made-of">
    <h2 class="mb-3 text-sm font-semibold">{{ t('narrate.made.title') }}</h2>
    <ol class="mb-3 flex min-w-0 flex-wrap items-center gap-1.5 text-xs">
      <template v-for="(m, i) in models" :key="m.job">
        <li class="inline-flex min-w-0 max-w-full items-baseline gap-1.5 rounded-full border bg-background px-2.5 py-1">
          <span class="shrink-0 text-muted-foreground">{{ t(`narrate.jobs.${m.job}`) }}</span>
          <span class="truncate font-medium">{{ m.model }}</span>
        </li>
        <li v-if="i < models.length - 1" aria-hidden="true" class="text-muted-foreground">→</li>
      </template>
    </ol>
    <dl class="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
      <div class="min-w-0">
        <dt class="text-xs text-muted-foreground">{{ t('narrate.made.takes') }}</dt>
        <dd class="font-mono tabular-nums">{{ stats.takes }} <span class="text-xs text-muted-foreground">{{ t('narrate.made.retakes', { n: stats.retakes }, stats.retakes) }}</span></dd>
      </div>
      <div class="min-w-0">
        <dt class="text-xs text-muted-foreground">{{ t('narrate.made.silence') }}</dt>
        <dd class="font-mono tabular-nums">{{ stats.silence.toFixed(1) }}s</dd>
      </div>
      <div class="min-w-0">
        <dt class="text-xs text-muted-foreground">{{ t('narrate.made.stray') }}</dt>
        <dd class="font-mono tabular-nums">{{ stats.stray.toFixed(1) }}s</dd>
      </div>
      <div class="min-w-0">
        <dt class="text-xs text-muted-foreground">{{ t('narrate.made.score') }}</dt>
        <dd class="font-mono tabular-nums">{{ stats.score != null ? stats.score.toFixed(1) : '–' }}<span class="text-xs text-muted-foreground">/10</span></dd>
      </div>
    </dl>
    <div v-if="lexicon.length" class="mt-3">
      <p class="mb-1.5 text-xs text-muted-foreground">{{ t('narrate.made.lexicon') }}</p>
      <ul class="flex flex-wrap gap-1.5 text-xs">
        <li v-for="[written, spoken] in lexicon" :key="written" class="inline-flex min-w-0 max-w-full items-baseline gap-1 rounded-md border px-2 py-0.5">
          <span class="truncate font-medium">{{ written }}</span>
          <span class="text-muted-foreground">→</span>
          <span class="truncate italic">{{ spoken }}</span>
        </li>
      </ul>
    </div>
  </section>
</template>
