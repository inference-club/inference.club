<script setup lang="ts">
// Every step of one scene, in order: what ran, on which model, how long it
// took, how it ended, and a link to the inference request behind it.
import { computed } from 'vue'
import {
  ChevronRight, CircleAlert, ExternalLink, Feather, Film, Frame, Images, Lightbulb, Loader2, RefreshCw, ScanEye,
} from 'lucide-vue-next'
import type { EndlessStep } from '@/types/endless'
import { endlessClock } from '@/composables/useEndless'

const props = defineProps<{ steps: EndlessStep[] }>()
const { t } = useI18n()

const ICONS: Record<string, typeof ScanEye> = {
  look: ScanEye,
  ideate: Lightbulb,
  write: Feather,
  frame: Frame,
  refresh: RefreshCw,
  film: Film,
  last_frame: Images,
}
const DONE = ['done', 'ok', 'succeeded', 'completed', 'COMPLETED']
const FAILED = ['failed', 'error', 'FAILED', 'ERROR']
const state = (s: EndlessStep) =>
  DONE.includes(s.status)
    ? 'done'
    : FAILED.includes(s.status)
      ? 'failed'
      : s.status === 'running' || s.started_at
        ? 'running'
        : 'pending'

const took = (s: EndlessStep) => {
  let secs = s.seconds
  if (secs == null && s.started_at && s.finished_at) {
    secs = (new Date(s.finished_at).getTime() - new Date(s.started_at).getTime()) / 1000
  }
  if (secs == null || !Number.isFinite(secs)) return ''
  return secs < 60 ? t('endless.trace.seconds', { n: secs.toFixed(secs < 10 ? 1 : 0) }) : endlessClock(secs)
}
const hasDetail = (s: EndlessStep) => !!s.detail && Object.keys(s.detail).length > 0
const pretty = (v: unknown) => JSON.stringify(v, null, 2)
const rows = computed(() => props.steps.map((s, i) => ({ s, i, st: state(s) })))
</script>

<template>
  <ol class="relative space-y-3 border-l border-border pl-5" data-testid="endless-steps">
    <li v-for="{ s, i, st } in rows" :key="`${s.kind}-${s.attempt}-${i}`" class="relative min-w-0">
      <span
        class="absolute -left-[1.85rem] top-0.5 flex size-5 items-center justify-center rounded-full border bg-background"
        :class="{
          'border-emerald-500/60 text-emerald-600 dark:text-emerald-400': st === 'done',
          'border-destructive/60 text-destructive': st === 'failed',
          'border-primary/60 text-primary': st === 'running',
          'text-muted-foreground': st === 'pending',
        }"
      >
        <Loader2 v-if="st === 'running'" class="size-3 animate-spin" />
        <CircleAlert v-else-if="st === 'failed'" class="size-3" />
        <component :is="ICONS[s.kind] ?? Frame" v-else class="size-3" />
      </span>
      <div class="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
        <span class="font-medium">{{ t(`endless.step.${s.kind}`) }}</span>
        <span v-if="s.attempt > 1" class="rounded bg-muted px-1 text-[10px] text-muted-foreground">{{ t('endless.trace.attempt', { n: s.attempt }) }}</span>
        <span v-if="s.request?.model" class="min-w-0 truncate font-mono text-xs text-muted-foreground" :title="s.request.model">{{ s.request.model }}</span>
        <span v-else-if="!s.request" class="text-xs text-muted-foreground">{{ t('endless.trace.local') }}</span>
        <span class="ml-auto flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
          <span v-if="took(s)" class="tabular-nums">{{ took(s) }}</span>
          <span :class="st === 'failed' ? 'text-destructive' : ''">{{ t(`endless.stepState.${st}`) }}</span>
        </span>
      </div>
      <div class="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        <NuxtLink
          v-if="s.request?.id != null"
          :to="`/dashboard/inference/requests/${s.request.id}`"
          class="inline-flex items-center gap-1 text-primary underline-offset-2 hover:underline"
        >
          {{ t('endless.trace.openRequest') }} <ExternalLink class="size-3" />
        </NuxtLink>
        <details v-if="hasDetail(s)" class="group min-w-0 basis-full">
          <summary class="inline-flex cursor-pointer list-none items-center gap-1 text-muted-foreground hover:text-foreground">
            <ChevronRight class="size-3 transition-transform group-open:rotate-90" /> {{ t('endless.trace.detail') }}
          </summary>
          <pre class="mt-1.5 max-h-72 overflow-auto rounded-lg border bg-muted/40 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words">{{ pretty(s.detail) }}</pre>
        </details>
      </div>
    </li>
    <li v-if="!steps.length" class="text-sm text-muted-foreground">{{ t('endless.trace.noSteps') }}</li>
  </ol>
</template>
