<script setup lang="ts">
// The little picture on every preset card: a test syllable pushed through a
// sketch of the chain (top), the chain's EQ curve (bottom, when it has one)
// and one dot per stage in signal order, coloured by effect group. It follows
// the knobs, so the board's header redraws while you turn them.
import { computed } from 'vue'
import type { EffectType, Stage } from '@/utils/audioEffects'
import { chainResponse, groupStyle, hasEq, signature } from '@/utils/audioEffects'

const props = withDefaults(defineProps<{
  chain: Stage[]
  effects: EffectType[]
  height?: number
  dots?: boolean
}>(), { height: 72, dots: true })

const W = 240
const H = computed(() => props.height)
const groupOf = (t: string) => props.effects.find((e) => e.type === t)?.group ?? 'utility'

// Colour the drawing after the most "characterful" stage in the chain.
const accent = computed(() => {
  const order = ['pitch', 'modulation', 'space', 'drive', 'lofi', 'texture', 'filter', 'eq', 'dynamics', 'utility']
  const groups = props.chain.filter((s) => !s.bypass).map((s) => groupOf(s.type))
  const g = order.find((o) => groups.includes(o)) ?? 'utility'
  return groupStyle(g).hex
})

const eq = computed(() => hasEq(props.chain))
const waveH = computed(() => (eq.value ? H.value * 0.62 : H.value))

const wavePath = computed(() => {
  const s = signature(props.chain)
  const mid = waveH.value / 2
  const amp = mid * 0.86
  const step = W / (s.length - 1)
  let top = ''
  let bot = ''
  s.forEach((v, i) => {
    const x = (i * step).toFixed(1)
    top += `${i ? 'L' : 'M'}${x} ${(mid - Math.abs(v) * amp).toFixed(1)} `
  })
  for (let i = s.length - 1; i >= 0; i--) bot += `L${(i * step).toFixed(1)} ${(mid + Math.abs(s[i]) * amp).toFixed(1)} `
  return `${top}${bot}Z`
})

const eqPath = computed(() => {
  const r = chainResponse(props.chain)
  const y0 = waveH.value + 4
  const h = H.value - y0
  const lo = -30
  const hi = 12
  const ys = r.map((db) => y0 + h * (1 - (Math.max(lo, Math.min(hi, db)) - lo) / (hi - lo)))
  const step = W / (ys.length - 1)
  const line = ys.map((y, i) => `${i ? 'L' : 'M'}${(i * step).toFixed(1)} ${y.toFixed(1)}`).join(' ')
  return { line, area: `${line} L${W} ${H.value} L0 ${H.value} Z`, zero: y0 + h * (hi / (hi - lo)) }
})

const stageDots = computed(() => props.chain.map((s) => ({ ...groupStyle(groupOf(s.type)), bypass: !!s.bypass })))
</script>

<template>
  <div class="min-w-0">
    <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" class="block w-full" :style="{ height: `${H}px` }" aria-hidden="true">
      <path :d="wavePath" :fill="accent" fill-opacity="0.75" />
      <template v-if="eq">
        <line x1="0" :x2="W" :y1="eqPath.zero" :y2="eqPath.zero" stroke="currentColor" class="text-border" stroke-dasharray="2 3" />
        <path :d="eqPath.area" :fill="accent" fill-opacity="0.12" />
        <path :d="eqPath.line" fill="none" :stroke="accent" stroke-width="1.5" vector-effect="non-scaling-stroke" />
      </template>
    </svg>
    <div v-if="dots" class="mt-2 flex flex-wrap items-center gap-1">
      <span
        v-for="(d, i) in stageDots"
        :key="i"
        class="size-1.5 rounded-full"
        :class="[d.dot, d.bypass ? 'opacity-25' : '']"
      />
    </div>
  </div>
</template>
