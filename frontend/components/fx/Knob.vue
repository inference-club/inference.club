<script setup lang="ts">
// A rotary knob for one effect parameter. Drag up/down (shift = fine), scroll,
// arrow keys, or double-click to reset to the default. Log-scaled params
// (frequencies, times, ratios) turn evenly across octaves.
import { computed, ref } from 'vue'
import type { EffectParam } from '@/utils/audioEffects'
import { formatValue, fromUnit, toUnit } from '@/utils/audioEffects'

const props = defineProps<{
  param: EffectParam
  modelValue: number
  label: string
  color?: string
  disabled?: boolean
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: number): void }>()

const unit = computed(() => Math.min(1, Math.max(0, toUnit(props.param, props.modelValue))))
// 270° sweep, from 7:30 to 4:30.
const angle = computed(() => -135 + unit.value * 270)
const R = 17
const arc = (u: number) => {
  const a = ((-135 + u * 270 - 90) * Math.PI) / 180
  return [22 + R * Math.cos(a), 22 + R * Math.sin(a)]
}
const arcPath = computed(() => {
  const [x0, y0] = arc(0)
  const [x1, y1] = arc(unit.value)
  const large = unit.value * 270 > 180 ? 1 : 0
  return `M ${x0} ${y0} A ${R} ${R} 0 ${large} 1 ${x1} ${y1}`
})
const trackPath = (() => {
  const [x0, y0] = arc(0)
  const [x1, y1] = arc(1)
  return `M ${x0} ${y0} A ${R} ${R} 0 1 1 ${x1} ${y1}`
})()

const set = (u: number) => {
  const v = fromUnit(props.param, u)
  if (v !== props.modelValue) emit('update:modelValue', v)
}

const dragging = ref(false)
let startY = 0
let startU = 0
const onDown = (e: PointerEvent) => {
  if (props.disabled) return
  dragging.value = true
  startY = e.clientY
  startU = unit.value
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
}
const onMove = (e: PointerEvent) => {
  if (!dragging.value) return
  const range = e.shiftKey ? 600 : 160
  set(startU + (startY - e.clientY) / range)
}
const onUp = () => { dragging.value = false }
const onWheel = (e: WheelEvent) => {
  if (props.disabled) return
  set(unit.value + (e.deltaY < 0 ? 1 : -1) * (e.shiftKey ? 0.005 : 0.02))
}
const onKey = (e: KeyboardEvent) => {
  const d = e.shiftKey ? 0.005 : 0.02
  if (e.key === 'ArrowUp' || e.key === 'ArrowRight') { set(unit.value + d); e.preventDefault() }
  else if (e.key === 'ArrowDown' || e.key === 'ArrowLeft') { set(unit.value - d); e.preventDefault() }
  else if (e.key === 'Home') { set(0); e.preventDefault() }
  else if (e.key === 'End') { set(1); e.preventDefault() }
}
const reset = () => emit('update:modelValue', Number(props.param.default))
const shown = computed(() => formatValue(props.param, props.modelValue))
</script>

<template>
  <div class="flex w-16 shrink-0 select-none flex-col items-center gap-0.5" :class="disabled ? 'opacity-50' : ''">
    <div
      role="slider"
      tabindex="0"
      :aria-label="label"
      :aria-valuemin="param.min"
      :aria-valuemax="param.max"
      :aria-valuenow="modelValue"
      :aria-valuetext="shown"
      class="relative size-11 cursor-ns-resize touch-none rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring"
      @pointerdown="onDown"
      @pointermove="onMove"
      @pointerup="onUp"
      @pointercancel="onUp"
      @wheel.prevent="onWheel"
      @keydown="onKey"
      @dblclick="reset"
    >
      <svg viewBox="0 0 44 44" class="absolute inset-0 size-full">
        <path :d="trackPath" fill="none" stroke="currentColor" class="text-border" stroke-width="3" stroke-linecap="round" />
        <path :d="arcPath" fill="none" :stroke="color || 'currentColor'" stroke-width="3" stroke-linecap="round" />
      </svg>
      <div
        class="absolute inset-[7px] rounded-full border bg-gradient-to-b from-background to-muted shadow-sm"
        :style="{ transform: `rotate(${angle}deg)` }"
      >
        <span class="absolute left-1/2 top-1 h-2.5 w-0.5 -translate-x-1/2 rounded-full bg-foreground/70" />
      </div>
    </div>
    <span class="w-full truncate text-center text-[10px] font-medium leading-tight">{{ label }}</span>
    <span class="w-full truncate text-center font-mono text-[10px] leading-tight text-muted-foreground tabular-nums">{{ shown }}</span>
  </div>
</template>
