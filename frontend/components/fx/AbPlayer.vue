<script setup lang="ts">
// Before/after player. Both clips play together from the same position and
// only one is heard, so switching A ⇄ B is instant and you hear the effect,
// not a restart. Waveforms of both are drawn; click either to seek.
// Keys while focused: space plays/pauses, A / B pick a side, X flips.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Pause, Play, Download, Loader2 } from 'lucide-vue-next'
import { formatTrackTime } from '@/utils/player'

const props = defineProps<{
  originalSrc: string | null
  effectSrc: string | null
  originalPeaks?: number[] | null
  effectPeaks?: number[] | null
  effectLabel?: string
  color?: string
  /** Show a spinner on the B side while a new render is on its way. */
  rendering?: boolean
  downloadName?: string
  compact?: boolean
}>()

const { t } = useI18n()
const side = ref<'A' | 'B'>('B')
const playing = ref(false)
const now = ref(0)
const durA = ref(0)
const durB = ref(0)
const a = ref<HTMLAudioElement | null>(null)
const b = ref<HTMLAudioElement | null>(null)
const total = computed(() => Math.max(durA.value, durB.value, 0.001))

const heard = () => (side.value === 'A' ? a.value : b.value)
const other = () => (side.value === 'A' ? b.value : a.value)

const applyMute = () => {
  if (a.value) a.value.muted = side.value !== 'A'
  if (b.value) b.value.muted = side.value !== 'B'
}

let raf = 0
const tick = () => {
  const h = heard()
  const o = other()
  if (h) now.value = h.ended ? Math.max(now.value, h.duration || 0) : h.currentTime
  // keep the silent one aligned with the heard one
  if (h && o && !o.ended && playing.value && Math.abs(o.currentTime - h.currentTime) > 0.06 && h.currentTime < (o.duration || 0)) {
    o.currentTime = h.currentTime
  }
  if (playing.value) raf = requestAnimationFrame(tick)
}

const play = async () => {
  if (!a.value && !b.value) return
  document.querySelectorAll('audio').forEach((el) => { if (el !== a.value && el !== b.value) el.pause() })
  applyMute()
  const t0 = now.value >= total.value - 0.05 ? 0 : now.value
  for (const el of [a.value, b.value]) {
    if (!el || !el.src) continue
    el.currentTime = Math.min(t0, el.duration || t0)
    if (t0 < (el.duration || Infinity)) el.play().catch(() => {})
  }
  playing.value = true
  cancelAnimationFrame(raf)
  raf = requestAnimationFrame(tick)
}
const pause = () => {
  a.value?.pause()
  b.value?.pause()
  playing.value = false
  cancelAnimationFrame(raf)
}
const toggle = () => (playing.value ? pause() : play())

const choose = (s: 'A' | 'B') => {
  if (s === side.value) return
  const from = heard()
  side.value = s
  const to = heard()
  if (from && to && playing.value) {
    if (Math.abs(to.currentTime - from.currentTime) > 0.03 && from.currentTime < (to.duration || 0)) to.currentTime = from.currentTime
    if (to.paused && from.currentTime < (to.duration || 0)) to.play().catch(() => {})
  }
  applyMute()
}
const flip = () => choose(side.value === 'A' ? 'B' : 'A')

const seekTo = (frac: number) => {
  const tt = Math.max(0, Math.min(1, frac)) * total.value
  now.value = tt
  for (const el of [a.value, b.value]) {
    if (!el) continue
    el.currentTime = Math.min(tt, el.duration || tt)
    if (playing.value && tt < (el.duration || 0) && el.paused) el.play().catch(() => {})
  }
}
const onSeek = (e: MouseEvent) => {
  const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
  seekTo((e.clientX - r.left) / r.width)
}

const onEnded = () => {
  const ea = !a.value || a.value.ended || a.value.paused
  const eb = !b.value || b.value.ended || b.value.paused
  if (ea && eb) { playing.value = false; now.value = total.value; cancelAnimationFrame(raf) }
}

// A new render arrives while playing: pick up from the same spot.
watch(() => props.effectSrc, () => {
  const el = b.value
  if (!el) return
  const resume = playing.value
  const at = now.value
  const onMeta = () => {
    el.removeEventListener('loadedmetadata', onMeta)
    if (at < (el.duration || 0)) el.currentTime = at
    applyMute()
    if (resume && at < (el.duration || 0)) el.play().catch(() => {})
  }
  el.addEventListener('loadedmetadata', onMeta)
})

const onKey = (e: KeyboardEvent) => {
  const k = e.key.toLowerCase()
  if (k === ' ') { toggle(); e.preventDefault() }
  else if (k === 'a') choose('A')
  else if (k === 'b') choose('B')
  else if (k === 'x') flip()
}

const bars = (peaks: number[] | null | undefined, dur: number) => {
  if (!peaks?.length) return []
  const share = dur / total.value
  return peaks.map((v, i) => ({ x: (i / peaks.length) * share * 100, w: (share * 100) / peaks.length, h: Math.max(0.03, v) }))
}
const barsA = computed(() => bars(props.originalPeaks, durA.value || total.value))
const barsB = computed(() => bars(props.effectPeaks, durB.value || total.value))
const pct = computed(() => (now.value / total.value) * 100)

onBeforeUnmount(() => { pause() })
defineExpose({ play, pause, toggle, choose })
</script>

<template>
  <div
    class="min-w-0 rounded-2xl border bg-card p-3 outline-none focus-visible:ring-2 focus-visible:ring-ring sm:p-4"
    tabindex="0"
    @keydown="onKey"
  >
    <audio ref="a" :src="originalSrc || undefined" preload="auto" @loadedmetadata="durA = a?.duration || 0" @ended="onEnded" />
    <audio ref="b" :src="effectSrc || undefined" preload="auto" @loadedmetadata="durB = b?.duration || 0" @ended="onEnded" />

    <div class="flex flex-wrap items-center gap-3">
      <button
        type="button"
        class="flex size-11 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition hover:scale-105 disabled:opacity-40"
        :disabled="!originalSrc && !effectSrc"
        :aria-label="playing ? t('request.pause') : t('request.play')"
        data-testid="ab-play"
        @click="toggle"
      >
        <Pause v-if="playing" class="size-5" />
        <Play v-else class="size-5 translate-x-px" />
      </button>

      <div class="inline-flex rounded-full border bg-muted/40 p-0.5" role="radiogroup" :aria-label="t('audioFx.compare')">
        <button
          type="button"
          role="radio"
          :aria-checked="side === 'A'"
          class="rounded-full px-3 py-1.5 text-xs font-semibold transition"
          :class="side === 'A' ? 'bg-background shadow-sm' : 'text-muted-foreground'"
          data-testid="ab-original"
          @click="choose('A')"
        >A · {{ t('audioFx.original') }}</button>
        <button
          type="button"
          role="radio"
          :aria-checked="side === 'B'"
          class="flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition"
          :class="side === 'B' ? 'bg-background shadow-sm' : 'text-muted-foreground'"
          data-testid="ab-effect"
          @click="choose('B')"
        >
          B · <span class="max-w-[9rem] truncate">{{ effectLabel || t('audioFx.effected') }}</span>
          <Loader2 v-if="rendering" class="size-3 animate-spin" />
        </button>
      </div>

      <span class="ml-auto font-mono text-xs tabular-nums text-muted-foreground">{{ formatTrackTime(now) }} / {{ formatTrackTime(total) }}</span>
      <a v-if="effectSrc && downloadName" :href="effectSrc" :download="downloadName" class="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground" :aria-label="t('audioFx.download')">
        <Download class="size-4" />
      </a>
    </div>

    <div class="relative mt-3 cursor-pointer select-none" :class="compact ? 'space-y-1' : 'space-y-1.5'" @click="onSeek">
      <div v-if="!barsA.length && !barsB.length && !rendering" class="h-1.5 overflow-hidden rounded-full bg-muted">
        <div class="h-full bg-primary" :style="{ width: `${pct}%` }" />
      </div>
      <div
        v-for="row in (barsA.length || barsB.length || rendering ? [{ k: 'A', bars: barsA }, { k: 'B', bars: barsB }] : [])"
        :key="row.k"
        class="relative overflow-hidden rounded-lg bg-muted/40 transition"
        :class="[compact ? 'h-9' : 'h-14', side === row.k ? 'ring-1 ring-foreground/20' : 'opacity-50']"
      >
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" class="absolute inset-0 size-full">
          <rect
            v-for="(bar, i) in row.bars"
            :key="i"
            :x="bar.x"
            :width="Math.max(bar.w * 0.7, 0.08)"
            :y="50 - bar.h * 46"
            :height="bar.h * 92"
            :fill="row.k === 'A' ? 'currentColor' : (color || 'currentColor')"
            :class="row.k === 'A' ? 'text-muted-foreground' : 'text-primary'"
          />
        </svg>
        <span class="absolute left-2 top-1 text-[10px] font-semibold text-muted-foreground">{{ row.k }}</span>
        <p v-if="!row.bars.length" class="absolute inset-0 flex items-center justify-center text-[11px] text-muted-foreground">
          {{ row.k === 'B' && rendering ? t('audioFx.rendering') : '' }}
        </p>
      </div>
      <div class="pointer-events-none absolute inset-y-0 w-px bg-foreground/80" :style="{ left: `${pct}%` }" />
    </div>
    <p v-if="!compact" class="mt-2 hidden text-[11px] text-muted-foreground sm:block">{{ t('audioFx.abHint') }}</p>
  </div>
</template>
