<script setup lang="ts">
// What happened to one take on its way into the narration, in one place:
// the cleaned take as a waveform with every cut drawn on it (the lead-in,
// long pauses, the tail and any stray sound after the last word), what speech
// recognition heard compared word by word with the script, and the judge's
// score. Read-only; fixing a piece happens below it.
import { computed } from 'vue'
import type { Variant } from '@/composables/useStudio'
import { cutsOf, wordDiff } from '@/composables/useNarration'

const props = defineProps<{ take: Variant; script: string }>()
const { t } = useI18n()

const duration = computed(() => props.take.enhanced_duration || props.take.duration_seconds || 0)
const cuts = computed(() => cutsOf(props.take.trim_intervals, duration.value, props.take.grade?.tail_cut ?? 0))
const removed = computed(() => cuts.value.map((c) => ({ start: c.start, end: c.end })))
const total = (kind: string) => cuts.value.filter((c) => c.kind === kind).reduce((s, c) => s + c.end - c.start, 0)
const summary = computed(() => [
  { kind: 'lead', seconds: total('lead') },
  { kind: 'pause', seconds: total('pause'), n: cuts.value.filter((c) => c.kind === 'pause').length },
  { kind: 'tail', seconds: total('tail') },
  { kind: 'stray', seconds: total('stray') },
].filter((x) => x.seconds >= 0.05))
const diff = computed(() => wordDiff(props.script, props.take.transcript || ''))
const score = computed(() => props.take.grade?.take_score ?? props.take.grade?.score ?? null)
const kept = computed(() => props.take.duration_seconds ?? 0)
</script>

<template>
  <div class="min-w-0 space-y-2" data-testid="take-check">
    <div class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
      <p class="text-xs font-medium text-muted-foreground">{{ t('narrate.check.title') }}</p>
      <p class="font-mono text-[11px] tabular-nums text-muted-foreground">
        {{ t('narrate.check.kept', { kept: kept.toFixed(1), from: duration.toFixed(1) }) }}
      </p>
    </div>
    <StudioWaveformEditor
      v-if="take.enhanced_audio_url"
      :src="take.enhanced_audio_url"
      :model-value="removed"
      :duration="duration"
      :height="72"
      readonly
    />
    <ul v-if="summary.length" class="flex flex-wrap gap-1.5 text-[11px]">
      <li
        v-for="s in summary"
        :key="s.kind"
        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5"
        :class="s.kind === 'stray' ? 'border-amber-500/50 text-amber-700 dark:text-amber-300' : 'text-muted-foreground'"
      >
        <span class="font-mono tabular-nums">{{ s.seconds.toFixed(1) }}s</span>
        {{ t(`narrate.check.cut.${s.kind}`, { n: s.n ?? 1 }, s.n ?? 1) }}
      </li>
    </ul>
    <div v-if="take.transcript" class="rounded-lg bg-muted/50 p-2 text-sm leading-relaxed">
      <p class="mb-1 text-[11px] font-medium text-muted-foreground">{{ t('narrate.check.heard') }}</p>
      <p class="break-words" data-testid="take-heard">
        <template v-for="(w, i) in diff" :key="i">
          <span
            :class="{
              'rounded-sm bg-amber-500/20 text-amber-800 dark:text-amber-200': w.kind === 'extra',
              'text-muted-foreground line-through decoration-destructive/70': w.kind === 'missed',
            }"
            :title="w.kind === 'missed' ? t('narrate.check.missed') : w.kind === 'extra' ? t('narrate.check.extra') : undefined"
          >{{ w.word }}</span>{{ ' ' }}
        </template>
      </p>
    </div>
    <p v-if="score != null" class="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 text-xs text-muted-foreground">
      <span class="font-mono font-semibold tabular-nums text-foreground">{{ score.toFixed(1) }}/10</span>
      <span
        v-if="take.grade?.coverage != null"
        class="font-mono tabular-nums"
        :class="take.grade.dropped_words ? 'text-destructive' : ''"
      >{{ t('narrate.check.coverage', { n: Math.round(take.grade.coverage * 100) }) }}</span>
      <span v-if="take.grade?.wps" class="font-mono tabular-nums">{{ t('narrate.check.pace', { n: take.grade.wps }) }}</span>
      <span v-if="take.grade?.reason" class="min-w-0 break-words">{{ take.grade.reason }}</span>
    </p>
  </div>
</template>
