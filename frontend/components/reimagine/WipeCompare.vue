<script setup lang="ts">
// The original and the repainting stacked in one frame, with a handle to wipe
// between them. Drag, tap, or use the arrow keys.
import { computed, ref } from 'vue'
import { ChevronsLeftRight } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{ before: string; after: string; width?: number | null; height?: number | null; beforeLabel?: string; afterLabel?: string }>(),
  { width: null, height: null, beforeLabel: '', afterLabel: '' },
)
const { t } = useI18n()
const pos = ref(50)
const frame = ref<HTMLElement | null>(null)
const ratio = computed(() => (props.width && props.height ? `${props.width} / ${props.height}` : '4 / 3'))

const moveTo = (clientX: number) => {
  const r = frame.value?.getBoundingClientRect()
  if (!r) return
  pos.value = Math.max(0, Math.min(100, ((clientX - r.left) / r.width) * 100))
}
const dragging = ref(false)
const down = (e: PointerEvent) => {
  dragging.value = true
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  moveTo(e.clientX)
}
const move = (e: PointerEvent) => dragging.value && moveTo(e.clientX)
const up = () => (dragging.value = false)
const key = (e: KeyboardEvent) => {
  if (e.key === 'ArrowLeft') pos.value = Math.max(0, pos.value - 5)
  else if (e.key === 'ArrowRight') pos.value = Math.min(100, pos.value + 5)
  else return
  e.preventDefault()
}
</script>

<template>
  <div
    ref="frame"
    class="relative w-full touch-none select-none overflow-hidden rounded-xl border bg-muted"
    :style="{ aspectRatio: ratio }"
    data-testid="reimagine-wipe"
    @pointerdown="down"
    @pointermove="move"
    @pointerup="up"
    @pointercancel="up"
  >
    <img :src="after" :alt="afterLabel" class="absolute inset-0 h-full w-full object-cover" draggable="false">
    <img
      :src="before"
      :alt="beforeLabel"
      class="absolute inset-0 h-full w-full object-cover"
      :style="{ clipPath: `inset(0 ${100 - pos}% 0 0)` }"
      draggable="false"
    >
    <span class="pointer-events-none absolute left-2 top-2 rounded bg-black/60 px-1.5 py-0.5 text-xs font-medium text-white">
      {{ beforeLabel }}
    </span>
    <span class="pointer-events-none absolute right-2 top-2 rounded bg-black/60 px-1.5 py-0.5 text-xs font-medium text-white">
      {{ afterLabel }}
    </span>
    <div class="pointer-events-none absolute inset-y-0 w-0.5 bg-white shadow-[0_0_0_1px_rgba(0,0,0,0.25)]" :style="{ left: `${pos}%` }" />
    <button
      type="button"
      role="slider"
      :aria-label="t('reimagine.compare.handle')"
      :aria-valuenow="Math.round(pos)"
      aria-valuemin="0"
      aria-valuemax="100"
      class="absolute top-1/2 flex size-9 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-black/60 text-white shadow-lg backdrop-blur focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      :style="{ left: `${pos}%` }"
      @keydown="key"
    >
      <ChevronsLeftRight class="size-4" />
    </button>
  </div>
</template>
