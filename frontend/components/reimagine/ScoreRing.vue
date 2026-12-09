<script setup lang="ts">
// A likeness score, 0 to 100, as a ring that fills and changes color.
import { computed } from 'vue'

const props = withDefaults(defineProps<{ score: number | null; size?: 'sm' | 'lg' }>(), { size: 'lg' })
const R = 16
const C = 2 * Math.PI * R
const dash = computed(() => `${((props.score ?? 0) / 100) * C} ${C}`)
const tone = computed(() => {
  const s = props.score ?? 0
  if (s >= 80) return 'text-emerald-500'
  if (s >= 60) return 'text-sky-500'
  if (s >= 40) return 'text-amber-500'
  return 'text-rose-500'
})
</script>

<template>
  <div class="relative shrink-0" :class="size === 'lg' ? 'size-20' : 'size-10'">
    <svg viewBox="0 0 40 40" class="size-full -rotate-90">
      <circle cx="20" cy="20" :r="R" fill="none" stroke="currentColor" stroke-width="3.5" class="text-muted" />
      <circle
        v-if="score !== null"
        cx="20"
        cy="20"
        :r="R"
        fill="none"
        stroke="currentColor"
        stroke-width="3.5"
        stroke-linecap="round"
        :stroke-dasharray="dash"
        class="transition-[stroke-dasharray] duration-700"
        :class="tone"
      />
    </svg>
    <span
      class="absolute inset-0 flex items-center justify-center font-semibold tabular-nums"
      :class="size === 'lg' ? 'text-xl' : 'text-xs'"
    >
      {{ score ?? '–' }}
    </span>
  </div>
</template>
