<script setup lang="ts">
// A maker's logo on a small white tile, so every mark reads in both themes.
import { Cpu } from 'lucide-vue-next'

defineProps<{ src: string | null; alt?: string; size?: number }>()
const failed = ref(false)
</script>

<template>
  <span
    class="inline-flex shrink-0 items-center justify-center overflow-hidden rounded-[28%] bg-white text-slate-700 ring-1 ring-black/10"
    :style="{ width: `${size ?? 32}px`, height: `${size ?? 32}px` }"
  >
    <img v-if="src && !failed" :src="src" :alt="alt ?? ''" class="size-[68%] object-contain" @error="failed = true">
    <Cpu v-else class="size-[55%]" aria-hidden="true" />
  </span>
</template>
